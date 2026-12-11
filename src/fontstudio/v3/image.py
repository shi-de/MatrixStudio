"""Image import, deterministic binary generation, instance fitting and pixel drafts."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
import io
import math
from pathlib import Path

from PIL import Image, ImageOps

from fontstudio.core.effects import finish_pixels, prepare_gray
from .model import (Element, ImageParameters, ImageSource, PixelOverride, Rect,
                    check_source, digest, override_signature, rebase_override, validate_document,
                    validate_image_parameters, validate_override)

RENDERER_VERSION = "pillow-image-v3-1"
MAX_PIXELS = 4_194_304


@dataclass(frozen=True)
class ImageRaster:
    pixels: tuple[tuple[int, ...], ...]
    width: int
    height: int
    source_size: tuple[int, int]
    base_size: tuple[int, int]
    diagnostics: tuple[str, ...] = ()


@dataclass(frozen=True)
class FittedImage:
    pixels: tuple[tuple[int, ...], ...]
    origin: tuple[int, int]
    rect: Rect
    base_size: tuple[int, int]


def _decode(source: ImageSource, *, max_source_pixels: int | None = None):
    status = check_source(source)
    if status.state != "valid":
        raise ValueError(f"image source {status.state}: {status.detail}")
    try:
        with Image.open(io.BytesIO(source.original_bytes)) as opened:
            if max_source_pixels is not None and opened.width * opened.height > max_source_pixels:
                raise ValueError("image exceeds supported 4,194,304-pixel processing budget")
            opened.load()
            return opened.convert("RGBA")
    except (OSError, ValueError, Image.DecompressionBombError) as exc:
        raise ValueError(f"invalid image: {exc}") from exc


def import_base_size(width: int, height: int, oled_width: int, oled_height: int) -> tuple[int, int]:
    """Initial contain size only; use integer arithmetic to avoid overflow/round-up."""
    if any(type(value) is not int or value < 1 for value in (width, height, oled_width, oled_height)):
        raise ValueError("image and OLED dimensions must be positive integers")
    # Choose the limiting rational scale without floating-point rounding at the edge.
    numerator, denominator = 1, 1
    for bound, original in ((oled_width, width), (oled_height, height)):
        if bound * denominator < numerator * original:
            numerator, denominator = bound, original
    return (max(1, width * numerator // denominator),
            max(1, height * numerator // denominator))


def import_image(path: str | Path, parameters: ImageParameters | None = None, *,
                 oled_size: tuple[int, int] | None = None) -> tuple[ImageSource, ImageParameters]:
    """Read exactly once; source bytes become the authoritative session copy."""
    path = Path(path)
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise ValueError(f"image read failed: {exc}") from exc
    source = ImageSource.from_bytes(data, str(path.resolve()))
    image = _decode(source, max_source_pixels=MAX_PIXELS)
    params = parameters or ImageParameters()
    # Natural dimensions are measured after crop/rotation/mirroring, before binary processing.
    image = _transform(image, params, crop_only=True)
    if image.width * image.height > MAX_PIXELS:
        raise ValueError("image exceeds supported 4,194,304-pixel processing budget")
    width, height = import_base_size(image.width, image.height, *oled_size) if oled_size else image.size
    params = ImageParameters(**{**params.__dict__, "base_width": width, "base_height": height})
    validate_image_parameters(params)
    return source, params


def _transform(image, params, *, crop_only=False):
    if params.crop is not None:
        left, top, right, bottom = params.crop
        if right > image.width or bottom > image.height:
            raise ValueError("crop rectangle exceeds source image")
        image = image.crop(params.crop)
    if params.rotation:
        image = image.rotate(params.rotation, expand=True,
                             resample=Image.Resampling.BICUBIC if params.smooth else Image.Resampling.NEAREST,
                             fillcolor=(params.background, params.background, params.background, 0))
    if params.mirror_x:
        image = ImageOps.mirror(image)
    if params.mirror_y:
        image = ImageOps.flip(image)
    return image


def _dither(gray, threshold):
    width, height = gray.size
    work = [float(v) for v in gray.getdata()]
    output = [[0] * width for _ in range(height)]
    for y in range(height):
        for x in range(width):
            index = y * width + x
            q = 0 if work[index] < threshold else 255
            output[y][x] = int(q == 0)
            err = work[index] - q
            for dx, dy, factor in ((1, 0, 7), (-1, 1, 3), (0, 1, 5), (1, 1, 1)):
                nx, ny = x + dx, y + dy
                if 0 <= nx < width and ny < height:
                    work[ny * width + nx] += err * factor / 16
    return output


def generate_image(element: Element, *, apply_override=True) -> ImageRaster:
    if element.kind != "image" or not isinstance(element.source, ImageSource):
        raise ValueError("image element required")
    params = element.image_parameters
    validate_image_parameters(params)
    if params.base_width is None:
        raise ValueError("image base dimensions are not set")
    decoded = _decode(element.source)
    source_size = decoded.size
    image = _transform(decoded, params)
    size = (params.base_width, params.base_height)
    if size[0] * size[1] > MAX_PIXELS:
        raise ValueError("image base matrix exceeds supported area")
    resample = Image.Resampling.LANCZOS if params.smooth else Image.Resampling.NEAREST
    image = image.resize(size, resample=resample)
    alpha = image.getchannel("A")
    background = Image.new("RGBA", size, (params.background,) * 3 + (255,))
    background.alpha_composite(image)
    gray = prepare_gray(background.convert("L"), params)
    pixels = _dither(gray, params.threshold) if params.dither else [
        [int(gray.getpixel((x, y)) < params.threshold) for x in range(size[0])]
        for y in range(size[1])]
    # Fully transparent input is always transparent, including after inversion.
    alpha_values = alpha.load()
    for y in range(size[1]):
        for x in range(size[0]):
            if alpha_values[x, y] == 0:
                pixels[y][x] = 0
    pixels = finish_pixels(pixels, params)
    if params.invert:
        for y in range(size[1]):
            for x in range(size[0]):
                if alpha_values[x, y] != 0:
                    pixels[y][x] = 1 - pixels[y][x]
    diagnostics = []
    override = element.image_override
    if override is not None and apply_override:
        validate_override(override)
        expected = override_signature(element, RENDERER_VERSION)
        if (override.signature_version != 1 or override.signature.lower() != expected or
                (override.width, override.height) != size):
            raise ValueError("image pixel override conflict: explicitly keep same-size pixels, regenerate, or cancel")
        pixels = [list(row) for row in override.pixels]
    elif override is not None:
        diagnostics.append("image override is pending explicit conflict resolution")
    return ImageRaster(tuple(tuple(row) for row in pixels), *size, source_size, size, tuple(diagnostics))


def fit_image(raster: ImageRaster, rect: Rect, fit="contain") -> FittedImage:
    if fit not in ("contain", "cover", "stretch"):
        raise ValueError("fit must be contain, cover, or stretch")
    if rect.width * rect.height > MAX_PIXELS:
        raise ValueError("image target exceeds supported processing budget")
    sw, sh = raster.width, raster.height
    if fit == "stretch":
        dw, dh = rect.width, rect.height
        ox = oy = 0
    else:
        ratio = min(rect.width / sw, rect.height / sh) if fit == "contain" else max(rect.width / sw, rect.height / sh)
        dw, dh = max(1, math.floor(sw * ratio + .5)), max(1, math.floor(sh * ratio + .5))
        ox, oy = (rect.width - dw) // 2, (rect.height - dh) // 2
    out = [[0] * rect.width for _ in range(rect.height)]
    for y in range(rect.height):
        sy = math.floor((y - oy + .5) * sh / dh) if oy <= y < oy + dh else -1
        if sy < 0 or sy >= sh:
            continue
        for x in range(rect.width):
            sx = math.floor((x - ox + .5) * sw / dw) if ox <= x < ox + dw else -1
            if 0 <= sx < sw:
                out[y][x] = raster.pixels[sy][sx]
    return FittedImage(tuple(tuple(row) for row in out), (rect.x, rect.y), rect, (sw, sh))


@dataclass(frozen=True)
class ImageConflict:
    kind: str
    old_size: tuple[int, int]
    new_size: tuple[int, int]


class ImagePixelDraft:
    """Fixed-target local point-edit history; apply is one atomic document command."""
    def __init__(self, session, element_id):
        self.session, self.element_id = session, element_id
        self.session_id, self.revision = session.session_id, session.revision
        self._base = session.document.elements[element_id]
        if self._base.kind != "image":
            raise ValueError("image element required")
        self._fingerprint = digest(repr(self._base).encode())
        self.raster = generate_image(self._base)
        self.signature = override_signature(self._base, RENDERER_VERSION)
        self._values = [self.raster.pixels]
        self._cursor = 0
        self._patches = [{}]
        self.closed = False

    @property
    def pixels(self): return self._values[self._cursor]
    @property
    def width(self): return self.raster.width
    @property
    def height(self): return self.raster.height
    @property
    def changed(self): return self.pixels != self._values[0]
    @property
    def can_undo(self): return self._cursor > 0
    @property
    def can_redo(self): return self._cursor + 1 < len(self._values)

    def _check(self):
        if self.closed or self.session.session_id != self.session_id or self.session.revision != self.revision:
            raise ValueError("stale_image_draft: session history changed")
        current = self.session.document.elements.get(self.element_id)
        if current is None or digest(repr(current).encode()) != self._fingerprint:
            raise ValueError("stale_image_draft: target changed")

    def set_pixels(self, pixels):
        self._check()
        matrix = tuple(tuple(row) for row in pixels)
        validate_override(PixelOverride(matrix, self.width, self.height, self.signature))
        if matrix == self.pixels: return False
        patch = dict(self._patches[self._cursor])
        for y, row in enumerate(matrix):
            for x, bit in enumerate(row):
                if bit != self.pixels[y][x]:
                    patch[(x, y)] = bit
        self._patches = self._patches[:self._cursor + 1] + [patch]
        self._values = self._values[:self._cursor + 1] + [matrix]
        self._cursor += 1
        return True

    def undo(self):
        self._check()
        if not self.can_undo: return False
        self._cursor -= 1
        return True

    def redo(self):
        self._check()
        if not self.can_redo: return False
        self._cursor += 1
        return True

    def rebase(self, candidate):
        """Recompute untouched cells while retaining every local undo snapshot."""
        self._check()
        raw = generate_image(candidate, apply_override=False).pixels
        if len(raw) != self.height or len(raw[0]) != self.width:
            raise ValueError("pixel draft dimensions changed; cancel or apply pixels before resizing")
        existing = self._base.image_override
        if existing and existing.base_pixels is None and existing.signature.lower() != override_signature(candidate, RENDERER_VERSION):
            raise ValueError("旧覆盖缺少基准；请先应用参数并明确处理覆盖冲突")
        baseline = (rebase_override(raw, existing) if existing.base_pixels is not None else existing.pixels) if existing else raw
        self._values = [tuple(tuple(patch.get((x, y), baseline[y][x])
                                     for x in range(self.width)) for y in range(self.height)) for patch in self._patches]
        self._base_pixels = raw
        self._candidate = deepcopy(candidate)

    def conflicts(self, candidate: Element):
        if candidate.id != self.element_id or candidate.kind != "image":
            raise ValueError("image candidate must retain target identity")
        raster = generate_image(candidate, apply_override=False)
        old = (self.width, self.height)
        new = (raster.width, raster.height)
        return ImageConflict("changed", old, new) if old != new or candidate.source != self._base.source or candidate.image_parameters != self._base.image_parameters else None

    def apply(self, candidate=None):
        self._check()
        candidate = deepcopy(candidate if candidate is not None else self._base)
        if not self.changed and candidate == self._base:
            self.closed = True
            return False
        raw = generate_image(candidate, apply_override=False).pixels
        if len(raw) != self.height or len(raw[0]) != self.width:
            raise ValueError("pixel draft dimensions changed")
        candidate.image_override = PixelOverride(self.pixels, self.width, self.height,
                                                  override_signature(candidate, RENDERER_VERSION), 1, raw)
        generated = generate_image(candidate)
        for screen in self.session.document.screens.values():
            for inst in screen.instances.values():
                if inst.element_id == self.element_id:
                    fit_image(generated, inst.rect, inst.presentation.fit)
        def change(doc):
            self._check()
            doc.elements[self.element_id] = deepcopy(candidate)
        result = self.session.commit(change)
        self.closed = True
        return result

    def cancel(self): self.closed = True
class ImageEdit:
    """Explicit shared-source/processing transaction with pixel-layer decisions."""
    def __init__(self, session, element_id):
        self.session, self.element_id = session, element_id
        self.session_id, self.revision = session.session_id, session.revision
        self.original = deepcopy(session.document.elements[element_id])
        if self.original.kind != "image":
            raise ValueError("image element required")
        self.candidate = deepcopy(self.original)
        self._fingerprint = digest(repr(self.original).encode())
        self.closed = False

    def _check(self):
        if self.closed or self.session.session_id != self.session_id or self.session.revision != self.revision:
            raise ValueError("stale_image_edit: session history changed")
        current = self.session.document.elements.get(self.element_id)
        if current is None or digest(repr(current).encode()) != self._fingerprint:
            raise ValueError("stale_image_edit: target changed")

    def set_source(self, source, parameters=None):
        self._check()
        candidate = deepcopy(self.original)
        candidate.source = source
        if parameters is not None:
            candidate.image_parameters = parameters
        self.candidate = candidate

    def set_parameters(self, parameters):
        self._check()
        candidate = deepcopy(self.candidate)
        candidate.image_parameters = parameters
        self.candidate = candidate

    def conflict(self):
        self._check()
        if self.original.image_override is None:
            return None
        generated = generate_image(self.candidate, apply_override=False)
        override = self.original.image_override
        signature = override_signature(self.candidate, RENDERER_VERSION)
        if (override.signature_version == 1 and override.signature.lower() == signature and
                (override.width, override.height) == (generated.width, generated.height)):
            return None
        return ImageConflict("changed", (override.width, override.height), (generated.width, generated.height))

    def preview(self):
        self._check()
        return generate_image(self.candidate, apply_override=False)

    def apply(self, decision=None):
        self._check()
        candidate = deepcopy(self.candidate)
        override = self.original.image_override
        conflict = self.conflict()
        if conflict is not None:
            if decision == "keep" and conflict.old_size == conflict.new_size:
                candidate.image_override = PixelOverride(override.pixels, override.width, override.height,
                                                         override_signature(candidate, RENDERER_VERSION))
            elif decision == "merge" and conflict.old_size == conflict.new_size and override.base_pixels is not None:
                raw = generate_image(candidate, apply_override=False).pixels
                candidate.image_override = PixelOverride(rebase_override(raw, override), override.width, override.height,
                                                         override_signature(candidate, RENDERER_VERSION), 1, raw)
            elif decision == "regenerate":
                candidate.image_override = None
            else:
                raise ValueError("image_override_conflict: choose same-size merge or keep, regenerate, or cancel")
        try:
            generated = generate_image(candidate)
            for screen in self.session.document.screens.values():
                for instance in screen.instances.values():
                    if instance.element_id == self.element_id:
                        fit_image(generated, instance.rect, instance.presentation.fit)
        except (ValueError, OSError) as exc:
            raise ValueError(f"image edit failed; original retained: {exc}") from exc
        def change(doc):
            self._check()
            doc.elements[self.element_id] = deepcopy(candidate)
        result = self.session.commit(change)
        self.closed = True
        return result

    def cancel(self):
        self.closed = True
