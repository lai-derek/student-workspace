"""A GIF's first picture as PNG, for a service that doesn't read GIF.

The app has no imaging library, and a screenshot saved as GIF is the only picture that needs one.
Format: https://www.w3.org/Graphics/GIF/spec-gif89a.txt
"""

from __future__ import annotations

import struct
import zlib

MAX_PIXELS = 50_000_000


def _blocks(data: bytes, at: int) -> tuple[bytes, int]:
    """The data sub-blocks at a position, joined, and where they end."""
    found = bytearray()
    while size := data[at]:
        found += data[at + 1 : at + 1 + size]
        at += 1 + size
    return bytes(found), at + 1


def _pixels(packed: bytes, bits: int, wanted: int) -> bytearray:
    """GIF's LZW compression undone, stopping at the number of pixels wanted."""
    clear, end = 1 << bits, (1 << bits) + 1
    first = [bytes([value]) for value in range(clear)] + [b"", b""]
    table, width = first[:], bits + 1
    found, previous = bytearray(), b""
    held = have = 0
    for byte in packed:
        held |= byte << have
        have += 8
        while have >= width:
            code = held & ((1 << width) - 1)
            held >>= width
            have -= width
            if code == clear:
                table, width, previous = first[:], bits + 1, b""
                continue
            if code == end or len(found) >= wanted:
                return found[:wanted]
            if code < len(table):
                entry = table[code]
            elif code == len(table) and previous:
                entry = previous + previous[:1]
            else:
                raise ValueError("The GIF is damaged.")
            found += entry
            if previous and len(table) < 4096:
                table.append(previous + entry[:1])
                if len(table) == 1 << width and width < 12:
                    width += 1
            previous = entry
    return found[:wanted]


def gif_to_png(data: bytes) -> bytes:
    """The first picture of a GIF as PNG. ValueError when it can't be read."""
    try:
        if data[:6] not in (b"GIF87a", b"GIF89a"):
            raise ValueError("This isn't a GIF.")
        flags, at = data[10], 13
        colors = b""
        if flags & 0x80:
            size = 3 << ((flags & 7) + 1)
            colors, at = data[at : at + size], at + size
        clear_color = None
        while data[at] == 0x21:  # extensions; one can say which color is see-through
            extension, at = data[at + 1], at + 2
            block, at = _blocks(data, at)
            if extension == 0xF9 and block[0] & 1:
                clear_color = block[3]
        if data[at] != 0x2C:
            raise ValueError("The GIF holds no picture.")
        wide, high, flags = struct.unpack("<HHB", data[at + 5 : at + 10])
        at += 10
        if flags & 0x80:
            size = 3 << ((flags & 7) + 1)
            colors, at = data[at : at + size], at + size
        bits = data[at]
        if not wide * high or wide * high > MAX_PIXELS or not colors or not 2 <= bits <= 8:
            raise ValueError("The GIF is damaged.")
        packed, _end = _blocks(data, at + 1)
    except IndexError, struct.error:
        raise ValueError("The GIF is damaged.") from None
    pixels = _pixels(packed, bits, wide * high).ljust(wide * high, b"\0")
    if pixels and max(pixels) >= len(colors) // 3:
        colors = colors.ljust(768, b"\0")
    order = list(range(high))
    if flags & 0x40:  # interlaced: every 8th row first, then the rows between
        order = [*range(0, high, 8), *range(4, high, 8), *range(2, high, 4), *range(1, high, 2)]
    rows = [b""] * high
    for index, row in enumerate(order):
        rows[row] = b"\0" + pixels[index * wide : (index + 1) * wide]

    def chunk(kind: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))

    see_through = b"" if clear_color is None else chunk(b"tRNS", b"\xff" * clear_color + b"\0")
    return b"".join(
        (
            b"\x89PNG\r\n\x1a\n",
            chunk(b"IHDR", struct.pack(">IIBBBBB", wide, high, 8, 3, 0, 0, 0)),
            chunk(b"PLTE", colors),
            see_through,
            chunk(b"IDAT", zlib.compress(b"".join(rows))),
            chunk(b"IEND", b""),
        )
    )
