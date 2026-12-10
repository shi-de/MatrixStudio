"""Shared, JSON-friendly contracts for object definitions and pixel layouts."""
from __future__ import annotations
from dataclasses import dataclass, field, asdict, replace
import hashlib
import json

_UNSET = object()

GLYPH_SETTING_FIELDS = frozenset({
    "threshold", "tolerance", "smoothing", "weight", "stroke", "despeckle",
    "pixel_size", "baseline", "offset_x", "offset_y", "spacing",
})


@dataclass
class Layout:
    mode: str = "page"
    bit_order: str = "lsb"
    reverse_x: bool = False
    reverse_y: bool = False
    active_low: bool = False
    pad_bit: int = 0
    align: bool = True


@dataclass(frozen=True)
class Animation:
    type: str = "static"
    delay_ms: int = 0
    duration_ms: int = 1000
    repeat: int = 1
    dx: int = 0
    dy: int = 0


def item_animation(item: dict) -> Animation:
    """Return an item's animation, using static defaults for legacy nodes."""
    value = item.get("animation", item.get("display", {}).get("animation", {}))
    return Animation(**value)


@dataclass
class Resource:
    """Version-one-compatible source definition.

    New projects serialize this same data as ``ObjectDefinition`` with kind
    ``text`` or ``image``.  Keeping the fields stable preserves pixel edits.
    """
    id: str = "font1"
    name: str = "正文 16px"
    kind: str = "font"  # font / image / text
    text: str = ""
    extra_text: str = ""
    sort: bool = False
    font_path: str = ""
    font_hash: str = ""
    font_index: int = 0
    pixel_size: int = 14
    width: int = 16
    height: int = 16
    baseline: int = 14
    offset_x: int = 0
    offset_y: int = 0
    spacing: int = 0
    proportional: bool = False
    image_path: str = ""
    image_hash: str = ""
    threshold: int = 128
    dither: bool = False
    fit: str = "contain"
    smooth: bool = False
    background: int = 255
    invert: bool = False
    tolerance: int = 0
    smoothing: int | float = 0
    despeckle: int = 0
    stroke: int = 0
    mirror_x: bool = False
    mirror_y: bool = False
    rotation: int = 0
    crop: list[int] | None = None
    overrides: dict = field(default_factory=dict)
    weight: int = 0
    glyph_settings: dict = field(default_factory=dict)

    def signature(self, key: str | None = None) -> str:
        data = asdict(effective_resource(self, key) if key is not None else self)
        for name in ("overrides", "glyph_settings", "generated_pixels", "source_status", "name", "id",
                     "text", "extra_text", "sort", "font_path", "image_path"):
            data.pop(name, None)
        if data.get("kind") == "text":
            data["kind"] = "font"
        if isinstance(data["smoothing"], float) and data["smoothing"].is_integer():
            data["smoothing"] = int(data["smoothing"])
        for name in ("tolerance", "smoothing", "despeckle", "stroke", "weight"):
            if not data[name]:
                data.pop(name)
        return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


@dataclass
class ObjectDefinition(Resource):
    """A complete user-created text or image object."""
    kind: str = "text"
    generated_pixels: dict[str, list[list[int]]] = field(default_factory=dict)
    source_status: str = "unknown"  # unknown / valid / missing / changed


def is_text_kind(kind: str) -> bool:
    return kind in ("text", "font")


def effective_resource(resource: Resource, key: str) -> Resource:
    return replace(resource, **resource.glyph_settings.get(key, {}))


@dataclass
class LayoutInstance:
    """A placement of an object definition on a screen profile."""
    id: str
    object_id: str
    x: int = 0
    y: int = 0
    z_order: int = 0
    visible: bool = True
    display: dict = field(default_factory=dict)
    glyph_key: str = ""

    @property
    def resource_id(self) -> str:
        return self.object_id

    @resource_id.setter
    def resource_id(self, value: str) -> None:
        self.object_id = value

    @property
    def key(self) -> str:
        return self.glyph_key or self.object_id

    @key.setter
    def key(self, value: str) -> None:
        self.glyph_key = value

    def _mapping(self) -> dict:
        value = {"id": self.id, "object_id": self.object_id, "x": self.x,
                 "y": self.y, "z_order": self.z_order, "visible": self.visible,
                 "resource_id": self.object_id, "key": self.key}
        if self.display:
            value["display"] = self.display
        if self.glyph_key:
            value["glyph_key"] = self.glyph_key
        return value

    def __getitem__(self, name):
        if name == "animation":
            return self.display.get("animation")
        return self._mapping()[name]

    def __setitem__(self, name, value) -> None:
        if name in ("id", "object_id", "x", "y", "z_order", "visible", "display", "glyph_key"):
            setattr(self, name, value)
        elif name == "resource_id":
            self.object_id = value
        elif name == "key":
            self.glyph_key = value
        elif name == "animation":
            self.display["animation"] = value
        else:
            raise KeyError(name)

    def __delitem__(self, name) -> None:
        if name == "display":
            self.display = {}
        elif name == "glyph_key":
            self.glyph_key = ""
        elif name == "animation":
            self.display.pop("animation", None)
        else:
            raise KeyError(name)

    def __iter__(self):
        return iter(self._mapping())

    def __len__(self):
        return len(self._mapping())

    def keys(self):
        return self._mapping().keys()

    def items(self):
        return self._mapping().items()

    def get(self, name, default=None):
        if name == "animation":
            return self.display.get("animation", default)
        return self._mapping().get(name, default)

    def clear(self) -> None:
        self.id = self.object_id = ""
        self.x = self.y = self.z_order = 0
        self.visible = True
        self.display.clear()
        self.glyph_key = ""

    def update(self, value=None, **kwargs) -> None:
        values = dict(value or {})
        values.update(kwargs)
        for name, item in values.items():
            self[name] = item

    @classmethod
    def from_mapping(cls, value) -> "LayoutInstance":
        if isinstance(value, cls):
            return value
        display = dict(value.get("display", {}))
        if "animation" in value and "animation" not in display:
            display["animation"] = dict(value["animation"])
        object_id = value.get("object_id", value.get("resource_id", ""))
        if "glyph_key" in value:
            glyph_key = value.get("glyph_key", "")
        else:
            glyph_key = value.get("key", "")
            if glyph_key == object_id:
                glyph_key = ""
        return cls(id=value["id"], object_id=object_id, x=value.get("x", 0), y=value.get("y", 0),
                   z_order=value.get("z_order", 0), visible=value.get("visible", True),
                   display=display, glyph_key=glyph_key)

    def as_mapping(self) -> dict:
        value = self._mapping()
        if "animation" in self.display:
            value["animation"] = dict(self.display["animation"])
        return value


@dataclass(frozen=True)
class ScreenProfile:
    """Display identity plus actual pixel, packing and coordinate rules."""
    profile_id: str = "oled-mono-128x64"
    display_class: str = "monochrome_oled"
    width: int = 128
    height: int = 64
    color_mode: str = "mono"
    packing_rules: tuple[str, ...] = ("page", "row", "column")
    coordinate_rules: str = "origin=top-left,x-right,y-down,clip-explicit"
    renderer_notes: str = "Monochrome OLED raster preview; no controller or transport is generated"


SCREEN_PROFILES = {
    "oled-mono-128x32": ScreenProfile(profile_id="oled-mono-128x32", height=32,
                                       renderer_notes="Common 0.91 inch monochrome OLED; controller is not implied"),
    "oled-mono-128x64": ScreenProfile(),
}


def screen_profile_for(width: int, height: int) -> ScreenProfile:
    for profile in SCREEN_PROFILES.values():
        if profile.width == width and profile.height == height:
            return profile
    return ScreenProfile(profile_id=f"mono-custom-{width}x{height}", width=width, height=height,
                         renderer_notes="Custom monochrome pixel canvas; controller and transport are not generated")


@dataclass(init=False)
class Project:
    """Project container with v1 names kept as live compatibility aliases."""

    version: int
    name: str
    resources: list[Resource]
    screen_items: list[LayoutInstance]
    screen_profile: ScreenProfile
    layout: Layout
    encoding: str
    template: str
    symbol: str
    custom_template: str
    screen_width: int
    screen_height: int
    preview_text: str
    screen_layout_enabled: bool
    oled_refresh: dict

    def __init__(self, *, version=2, name="未命名项目", resources=None, objects=None,
                 screen_items=_UNSET, layout_instances=_UNSET, screen_profile=None,
                 layout=None, encoding="unicode", template="standard",
                 symbol="fontstudio_assets", custom_template="/* {name} */\\n{data}\\n",
                 screen_width=128, screen_height=64, preview_text="",
                 screen_layout_enabled=False, oled_refresh=None):
        self.version = version
        self.name = name
        self.resources = objects if objects is not None else (resources or [])
        raw_items = layout_instances if layout_instances is not _UNSET else (screen_items if screen_items is not _UNSET else [])
        if isinstance(raw_items, list):
            self.screen_items = []
            for item in raw_items:
                try:
                    self.screen_items.append(LayoutInstance.from_mapping(item))
                except (AttributeError, KeyError, TypeError, ValueError):
                    self.screen_items.append(item)
        else:
            self.screen_items = raw_items
        self.screen_profile = screen_profile or screen_profile_for(screen_width, screen_height)
        self.layout = layout or Layout()
        self.encoding = encoding
        self.template = template
        self.symbol = symbol
        self.custom_template = custom_template
        self.screen_width = screen_width
        self.screen_height = screen_height
        self.preview_text = preview_text
        self.screen_layout_enabled = screen_layout_enabled
        self.oled_refresh = oled_refresh or {}

    @property
    def objects(self) -> list[Resource]:
        return self.resources

    @objects.setter
    def objects(self, value) -> None:
        self.resources = value

    @property
    def layout_instances(self) -> list[LayoutInstance]:
        return self.screen_items

    @layout_instances.setter
    def layout_instances(self, value) -> None:
        self.screen_items = [LayoutInstance.from_mapping(item) for item in value]


@dataclass
class Glyph:
    key: str
    pixels: list[list[int]]
    advance: int
    codepoint: int = 0
    offset_x: int = 0
    offset_y: int = 0
    baseline: int = 0

    @property
    def width(self) -> int:
        return len(self.pixels[0]) if self.pixels else 0

    @property
    def height(self) -> int:
        return len(self.pixels)


@dataclass
class Issue:
    severity: str
    code: str
    message: str
    resource_id: str = ""
    key: str = ""


@dataclass
class BuiltResource:
    resource: Resource
    glyphs: list[Glyph] = field(default_factory=list)


@dataclass
class BuildResult:
    resources: list[BuiltResource] = field(default_factory=list)
    issues: list[Issue] = field(default_factory=list)

    @property
    def errors(self) -> list[Issue]:
        return [issue for issue in self.issues if issue.severity == "error"]
