"""BDF -> upstream bdfconv -> u8g2 compressed C font. No tool discovery."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time

from fontstudio.core.model import Glyph

GCC = Path(r"E:\mingw64\mingw64\bin\gcc.exe")
CONVERTER_SOURCES = (
    "main.c", "bdf_font.c", "bdf_glyph.c", "bdf_parser.c", "bdf_map.c",
    "bdf_rle.c", "bdf_tga.c", "fd.c", "bdf_8x8.c", "bdf_kern.c",
)
CONVERTER_TIMEOUT = 60
BUILD_TIMEOUT = 120
_KEYWORDS = frozenset("""auto break case char const continue default do double else
 enum extern float for goto if inline int long register restrict return short signed
 sizeof static struct switch typedef union unsigned void volatile while _Alignas
 _Alignof _Atomic _Bool _Complex _Generic _Imaginary _Noreturn _Static_assert
 _Thread_local alignas alignof and asm bool catch class constexpr delete explicit
 export false friend mutable namespace new noexcept not nullptr operator or private
 protected public reinterpret_cast requires static_assert template this thread_local
 throw true try typename using virtual wchar_t xor concept consteval constinit
 co_await co_return co_yield dynamic_cast static_cast const_cast decltype char8_t
 char16_t char32_t bitand bitor compl and_eq not_eq or_eq xor_eq""".split())


def _symbol(symbol: str) -> None:
    if (not isinstance(symbol, str)
            or re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,62}", symbol) is None
            or symbol in _KEYWORDS):
        raise ValueError("symbol must be a non-reserved ASCII C identifier (1..63 chars)")


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _checked(glyphs: list[Glyph]) -> list[Glyph]:
    if not glyphs:
        raise ValueError("at least one glyph is required")
    seen: set[int] = set()
    for g in glyphs:
        cp = g.codepoint
        if type(cp) is not int or not 1 <= cp <= 0xFFFE or 0xD800 <= cp <= 0xDFFF:
            raise ValueError("u8g2 requires BMP codepoints U+0001..U+FFFE excluding surrogates")
        if cp in seen:
            raise ValueError(f"duplicate codepoint U+{cp:04X}")
        seen.add(cp)
        for name in ("advance", "offset_x", "offset_y", "baseline"):
            if type(getattr(g, name)) is not int:
                raise ValueError(f"{name} must be an integer")
        if not 0 <= g.advance <= 127:
            raise ValueError("advance must be in 0..127")
        if not 0 <= g.width <= 255 or not 0 <= g.height <= 255:
            raise ValueError("glyph dimensions must be in 0..255")
        if any(len(row) != g.width for row in g.pixels):
            raise ValueError("glyph pixels must be rectangular")
        if any(type(p) not in (int, bool) or p not in (0, 1) for row in g.pixels for p in row):
            raise ValueError("glyph pixels must be binary (0/1)")
        # Empty bitmaps get one blank pixel, so upstream handles spaces reliably.
        h = g.height if g.width and g.height else 1
        bottom = g.baseline - g.offset_y - h
        top = g.baseline - g.offset_y
        if not (-128 <= g.offset_x <= 127 and -128 <= bottom <= 127
                and -128 <= top <= 127):
            raise ValueError("u8g2 offsets and vertical extents must fit signed 8-bit metrics")
    result = sorted(glyphs, key=lambda g: g.codepoint)
    boxes = [_box(g) for g in result]
    left = min(b[2] for b in boxes)
    bottom = min(b[3] for b in boxes)
    right = max(b[2] + b[0] for b in boxes)
    top = max(b[3] + b[1] for b in boxes)
    if right - left > 255 or top - bottom > 255:
        raise ValueError("global font bounding box exceeds 255 pixels")
    return result


def _box(g: Glyph) -> tuple[int, int, int, int]:
    w, h = (g.width, g.height) if g.width and g.height else (1, 1)
    return w, h, g.offset_x, g.baseline - g.offset_y - h


def glyphs_to_bdf(glyphs: list[Glyph]) -> str:
    """Deterministic BDF 2.1, MSB-first rows, numeric Unicode ENCODING.

    Glyph pixels start at (offset_x, offset_y) in a canvas whose baseline is
    Glyph.baseline. At drawing baseline Y, row zero lands at Y+offset_y-baseline.
    """
    glyphs = _checked(glyphs)
    boxes = [_box(g) for g in glyphs]
    left = min(b[2] for b in boxes)
    bottom = min(b[3] for b in boxes)
    right = max(b[2] + b[0] for b in boxes)
    top = max(b[3] + b[1] for b in boxes)
    size = max(1, top - bottom)
    lines = ["STARTFONT 2.1", "FONT -fontstudio-bitmap-medium-r-normal--0-0-75-75-p-0-iso10646-1",
             f"SIZE {size} 75 75", f"FONTBOUNDINGBOX {right-left} {top-bottom} {left} {bottom}",
             "STARTPROPERTIES 4", f"FONT_ASCENT {max(0, top)}",
             f"FONT_DESCENT {max(0, -bottom)}", 'CHARSET_REGISTRY "ISO10646"',
             'CHARSET_ENCODING "1"', "ENDPROPERTIES", f"CHARS {len(glyphs)}"]
    for g in glyphs:
        w, h, x, y = _box(g)
        lines += [f"STARTCHAR uni{g.codepoint:04X}", f"ENCODING {g.codepoint}",
                  f"SWIDTH {round(g.advance * 72000 / (size * 75))} 0",
                  f"DWIDTH {g.advance} 0", f"BBX {w} {h} {x} {y}", "BITMAP"]
        rows = g.pixels if g.width and g.height else [[0]]
        byte_width = (w + 7) // 8
        for row in rows:
            value = 0
            for pixel in row:
                value = (value << 1) | int(pixel)
            value <<= byte_width * 8 - w
            lines.append(value.to_bytes(byte_width, "big").hex().upper())
        lines += ["ENDCHAR"]
    return "\n".join(lines + ["ENDFONT", ""])


def export_bdf(glyphs: list[Glyph], output: Path) -> dict:
    """Atomically write the same offline BDF used by export_u8g2."""
    data = glyphs_to_bdf(glyphs).encode("ascii")
    output = Path(output).resolve()
    with tempfile.TemporaryDirectory(prefix=".fontstudio-", dir=output.parent) as work:
        staged = Path(work) / "font.bdf"
        staged.write_bytes(data)
        os.replace(staged, output)
    return {"adapter": "bdf", "format": "BDF 2.1", "glyph_count": len(glyphs),
            "bdf_sha256": _sha(data)}


def export_u8g2(glyphs: list[Glyph], output: Path, symbol: str, converter: Path, cancel=None) -> dict:
    """Run only the explicitly supplied converter; replace output on success.

    OSError, ValueError, RuntimeError and subprocess errors propagate. A timeout
    or KeyboardInterrupt leaves the old output intact and removes staging files.
    Returned metadata contains neither absolute paths nor timestamps.
    """
    _symbol(symbol)
    if cancel and cancel():
        raise InterruptedError('u8g2 export cancelled')
    bdf = glyphs_to_bdf(glyphs).encode("ascii")
    converter = Path(converter).resolve(strict=True)
    if not converter.is_file():
        raise ValueError("converter must be an explicitly supplied regular file")
    converter_hash = _sha(converter.read_bytes())
    output = Path(output).resolve()
    if output == converter:
        raise ValueError("output must not overwrite converter")
    with tempfile.TemporaryDirectory(prefix=".fontstudio-", dir=output.parent) as work:
        work = Path(work)
        (work / "input.bdf").write_bytes(bdf)
        command = [str(converter), '-b', '0', '-f', '1', '-m', '1-65534',
                   'input.bdf', '-n', symbol, '-o', 'font.c']
        with subprocess.Popen(command, cwd=work, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, shell=False) as process:
            deadline = time.monotonic() + CONVERTER_TIMEOUT
            try:
                while True:
                    if cancel and cancel():
                        raise InterruptedError('u8g2 export cancelled')
                    if time.monotonic() >= deadline:
                        raise subprocess.TimeoutExpired(command, CONVERTER_TIMEOUT)
                    try:
                        stdout, stderr = process.communicate(timeout=0.1)
                        break
                    except subprocess.TimeoutExpired:
                        continue
                if process.returncode:
                    raise subprocess.CalledProcessError(process.returncode, command, stdout, stderr)
            except BaseException:
                process.kill()
                process.communicate()
                raise
        log = stdout + stderr
        if re.search(rb"\b(error|failed|failure)\b", log, re.IGNORECASE):
            raise RuntimeError("bdfconv reported a conversion error")
        generated = work / "font.c"
        if not generated.is_file():
            raise RuntimeError("bdfconv produced no font")
        source = generated.read_text(encoding="ascii")
        count = re.search(r"Glyphs:\s*(\d+)/(\d+)", source)
        declaration = re.search(r"const uint8_t " + re.escape(symbol) + r"\[(\d+)\]", source)
        if (count is None or tuple(map(int, count.groups())) != (len(glyphs), len(glyphs))
                or declaration is None or not 24 <= int(declaration[1]) < 65536
                or "U8G2_FONT_SECTION" not in source or not source.rstrip().endswith(";")):
            raise RuntimeError("bdfconv output is incomplete, too large, or has missing glyphs")
        if _sha(converter.read_bytes()) != converter_hash:
            raise RuntimeError("converter changed during export")
        # Upstream emits no include. Supply it so this is a standalone C unit.
        source = '#include "u8g2.h"\n' + source.replace("\r\n", "\n")
        staged = work / "complete.c"
        staged.write_bytes(source.encode("ascii"))
        metadata = {"adapter": "u8g2", "format": "u8g2 compressed font (bdfconv -f 1 -b 0)",
                    "symbol": symbol, "glyph_count": len(glyphs),
                    "codepoints": sorted(g.codepoint for g in glyphs),
                    "converter_sha256": converter_hash, "bdf_sha256": _sha(bdf),
                    "output_sha256": _sha(staged.read_bytes())}
        if cancel and cancel():
            raise InterruptedError('u8g2 export cancelled before commit')
        os.replace(staged, output)
    return metadata


def build_converter(repo: Path, output: Path, *, gcc: Path = GCC) -> Path:
    """Compile upstream sources with an explicit GCC; never run repo binaries.

    Sources are read from repo/tools/font/bdfconv; all compiler output is staged
    beside output. The repository is never modified.
    """
    repo = Path(repo).resolve(strict=True)
    gcc = Path(gcc).resolve(strict=True)
    sources = [repo / "tools" / "font" / "bdfconv" / name for name in CONVERTER_SOURCES]
    for source in sources:
        if not source.is_file():
            raise FileNotFoundError(source)
    output = Path(output).resolve()
    if output == gcc or repo == output or repo in output.parents:
        raise ValueError("converter output must be outside the source repository and GCC")
    with tempfile.TemporaryDirectory(prefix=".fontstudio-build-", dir=output.parent) as work:
        staged = Path(work) / ("bdfconv.exe" if os.name == "nt" else "bdfconv")
        subprocess.run([str(gcc), "-std=c99", "-O2", *map(str, sources), "-o", str(staged)],
                       cwd=work, capture_output=True, timeout=BUILD_TIMEOUT, check=True, shell=False)
        if not staged.is_file():
            raise RuntimeError("GCC produced no converter")
        os.replace(staged, output)
    return output
