"""Run-length decoder tuned for the stopwatch, not for elegance.

The input is one line of pairs: a lowercase letter, then a positive
decimal count, repeated -- ``a3b2c1`` means ``aaabbc``.  The naive way
to decode it walks the line in Python, one pair at a time, and pays
interpreter overhead for every single run.  This decoder instead
hands the whole line to C loops and lets them do the walking.

The central trick is a one-byte rotation.  Rotate ``a3b2c1`` left by
one byte and it becomes ``3b2c1a``: every count now sits immediately
before the letter that follows it, and the very first letter wraps
around to the end, right after the last count.  Translate every
letter to the byte ``s`` and the rotated line reads ``3s2s1s`` --
which is exactly a ``struct`` format string: a 3-byte string, then a
2-byte string, then a 1-byte string.  The counts in the input *are*
the field widths; no integer parsing ever happens, and multi-digit
counts need no special casing because their digits stay together
through the rotation.

``struct.pack`` truncates each argument to its field width, so the
arguments are prebuilt runs: one long string of ``a``\\ s, one of
``b``\\ s, and so on.  Packing ``3s`` against the ``a`` run yields
``aaa``.  The argument list itself is built by a C ``map`` over the
letters of the input (recovered by deleting every digit byte with
``translate``), indexing a table whose slots 97..122 hold the runs,
so a letter byte is its own index and no subtraction is needed.

Two details keep the constant factor down.  First, the prebuilt runs
are only 16384 bytes each: building twenty-six 100000-byte runs costs
over a millisecond of memset before any decoding happens, while
16384-byte runs build in about ten microseconds and still cover any
count a many-pair test can plausibly contain.  Second, the trailing
newline is never stripped in a separate pass: the format translate
deletes whitespace bytes in the same C pass that maps letters to
``s`` (``struct`` only tolerates whitespace before a format, not
between a width and its code, so the newline cannot simply ride
along), and the letter-extraction translate deletes it along with
the digits, so it never becomes a spurious argument.

Robustness: a count larger than the prebuilt run length would make
``pack`` pad the field with NUL bytes instead of repeating the
letter.  Legitimate output is lowercase letters only, so a single
C-speed scan for a NUL byte detects that case, and the decoder falls
back to a translate/split/multiply path that handles arbitrarily
large counts.  Empty input writes nothing.

Small inputs take that fallback path directly, on purpose: importing
``struct`` costs a few hundred microseconds, which dwarfs the decode
itself when the line holds only a few thousand pairs, while the
split-and-multiply path needs nothing beyond builtins.  The struct
machinery -- import, translate table, prebuilt runs -- is therefore
built lazily, only once the input is big enough to amortise it.
Input is read with ``os.read`` sized by ``fstat`` when stdin is a
regular file (one exact read, no buffered-reader machinery), and
output goes out with ``os.write`` so no text/buffer layer is touched
on either side.
"""

import os


def _fallback(data):
    """Decode via split-and-multiply; small inputs and huge counts.

    Letters become space-separated tokens under one translate, counts
    under another; ``map`` then multiplies each one-byte letter by its
    parsed count entirely in C.  Slower per pair than the struct path
    (it materialises two token lists), but correct for any count and
    free of any import cost.
    """
    letters = data.translate(bytes.maketrans(b"0123456789", b" " * 10)).split()
    counts = map(
        int,
        data.translate(
            bytes.maketrans(b"abcdefghijklmnopqrstuvwxyz", b" " * 26)
        ).split(),
    )
    return b"".join(map(bytes.__mul__, letters, counts))


def _read_all():
    """Read stdin to EOF, in one exact read when it is a file."""
    size = os.fstat(0).st_size
    if size > 0:
        data = os.read(0, size)
        while len(data) < size:
            chunk = os.read(0, size - len(data))
            if not chunk:
                break
            data += chunk
        return data
    # A pipe reports size 0 and may deliver the line in pieces;
    # collect chunks until EOF rather than trusting one read.
    chunks = []
    while True:
        chunk = os.read(0, 65536)
        if not chunk:
            break
        chunks.append(chunk)
    return chunks[0] if len(chunks) == 1 else b"".join(chunks)


def main():
    data = _read_all()
    if not data:
        return
    if len(data) < 8192:
        out = _fallback(data)
    else:
        from struct import pack

        # Prebuilt runs indexed by letter byte value; slots below 97
        # are never touched but keep the indexing direct, with no
        # per-letter subtraction anywhere in the hot path.
        runs = [b""] * 97 + [bytes([c]) * 16384 for c in range(97, 123)]
        # Rotate left by one byte, then turn letters into 's' while
        # deleting whitespace: the input line becomes its own struct
        # format, its counts serving as the field widths.
        fmt = (data[1:] + data[:1]).translate(
            bytes.maketrans(b"abcdefghijklmnopqrstuvwxyz", b"s" * 26),
            b" \t\r\n",
        )
        # Deleting every digit and whitespace byte recovers exactly
        # the letters, in order, as the pack arguments' indices.
        letters = data.translate(None, b"0123456789 \t\r\n")
        out = pack(fmt, *map(runs.__getitem__, letters))
        if b"\x00" in out:
            # A count exceeded the prebuilt run length and pack
            # padded with NULs; redo it the unbounded way.
            out = _fallback(data)
    view = memoryview(out)
    while view:
        view = view[os.write(1, view):]


if __name__ == "__main__":
    main()
