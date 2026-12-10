"""Synchronous, cancellable rasterization. Builds never mutate the input project."""
from __future__ import annotations

from collections.abc import Callable
from copy import deepcopy
import hashlib
import io
import os
from pathlib import Path
import unicodedata

import freetype
from PIL import Image, ImageOps

from .model import BuildResult, BuiltResource, Glyph, Issue, Project, Resource, effective_resource, is_text_kind
from .effects import prepare_gray, finish_pixels
from fontstudio.validation.schema import validate_project


def file_hash(path) -> str:
    """SHA-256 of file contents; IO errors propagate to the caller."""
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def default_font() -> str:
    """Return an existing font, preferring Windows Microsoft YaHei TTC, or ''."""
    windows = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
    candidates = [windows / name for name in ("msyh.ttc", "msyhbd.ttc", "simhei.ttf", "simsun.ttc", "arial.ttf")]
    candidates += [Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
                   Path("/System/Library/Fonts/PingFang.ttc")]
    return next((str(path.resolve()) for path in candidates if path.is_file()), "")


def _cancel(cancel):
    if cancel is not None and cancel():
        raise InterruptedError("fontstudio build cancelled")


def _issue(result, severity, code, message, resource, key=""):
    result.issues.append(Issue(severity, code, message, resource.id, key))


def _characters(resource: Resource, result: BuildResult) -> list[str]:
    characters = []
    seen = set()
    for char in resource.text + resource.extra_text:
        category = unicodedata.category(char)
        if category == "Cc" or char in "\u2028\u2029":
            continue
        if char in seen:
            continue
        seen.add(char)
        characters.append(char)
        if (category in ("Mn", "Mc", "Me", "Cf") or ord(char) >= 0x1F000
                or 0x2600 <= ord(char) <= 0x27FF):
            _issue(result, "warning", "complex_text",
                   "Combining marks, shaping and emoji sequences are rendered as individual codepoints.", resource, char)
    return sorted(characters) if resource.sort else characters


def _check_encoding(char: str, encoding: str) -> None:
    # UTF-32 also rejects isolated surrogates, unlike ord().
    char.encode("utf-32-be" if encoding == "unicode" else encoding, errors="strict")


def _font_glyph(face, char: str, resource: Resource, result: BuildResult) -> Glyph:
    face.set_pixel_sizes(0, resource.pixel_size)
    face.load_char(char, freetype.FT_LOAD_RENDER | freetype.FT_LOAD_TARGET_NORMAL)
    slot = face.glyph
    natural_advance = (slot.advance.x + 32) // 64
    width = min(resource.width, max(1, natural_advance)) if resource.proportional else resource.width
    advance = (natural_advance if resource.proportional else resource.width) + resource.spacing
    pixels = [[0] * width for _ in range(resource.height)]
    bitmap = slot.bitmap
    buffer = bitmap.buffer
    pitch = abs(bitmap.pitch)
    clipped = False
    origin_x = slot.bitmap_left + resource.offset_x
    origin_y = resource.baseline - slot.bitmap_top + resource.offset_y
    for y in range(bitmap.rows):
        row_start = (y if bitmap.pitch >= 0 else bitmap.rows - 1 - y) * pitch
        for x in range(bitmap.width):
            if bitmap.pixel_mode == freetype.FT_PIXEL_MODE_MONO:
                coverage = 255 if buffer[row_start + x // 8] & (128 >> (x % 8)) else 0
            elif bitmap.pixel_mode == freetype.FT_PIXEL_MODE_GRAY:
                coverage = buffer[row_start + x]
            else:
                raise ValueError("unsupported FreeType bitmap pixel mode")
            on = coverage > resource.tolerance and coverage >= resource.threshold
            dx, dy = origin_x + x, origin_y + y
            if 0 <= dx < width and 0 <= dy < resource.height:
                pixels[dy][dx] = coverage
            elif on:
                clipped = True
    if clipped:
        _issue(result, "warning", "clipped_glyph", "Nonblank glyph pixels fall outside the configured cell.", resource, char)
    # Cell pixels already contain the configured translation; do not apply it twice.
    gray = Image.new('L', (width, resource.height))
    gray.putdata([value for row in pixels for value in row])
    values = list(prepare_gray(gray, resource, font=True).getdata())
    pixels = [[int(values[y * width + x] > 0 and values[y * width + x] >= resource.threshold)
               for x in range(width)] for y in range(resource.height)]
    pixels = finish_pixels(pixels, resource)
    return Glyph(char, pixels, advance, ord(char), 0, 0, resource.baseline)


def _image_glyph(source: bytes, resource: Resource) -> Glyph:
    with Image.open(io.BytesIO(source)) as opened:
        image = opened.convert("RGBA")
    if resource.crop is not None:
        left, top, right, bottom = resource.crop
        if right > image.width or bottom > image.height:
            raise ValueError("crop rectangle exceeds source image")
        image = image.crop((left, top, right, bottom))
    resample = Image.Resampling.LANCZOS if resource.smooth else Image.Resampling.NEAREST
    background = (resource.background,) * 3 + (255,)
    if resource.rotation:
        # Pillow only accepts NEAREST/BILINEAR/BICUBIC for rotate.
        image = image.rotate(resource.rotation, expand=True,
                             resample=Image.Resampling.BICUBIC if resource.smooth else Image.Resampling.NEAREST,
                             fillcolor=background)
    if resource.mirror_x:
        image = ImageOps.mirror(image)
    if resource.mirror_y:
        image = ImageOps.flip(image)
    size = (resource.width, resource.height)
    if resource.fit == "cover":
        image = ImageOps.fit(image, size, method=resample)
    elif resource.fit == "stretch":
        image = image.resize(size, resample=resample)
    else:
        image = ImageOps.contain(image, size, method=resample)
    canvas = Image.new("RGBA", size, background)
    canvas.alpha_composite(image, ((size[0] - image.width) // 2, (size[1] - image.height) // 2))
    gray = prepare_gray(canvas.convert("L"), resource)
    values = list(gray.getdata())
    if resource.dither:
        # Floyd-Steinberg in logical dark-foreground space. Threshold is the
        # decision boundary even when dithering is enabled.
        work = [float(value) for value in values]
        output = [0] * len(work)
        width, height = size
        for y in range(height):
            for x in range(width):
                index = y * width + x
                value = work[index]
                quantized = 0 if value < resource.threshold else 255
                output[index] = int(quantized == 0)
                error = value - quantized
                for dx, dy, weight in ((1, 0, 7), (-1, 1, 3), (0, 1, 5), (1, 1, 1)):
                    if 0 <= x + dx < width and y + dy < height:
                        work[(y + dy) * width + x + dx] += error * weight / 16
    else:
        output = [int(value < resource.threshold) for value in values]
    pixels = [output[y * size[0]:(y + 1) * size[0]] for y in range(size[1])]
    pixels = finish_pixels(pixels, resource)
    if resource.invert:
        pixels = [[1 - value for value in row] for row in pixels]
    return Glyph(resource.id, pixels, resource.width + resource.spacing, 0,
                 0, 0, resource.baseline)


def _overrides(resource: Resource, built: BuiltResource, result: BuildResult) -> None:
    # Each character hashes only its own effective settings.
    glyphs = {glyph.key: glyph for glyph in built.glyphs}
    for key, override in resource.overrides.items():
        if override["signature"] != resource.signature(key):
            _issue(result, "error", "stale_override", "Pixel override no longer matches resource settings.", resource, key)
            continue
        glyph = glyphs.get(key)
        if glyph is None:
            _issue(result, "error", "orphan_override", "Pixel override key is absent from this resource.", resource, key)
            continue
        pixels = override["pixels"]
        if len(pixels) != glyph.height or len(pixels[0]) != glyph.width:
            _issue(result, "error", "override_dimensions", "Override dimensions must match the rendered glyph.", resource, key)
            continue
        glyph.pixels = deepcopy(pixels)


def build_project(project: Project, cancel: Callable[[], bool] | None = None) -> BuildResult:
    """Return rasterized resources and diagnostics; configuration/IO errors are Issues.

    Cancellation raises InterruptedError. Source hashes are mandatory and checked
    against the exact bytes passed to FreeType/Pillow. Warnings remain in issues;
    callers should present them before allowing export.
    """
    _cancel(cancel)
    result = BuildResult()
    try:
        validate_project(project)
    except (ValueError, TypeError) as exc:
        result.issues.append(Issue("error", "invalid_config", str(exc)))
        return result
    # Snapshot prevents later UI edits from changing a completed build's metadata.
    project = deepcopy(project)
    for resource in project.resources:
        _cancel(cancel)
        built = BuiltResource(resource)
        result.resources.append(built)
        # Blank font placeholders in mixed projects have no source bytes to render.
        if (is_text_kind(resource.kind) and not (resource.text + resource.extra_text)
                and any(other.kind == "image" or bool(other.text + other.extra_text)
                        for other in project.resources)):
            _overrides(resource, built, result)
            continue
        path = resource.font_path if is_text_kind(resource.kind) else resource.image_path
        expected = resource.font_hash if is_text_kind(resource.kind) else resource.image_hash
        if not path or not expected:
            _issue(result, "error", "source_hash_missing", "Select a source and record its SHA-256 before building.", resource)
            continue
        try:
            source = Path(path).read_bytes()
            if hashlib.sha256(source).hexdigest() != expected.lower():
                _issue(result, "error", "source_hash_mismatch", "Source contents differ from the recorded SHA-256.", resource)
                continue
            if resource.kind == "image":
                _cancel(cancel)
                built.glyphs.append(_image_glyph(source, resource))
            else:
                face = freetype.Face(io.BytesIO(source), index=resource.font_index)
                characters = _characters(resource, result)
                if not characters:
                    _issue(result, "error", "empty_charset", "Font resource contains no printable codepoints.", resource)
                for char in characters:
                    _cancel(cancel)
                    try:
                        _check_encoding(char, project.encoding)
                    except UnicodeError:
                        _issue(result, "error", "unrepresentable_character", f"U+{ord(char):04X} cannot be represented in {project.encoding}.", resource, char)
                        continue
                    if face.get_char_index(ord(char)) == 0:
                        _issue(result, "error", "missing_glyph", f"Font has no glyph for U+{ord(char):04X}.", resource, char)
                        continue
                    built.glyphs.append(_font_glyph(face, char, effective_resource(resource, char), result))
            _overrides(resource, built, result)
        except InterruptedError:
            raise
        except (OSError, ValueError, freetype.FT_Exception, Image.DecompressionBombError) as exc:
            _issue(result, "error", "source_error", str(exc), resource)
    _cancel(cancel)
    if not project.resources:
        result.issues.append(Issue("error", "empty_project", "Project contains no resources."))
    return result
