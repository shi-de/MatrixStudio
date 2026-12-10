"""Strict pixel packing. Padding is a stored bit, never affected by active_low."""
from __future__ import annotations

from .model import Layout


def validate_layout(layout: Layout) -> None:
    if not isinstance(layout, Layout):
        raise ValueError("layout must be a Layout")
    if layout.mode not in ("row", "column", "page"):
        raise ValueError("layout.mode must be row, column or page")
    if layout.bit_order not in ("lsb", "msb"):
        raise ValueError("layout.bit_order must be lsb or msb")
    for name in ("reverse_x", "reverse_y", "active_low", "align"):
        if type(getattr(layout, name)) is not bool:
            raise ValueError(f"layout.{name} must be boolean")
    if type(layout.pad_bit) is not int or layout.pad_bit not in (0, 1):
        raise ValueError("layout.pad_bit must be 0 or 1")


def _dimensions(width: int, height: int) -> None:
    if type(width) is not int or type(height) is not int or width <= 0 or height <= 0:
        raise ValueError("width and height must be positive integers")
    if width > 4096 or height > 4096 or width * height > 4_194_304:
        raise ValueError("pixel matrix exceeds supported dimensions")


def validate_pixels(pixels: list[list[int]]) -> tuple[int, int]:
    if not isinstance(pixels, list) or not pixels or not isinstance(pixels[0], list):
        raise ValueError("pixels must be a nonempty list of rows")
    width, height = len(pixels[0]), len(pixels)
    _dimensions(width, height)
    for row in pixels:
        if not isinstance(row, list) or len(row) != width:
            raise ValueError("pixel matrix must be rectangular")
        if any(type(value) is not int or value not in (0, 1) for value in row):
            raise ValueError("pixels must contain only integer 0 or 1")
    return width, height


def _positions(width: int, height: int, layout: Layout):
    xs = range(width - 1, -1, -1) if layout.reverse_x else range(width)
    ys = range(height - 1, -1, -1) if layout.reverse_y else range(height)
    if layout.mode == "row":
        stride = ((width + 7) // 8) * 8 if layout.align else width
        for sy, y in enumerate(ys):
            for sx, x in enumerate(xs):
                position = sy * stride + sx
                yield x, y, position // 8, position % 8
    elif layout.mode == "column":
        stride = ((height + 7) // 8) * 8 if layout.align else height
        for sx, x in enumerate(xs):
            for sy, y in enumerate(ys):
                position = sx * stride + sy
                yield x, y, position // 8, position % 8
    else:
        for sy, y in enumerate(ys):
            for sx, x in enumerate(xs):
                yield x, y, (sy // 8) * width + sx, sy % 8


def _length(width: int, height: int, layout: Layout) -> int:
    if layout.mode == "page":
        return width * ((height + 7) // 8)
    if not layout.align:
        return (width * height + 7) // 8
    if layout.mode == "row":
        return height * ((width + 7) // 8)
    return width * ((height + 7) // 8)


def pixel_map(width: int, height: int, layout: Layout) -> dict[tuple[int, int], tuple[int, int]]:
    """Map logical (x, y) to a byte index and actual bit index (0 means LSB)."""
    _dimensions(width, height)
    validate_layout(layout)
    return {(x, y): (byte, bit if layout.bit_order == "lsb" else 7 - bit)
            for x, y, byte, bit in _positions(width, height, layout)}


def pack(pixels: list[list[int]], layout: Layout) -> bytes:
    width, height = validate_pixels(pixels)
    validate_layout(layout)
    data = bytearray([255 if layout.pad_bit else 0]) * _length(width, height, layout)
    for x, y, byte, bit in _positions(width, height, layout):
        bit = bit if layout.bit_order == "lsb" else 7 - bit
        value = pixels[y][x] ^ int(layout.active_low)
        data[byte] = (data[byte] & ~(1 << bit)) | (value << bit)
    return bytes(data)


def unpack(data: bytes, width: int, height: int, layout: Layout) -> list[list[int]]:
    _dimensions(width, height)
    validate_layout(layout)
    if not isinstance(data, bytes) or len(data) != _length(width, height, layout):
        raise ValueError("packed data must be bytes of exactly the required length")
    pixels = [[0] * width for _ in range(height)]
    for x, y, byte, bit in _positions(width, height, layout):
        bit = bit if layout.bit_order == "lsb" else 7 - bit
        pixels[y][x] = ((data[byte] >> bit) & 1) ^ int(layout.active_low)
    return pixels
