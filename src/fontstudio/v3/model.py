"""Typed in-memory v3 document and validation; no v2 compatibility fields."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field, fields, replace
import hashlib
import json
import math
from pathlib import Path
import re
from uuid import uuid4

HEX = re.compile(r"[0-9a-fA-F]{64}\Z")
GLYPH_FIELDS = frozenset({"pixel_size", "baseline", "offset_x", "offset_y", "spacing",
                          "threshold", "tolerance", "smoothing", "weight", "stroke", "despeckle"})
BOUNDS = {"pixel_size": (1, 4096), "width": (1, 4096), "height": (1, 4096),
          "baseline": (-32768, 32767), "offset_x": (-32768, 32767),
          "offset_y": (-32768, 32767), "spacing": (-32768, 32767),
          "threshold": (0, 255), "tolerance": (0, 255), "weight": (-100, 100),
          "stroke": (-2, 2), "despeckle": (0, 16)}


def new_id() -> str:
    return uuid4().hex


def integer(value: int, name: str, low: int, high: int) -> None:
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"{name} must be an integer in [{low}, {high}]")


def digest(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


from .animation import Animation, RefreshConfig, validate_animation, validate_refresh


@dataclass(frozen=True)
class FontSource:
    path: str = ""
    accepted_sha256: str = ""
    font_index: int = 0
    display_name: str = ""


@dataclass(frozen=True)
class ImageSource:
    original_bytes: bytes = b""
    accepted_sha256: str = ""
    original_path: str = ""

    @classmethod
    def from_bytes(cls, data: bytes, original_path: str = "") -> ImageSource:
        return cls(bytes(data), digest(data), original_path)


@dataclass(frozen=True)
class SourceCheck:
    state: str  # valid / missing / changed / error
    detail: str = ""


def check_source(source: FontSource | ImageSource) -> SourceCheck:
    if isinstance(source, ImageSource):
        if not source.original_bytes or not source.accepted_sha256:
            return SourceCheck("missing", "embedded image source is absent")
        return SourceCheck("valid" if digest(source.original_bytes) == source.accepted_sha256.lower() else "changed",
                           "embedded image digest mismatch" if digest(source.original_bytes) != source.accepted_sha256.lower() else "")
    if not isinstance(source, FontSource):
        raise TypeError("unknown source type")
    if not source.path or not source.accepted_sha256:
        return SourceCheck("missing", "font dependency is not bound")
    try:
        h = hashlib.sha256()
        with open(source.path, "rb") as handle:
            for block in iter(lambda: handle.read(1024 * 1024), b""):
                h.update(block)
    except FileNotFoundError:
        return SourceCheck("missing", "font file is missing")
    except OSError as exc:
        return SourceCheck("error", str(exc))
    return SourceCheck("valid" if h.hexdigest() == source.accepted_sha256.lower() else "changed",
                       "font file changed" if h.hexdigest() != source.accepted_sha256.lower() else "")


@dataclass(frozen=True)
class TextParameters:
    pixel_size: int = 14
    width: int = 16
    height: int = 16
    baseline: int = 14
    offset_x: int = 0
    offset_y: int = 0
    spacing: int = 0
    proportional: bool = False
    threshold: int = 128
    tolerance: int = 0
    smoothing: float = 0
    weight: int = 0
    stroke: int = 0
    despeckle: int = 0


@dataclass(frozen=True)
class ImageParameters:
    # New imports take decoded natural size; None means no image has been decoded yet.
    base_width: int | None = None
    base_height: int | None = None
    crop: tuple[int, int, int, int] | None = None
    rotation: int = 0
    mirror_x: bool = False
    mirror_y: bool = False
    threshold: int = 128
    tolerance: int = 0
    smoothing: float = 0
    weight: int = 0
    stroke: int = 0
    despeckle: int = 0
    dither: bool = False
    smooth: bool = False
    background: int = 255
    invert: bool = False


@dataclass(frozen=True)
class PixelOverride:
    pixels: tuple[tuple[int, ...], ...]
    width: int
    height: int
    signature: str
    signature_version: int = 1
    base_pixels: tuple[tuple[int, ...], ...] | None = None


@dataclass(frozen=True)
class Presentation:
    wrap: str = "smart"
    align: str = "left"
    line_spacing: int = 0
    overflow: str = "mark"
    fit: str = "contain"
    image_align: str = "center"


@dataclass(frozen=True)
class Rect:
    x: int
    y: int
    width: int
    height: int


@dataclass
class Element:
    id: str
    name: str
    kind: str  # text / image
    text: str = ""
    source: FontSource | ImageSource | None = None
    text_parameters: TextParameters | None = None
    glyph_settings: dict[str, dict[str, int | float]] = field(default_factory=dict)
    glyph_overrides: dict[str, PixelOverride] = field(default_factory=dict)
    image_parameters: ImageParameters | None = None
    image_override: PixelOverride | None = None
    default_presentation: Presentation = field(default_factory=Presentation)

    @classmethod
    def text_element(cls, text: str, name: str, source: FontSource | None = None) -> Element:
        return cls(new_id(), name, "text", text=text, source=source or FontSource(), text_parameters=TextParameters())

    @classmethod
    def image_element(cls, name: str, source: ImageSource, parameters: ImageParameters) -> Element:
        return cls(new_id(), name, "image", source=source, image_parameters=parameters)


@dataclass
class Instance:
    id: str
    element_id: str
    rect: Rect
    presentation: Presentation
    z_order: int = 0
    visible: bool = True
    locked: bool = False
    group_id: str | None = None
    animation: Animation = field(default_factory=Animation)


@dataclass
class Screen:
    id: str = field(default_factory=new_id)
    width: int = 128
    height: int = 64
    instances: dict[str, Instance] = field(default_factory=dict)
    groups: dict[str, tuple[str, ...]] = field(default_factory=dict)
    refresh: RefreshConfig = field(default_factory=RefreshConfig)


@dataclass
class ProjectDocument:
    id: str = field(default_factory=new_id)
    schema_version: int = 3
    name: str = "未命名工程"
    elements: dict[str, Element] = field(default_factory=dict)
    screens: dict[str, Screen] = field(default_factory=dict)
    active_screen_id: str = ""
    # Parameter presets and on-disk storage are stage 08. No work content in these fields.
    creation_defaults: dict[str, TextParameters | ImageParameters] = field(default_factory=lambda: {
        "text": TextParameters(), "image": ImageParameters()})
    export_settings: dict[str, object] = field(default_factory=dict)
    retained_legacy: dict[str, object] = field(default_factory=dict)

    def __post_init__(self):
        if not self.screens and not self.active_screen_id:
            screen = Screen()
            self.screens[screen.id] = screen
            self.active_screen_id = screen.id


def effective_parameters(element: Element, character: str) -> TextParameters:
    if element.kind != "text" or not isinstance(element.text_parameters, TextParameters):
        raise ValueError("effective glyph settings require a text element")
    if len(character) != 1 or 0xD800 <= ord(character) <= 0xDFFF:
        raise ValueError("glyph key must be a Unicode scalar")
    patch = element.glyph_settings.get(character, {})
    if set(patch) - GLYPH_FIELDS:
        raise ValueError("unknown glyph setting")
    result = replace(element.text_parameters, **patch)
    validate_text_parameters(result)
    return result


def validate_text_parameters(value: TextParameters):
    if not isinstance(value, TextParameters):
        raise ValueError("text parameters required")
    for name, bounds in BOUNDS.items():
        integer(getattr(value, name), name, *bounds)
    if value.width * value.height > 4_194_304:
        raise ValueError("glyph cell exceeds supported area")
    if type(value.proportional) is not bool or type(value.smoothing) not in (int, float) or not 0 <= value.smoothing <= 3 or not math.isfinite(value.smoothing):
        raise ValueError("invalid text parameter")


def validate_override(value: PixelOverride):
    if not isinstance(value, PixelOverride):
        raise ValueError("invalid pixel override")
    integer(value.width, "override width", 1, 4096)
    integer(value.height, "override height", 1, 4096)
    if value.width * value.height > 4_194_304 or type(value.pixels) is not tuple or len(value.pixels) != value.height:
        raise ValueError("invalid override size")
    if any(type(row) is not tuple or len(row) != value.width or any(type(bit) is not int or bit not in (0, 1) for bit in row) for row in value.pixels):
        raise ValueError("override pixels must be binary rows")
    if value.base_pixels is not None and (type(value.base_pixels) is not tuple or
            len(value.base_pixels) != value.height or
            any(type(row) is not tuple or len(row) != value.width or
                any(type(bit) is not int or bit not in (0, 1) for bit in row)
                for row in value.base_pixels)):
        raise ValueError("override base pixels must match the binary grid")

    if not isinstance(value.signature, str) or not HEX.fullmatch(value.signature):
        raise ValueError("override signature must be SHA-256")
    integer(value.signature_version, "signature version", 1, 65535)

def rebase_override(pixels, override):
    """Apply only explicitly edited cells to a new same-sized generated grid."""
    validate_override(override)
    if override.base_pixels is None:
        raise ValueError("pixel override has no recorded base; choose keep or regenerate")
    if len(pixels) != override.height or any(len(row) != override.width for row in pixels):
        raise ValueError("pixel override dimensions changed; choose regenerate or cancel")
    return tuple(tuple(override.pixels[y][x] if override.pixels[y][x] != override.base_pixels[y][x]
                       else pixels[y][x] for x in range(override.width)) for y in range(override.height))


def override_signature(element: Element, renderer_version: str, character: str | None = None) -> str:
    """Hash only the accepted source and inputs to the base pixel grid (version 1)."""
    if not isinstance(renderer_version, str) or not renderer_version:
        raise ValueError("renderer version is required")
    if element.kind == "text":
        if not isinstance(element.source, FontSource) or character is None:
            raise ValueError("text signature requires a font and glyph scalar")
        params = effective_parameters(element, character)
        source = {"sha256": element.source.accepted_sha256.lower(), "font_index": element.source.font_index}
        dimensions = (params.width, params.height)
    elif element.kind == "image":
        if not isinstance(element.source, ImageSource) or character is not None:
            raise ValueError("image signature does not accept a glyph scalar")
        params = element.image_parameters
        validate_image_parameters(params)
        if params.base_width is None:
            raise ValueError("image base dimensions are not set")
        source = {"sha256": element.source.accepted_sha256.lower()}
        dimensions = (params.base_width, params.base_height)
    else:
        raise ValueError("unknown element kind")
    _source(element.source, element.kind)
    if not source["sha256"]:
        raise ValueError("accepted source identity is required")
    settings = asdict(params)
    settings["smoothing"] = float(settings["smoothing"])
    payload = {"signature_version": 1, "renderer_version": renderer_version,
               "kind": element.kind, "source": source, "character": character,
               "parameters": settings, "dimensions": dimensions}
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)
    return digest(encoded.encode("utf-8"))


def override_is_current(element: Element, renderer_version: str, character: str | None = None) -> bool:
    override = element.glyph_overrides.get(character) if element.kind == "text" else element.image_override
    if override is None:
        return False
    validate_override(override)
    if override.signature_version != 1:
        return False
    params = effective_parameters(element, character) if element.kind == "text" else element.image_parameters
    if check_source(element.source).state != "valid":
        return False
    dimensions = (params.width, params.height) if element.kind == "text" else (params.base_width, params.base_height)
    return (override.width, override.height) == dimensions and override.signature.lower() == override_signature(element, renderer_version, character)

def validate_presentation(value: Presentation):
    if not isinstance(value, Presentation) or value.wrap not in ("smart", "character", "none") or value.align not in ("left", "center", "right") or value.overflow not in ("mark", "clip") or value.fit not in ("contain", "cover", "stretch") or value.image_align != "center":
        raise ValueError("invalid presentation")
    integer(value.line_spacing, "line spacing", -32768, 32767)


def _source(value, kind):
    if kind == "text":
        if not isinstance(value, FontSource) or not isinstance(value.path, str) or "\x00" in value.path:
            raise ValueError("text source must be an external font dependency")
        integer(value.font_index, "font index", 0, 65535)
    else:
        if not isinstance(value, ImageSource) or type(value.original_bytes) is not bytes or not isinstance(value.original_path, str) or "\x00" in value.original_path:
            raise ValueError("image source must retain original bytes")
    if not isinstance(value.accepted_sha256, str) or (value.accepted_sha256 and not HEX.fullmatch(value.accepted_sha256)):
        raise ValueError("invalid accepted source hash")
    if kind == "image" and value.original_bytes and digest(value.original_bytes) != value.accepted_sha256.lower():
        raise ValueError("image source bytes do not match accepted hash")


def validate_document(doc: ProjectDocument):
    if not isinstance(doc, ProjectDocument) or type(doc.schema_version) is not int or doc.schema_version != 3 or not isinstance(doc.id, str) or not doc.id or not isinstance(doc.name, str):
        raise ValueError("invalid v3 document")
    if type(doc.elements) is not dict or type(doc.screens) is not dict or not doc.screens or doc.active_screen_id not in doc.screens:
        raise ValueError("invalid document collections or active screen")
    if type(doc.creation_defaults) is not dict or set(doc.creation_defaults) != {"text", "image"} or not isinstance(doc.creation_defaults["image"], ImageParameters):
        raise ValueError("invalid creation defaults")
    validate_text_parameters(doc.creation_defaults["text"])
    validate_image_parameters(doc.creation_defaults["image"])
    if type(doc.export_settings) is not dict or type(doc.retained_legacy) is not dict:
        raise ValueError("invalid document settings")
    for key, element in doc.elements.items():
        if not isinstance(element, Element) or key != element.id or not key or not isinstance(element.name, str) or element.kind not in ("text", "image"):
            raise ValueError("invalid element")
        if type(element.text) is not str or type(element.glyph_settings) is not dict or type(element.glyph_overrides) is not dict:
            raise ValueError("invalid element content")
        _source(element.source, element.kind)
        validate_presentation(element.default_presentation)
        if element.kind == "text":
            validate_text_parameters(element.text_parameters)
            if element.image_parameters is not None or element.image_override is not None:
                raise ValueError("image fields on text element")
            for char, patch in element.glyph_settings.items():
                if not isinstance(char, str) or len(char) != 1 or 0xD800 <= ord(char) <= 0xDFFF or type(patch) is not dict or set(patch) - GLYPH_FIELDS:
                    raise ValueError("invalid glyph setting key or fields")
                effective_parameters(element, char)
            for char, override in element.glyph_overrides.items():
                if not isinstance(char, str) or len(char) != 1 or 0xD800 <= ord(char) <= 0xDFFF or char not in element.text:
                    raise ValueError("override character is absent")
                validate_override(override)
        else:
            if element.text or element.text_parameters is not None or element.glyph_settings or element.glyph_overrides:
                raise ValueError("text fields on image element")
            validate_image_parameters(element.image_parameters)
            if element.image_override is not None:
                validate_override(element.image_override)
    seen = set()
    for key, screen in doc.screens.items():
        if not isinstance(screen, Screen) or key != screen.id:
            raise ValueError("invalid screen")
        integer(screen.width, "screen width", 1, 16384)
        integer(screen.height, "screen height", 1, 16384)
        validate_refresh(screen.refresh, screen.width, screen.height)
        if type(screen.instances) is not dict or type(screen.groups) is not dict:
            raise ValueError("invalid screen collections")
        for iid, instance in screen.instances.items():
            if not isinstance(instance, Instance) or iid != instance.id or iid in seen or instance.element_id not in doc.elements or not isinstance(instance.rect, Rect):
                raise ValueError("invalid instance reference")
            seen.add(iid)
            for name in ("x", "y"):
                integer(getattr(instance.rect, name), name, -32768, 32767)
            for name in ("width", "height"):
                integer(getattr(instance.rect, name), name, 1, 4096)
            integer(instance.z_order, "z order", -32768, 32767)
            if type(instance.visible) is not bool or type(instance.locked) is not bool:
                raise ValueError("invalid instance flags")
            validate_presentation(instance.presentation)
            validate_animation(instance.animation)
            if instance.group_id is not None and instance.group_id not in screen.groups:
                raise ValueError("invalid group reference")
        grouped = set()
        for gid, members in screen.groups.items():
            if not isinstance(gid, str) or not gid or type(members) is not tuple or not members:
                raise ValueError("invalid group")
            for iid in members:
                if iid in grouped or iid not in screen.instances or screen.instances[iid].group_id != gid:
                    raise ValueError("invalid group membership")
                grouped.add(iid)
        if any(item.group_id is not None and item.id not in grouped for item in screen.instances.values()):
            raise ValueError("unlisted group member")
    identity_ids = [doc.id, *doc.elements, *doc.screens]
    for screen in doc.screens.values():
        identity_ids.extend(screen.instances)
        identity_ids.extend(screen.groups)
    if len(identity_ids) != len(set(identity_ids)):
        raise ValueError("document IDs must be unique across collections")


def validate_image_parameters(value: ImageParameters):
    if not isinstance(value, ImageParameters):
        raise ValueError("image parameters required")
    if (value.base_width is None) != (value.base_height is None):
        raise ValueError("image base dimensions must be paired")
    if value.base_width is not None:
        integer(value.base_width, "image base width", 1, 4096)
        integer(value.base_height, "image base height", 1, 4096)
        if value.base_width * value.base_height > 4_194_304:
            raise ValueError("image base matrix exceeds supported area")
    for name in ("threshold", "tolerance", "weight", "stroke", "despeckle"):
        integer(getattr(value, name), name, *BOUNDS[name])
    for name in ("background",):
        integer(getattr(value, name), name, 0, 255)
    integer(value.rotation, "rotation", -360, 360)
    if type(value.smoothing) not in (int, float) or not 0 <= value.smoothing <= 3 or not math.isfinite(value.smoothing):
        raise ValueError("invalid image smoothing")
    if any(type(getattr(value, name)) is not bool for name in ("mirror_x", "mirror_y", "dither", "smooth", "invert")):
        raise ValueError("invalid image flags")
    if value.crop is not None:
        if type(value.crop) is not tuple or len(value.crop) != 4:
            raise ValueError("invalid crop")
        for n in value.crop:
            integer(n, "crop coordinate", 0, 1_000_000)
        if value.crop[2] <= value.crop[0] or value.crop[3] <= value.crop[1]:
            raise ValueError("invalid crop area")
