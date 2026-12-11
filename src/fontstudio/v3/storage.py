"""Strict, versioned project, parameter preset and local preference persistence.

Each write flushes a same-directory temporary file, parses and validates that file,
then replaces the destination. This protects the previous file on pre-replace
failures; it does not promise a multi-file or power-loss transaction.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict, fields
import base64
import io
import json
import math
import os
from pathlib import Path
import tempfile

from PIL import Image

from .model import (Animation, RefreshConfig, Element, FontSource, ImageParameters, ImageSource, Instance,
                    PixelOverride, Presentation, ProjectDocument, Rect, Screen,
                    TextParameters, digest, integer, validate_document)

PROJECT_FORMAT = "fontstudio-project"
PROJECT_VERSION = 3
PRESET_FORMAT = "fontstudio-parameter-preset"
PRESET_VERSION = 1
PREFERENCE_FORMAT = "fontstudio-local-preferences"
PREFERENCE_VERSION = 1

PRESET_FIELDS = {
    "font": frozenset(asdict(TextParameters())) | {"path", "accepted_sha256", "font_index", "display_name"},
    "image": frozenset(asdict(ImageParameters())) - {"crop"},
    "screen": frozenset({"width", "height"}),
    "bytes": frozenset({"mode", "bit_order", "reverse_x", "reverse_y", "active_low", "pad_bit", "align"}),
    "output": frozenset({"encoding", "template", "symbol", "custom_template"}),
}


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON field: {key}")
        result[key] = value
    return result


def _invalid_constant(value):
    raise ValueError(f"invalid JSON constant: {value}")


def _read_json(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"),
                          object_pairs_hook=_unique_pairs, parse_constant=_invalid_constant)
    except (UnicodeError, RecursionError) as exc:
        raise ValueError("invalid JSON document") from exc


def _json_value(value):
    """Reject non-JSON types and nonfinite numbers, including exponent overflow."""
    if value is None or type(value) in (str, bool, int):
        return
    if type(value) is float and math.isfinite(value):
        return
    if type(value) in (list, tuple):
        for item in value:
            _json_value(item)
        return
    if type(value) is dict and all(type(key) is str for key in value):
        for item in value.values():
            _json_value(item)
        return
    raise ValueError("invalid JSON value")


def _atomic_json(path, value, validator):
    target = Path(path)
    _json_value(value)
    # Arrays and mapping insertion order retain document/instance tie order.
    data = (json.dumps(value, ensure_ascii=True, indent=2, allow_nan=False) + "\n").encode("utf-8")
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="wb", prefix=f".{target.name}.", suffix=".tmp",
                                         dir=target.parent, delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        parsed = _read_json(temporary)
        # Compare serialized values too: Python equality treats True and 1 as
        # equal, which is insufficient for strict persisted snapshot identity.
        serialized = (json.dumps(parsed, ensure_ascii=True, indent=2, allow_nan=False) + "\n").encode("utf-8")
        if serialized != data:
            raise ValueError("serialized temporary file differs from save snapshot")
        validator(parsed)
        os.replace(temporary, target)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _keys(value, expected):
    if type(value) is not dict or set(value) != set(expected):
        raise ValueError("invalid or unknown persisted fields")


def _string(value, name, *, identity=False):
    if type(value) is not str or (identity and (not value or "\x00" in value)):
        raise ValueError(f"invalid {name}")
    return value


def _list(value, name):
    if type(value) is not list:
        raise ValueError(f"{name} must be an array")
    return value


def _mapping(value, name):
    if type(value) is not dict or any(type(key) is not str for key in value):
        raise ValueError(f"{name} must be an object")
    return value


def _dataclass_from_data(cls, data):
    _keys(data, {item.name for item in fields(cls)})
    defaults = asdict(cls()) if cls is not Rect else {"x": 0, "y": 0, "width": 1, "height": 1}
    value = dict(data)
    for name, default in defaults.items():
        item = value[name]
        if cls is ImageParameters and name == "crop":
            if item is not None:
                _list(item, "crop")
                if len(item) != 4 or any(type(n) is not int for n in item):
                    raise ValueError("invalid crop coordinates")
                value[name] = tuple(item)
        elif cls is ImageParameters and name in ("base_width", "base_height"):
            if item is not None and type(item) is not int:
                raise ValueError(f"{name} must be an integer or null")
        elif name == "smoothing":
            if type(item) not in (int, float) or not 0 <= item <= 3 or not math.isfinite(item):
                raise ValueError("smoothing must be a finite number")
        elif type(item) is not type(default):
            raise ValueError(f"invalid {cls.__name__}.{name} type")
    return cls(**value)

def _font_from_data(data, project_path=None):
    if type(data) is not dict or set(data) not in ({"path", "accepted_sha256", "font_index"},
                                                  {"path", "accepted_sha256", "font_index", "display_name"}):
        raise ValueError("invalid or unknown persisted fields")
    _string(data["path"], "font path")
    _string(data["accepted_sha256"], "font checksum")
    display_name = _string(data.get("display_name", ""), "font display name")
    if len(display_name) > 120 or "\x00" in display_name:
        raise ValueError("invalid font display name")
    integer(data["font_index"], "font index", 0, 65535)
    path = data["path"]
    if "\x00" in path:
        raise ValueError("invalid font path")
    if path and project_path is not None and not Path(path).is_absolute():
        path = str((Path(project_path).resolve().parent / path).resolve())
    source = FontSource(path, data["accepted_sha256"], data["font_index"], display_name)
    # Validate the identity without opening the external dependency.
    from .model import HEX
    if source.accepted_sha256 and not HEX.fullmatch(source.accepted_sha256):
        raise ValueError("invalid accepted font checksum")
    return source


def _font_to_data(source, project_path=None):
    data = asdict(source)
    if source.path and project_path is not None:
        absolute = Path(source.path).resolve()
        try:
            data["path"] = os.path.relpath(absolute, Path(project_path).resolve().parent)
        except ValueError:  # Different Windows drives cannot have a relative path.
            data["path"] = str(absolute)
    return data


def _override_to_data(value):
    data = {"pixels": [list(row) for row in value.pixels], "width": value.width, "height": value.height,
            "signature": value.signature, "signature_version": value.signature_version}
    if value.base_pixels is not None:
        data["base_pixels"] = [list(row) for row in value.base_pixels]
    return data


def _override_from_data(value):
    if set(value) not in ({"pixels", "width", "height", "signature", "signature_version"},
                          {"pixels", "width", "height", "signature", "signature_version", "base_pixels"}):
        raise ValueError("invalid or unknown persisted fields")
    rows = _list(value["pixels"], "override pixels")
    base = value.get("base_pixels")
    if base is not None:
        base = tuple(tuple(_list(row, "base pixel row")) for row in _list(base, "override base pixels"))
    return PixelOverride(tuple(tuple(_list(row, "pixel row")) for row in rows), value["width"],
                         value["height"], value["signature"], value["signature_version"], base)


def _element_to_data(element, project_path=None):
    if isinstance(element.source, FontSource):
        source = {"kind": "font", **_font_to_data(element.source, project_path)}
    elif isinstance(element.source, ImageSource):
        source = {"kind": "image" if element.source.original_bytes else "legacy_missing_image",
                  "original_bytes": base64.b64encode(element.source.original_bytes).decode("ascii"),
                  "accepted_sha256": element.source.accepted_sha256,
                  "original_path": element.source.original_path}
    else:
        raise ValueError("invalid element source")
    params = asdict(element.image_parameters) if element.image_parameters else None
    if params and params["crop"] is not None:
        params["crop"] = list(params["crop"])
    return {"id": element.id, "name": element.name, "kind": element.kind, "text": element.text,
            "source": source, "text_parameters": asdict(element.text_parameters) if element.text_parameters else None,
            "glyph_settings": deepcopy(element.glyph_settings),
            "glyph_overrides": {key: _override_to_data(value) for key, value in element.glyph_overrides.items()},
            "image_parameters": params,
            "image_override": _override_to_data(element.image_override) if element.image_override else None,
            "default_presentation": asdict(element.default_presentation)}
def _element_from_data(data, project_path=None):
    _keys(data, {"id", "name", "kind", "text", "source", "text_parameters", "glyph_settings",
                 "glyph_overrides", "image_parameters", "image_override", "default_presentation"})
    _string(data["id"], "element ID", identity=True)
    for name in ("name", "kind", "text"):
        _string(data[name], name)
    source_data = _mapping(data["source"], "source")
    if source_data.get("kind") == "font":
        if set(source_data) not in ({"kind", "path", "accepted_sha256", "font_index"},
                                    {"kind", "path", "accepted_sha256", "font_index", "display_name"}):
            raise ValueError("invalid or unknown persisted fields")
        source = _font_from_data({key: value for key, value in source_data.items() if key != "kind"}, project_path)
    elif source_data.get("kind") in ("image", "legacy_missing_image"):
        _keys(source_data, {"kind", "original_bytes", "accepted_sha256", "original_path"})
        for name in ("original_bytes", "accepted_sha256", "original_path"):
            _string(source_data[name], name)
        try:
            raw = base64.b64decode(source_data["original_bytes"], validate=True)
        except (ValueError, TypeError) as exc:
            raise ValueError("invalid embedded image encoding") from exc
        if source_data["kind"] == "image" and not raw:
            raise ValueError("embedded image bytes are missing")
        if raw and digest(raw) != source_data["accepted_sha256"].lower():
            raise ValueError("embedded image checksum mismatch")
        if not raw and (not source_data["original_path"] or not source_data["accepted_sha256"]):
            raise ValueError("missing legacy image needs its original path and accepted checksum")
        if raw and source_data["kind"] == "legacy_missing_image":
            raise ValueError("legacy missing image marker cannot contain embedded bytes")
        if raw:
            try:
                with Image.open(io.BytesIO(raw)) as opened:
                    opened.verify()
                with Image.open(io.BytesIO(raw)) as opened:
                    opened.load()
            except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as exc:
                raise ValueError(f"invalid embedded image: {exc}") from exc
        source = ImageSource(raw, source_data["accepted_sha256"], source_data["original_path"])
    else:
        raise ValueError("unknown source kind")
    text_params = _dataclass_from_data(TextParameters, data["text_parameters"]) if data["text_parameters"] is not None else None
    image_params = _dataclass_from_data(ImageParameters, data["image_parameters"]) if data["image_parameters"] is not None else None
    settings = deepcopy(_mapping(data["glyph_settings"], "glyph settings"))
    overrides = {key: _override_from_data(value) for key, value in _mapping(data["glyph_overrides"], "glyph overrides").items()}
    image_override = _override_from_data(data["image_override"]) if data["image_override"] is not None else None
    return Element(data["id"], data["name"], data["kind"], data["text"], source,
                   text_params, settings, overrides, image_params, image_override,
                   _dataclass_from_data(Presentation, data["default_presentation"]))


def _index_unique(items, name):
    result = {}
    for item in items:
        _string(item.id, f"{name} ID", identity=True)
        if item.id in result:
            raise ValueError(f"duplicate {name} ID: {item.id}")
        result[item.id] = item
    return result


def _export_settings(data, project_path=None, *, saving=False):
    _mapping(data, "export settings")
    if set(data) - {"creation_font", "bytes", "output"}:
        raise ValueError("unknown project export setting")
    result = deepcopy(data)
    if "creation_font" in result:
        source = _font_from_data(result["creation_font"], None if saving else project_path)
        result["creation_font"] = _font_to_data(source, project_path if saving else None)
    from .presets import validate_preset_values
    for category in ("bytes", "output"):
        if category in result:
            validate_preset_values(category, result[category])
    return result


def document_to_data(document, *, project_path=None):
    """Return detached JSON data; optional destination controls relative font paths."""
    document = deepcopy(document)
    validate_document(document)
    defaults = {key: asdict(value) for key, value in document.creation_defaults.items()}
    if defaults["image"]["crop"] is not None:
        defaults["image"]["crop"] = list(defaults["image"]["crop"])
    data = {"format": PROJECT_FORMAT, "format_version": PROJECT_VERSION,
            "id": document.id, "schema_version": document.schema_version, "name": document.name,
            "elements": [_element_to_data(item, project_path) for item in document.elements.values()],
            "screens": [{"id": screen.id, "width": screen.width, "height": screen.height,
                         "instances": [{"id": item.id, "element_id": item.element_id,
                                        "rect": asdict(item.rect), "presentation": asdict(item.presentation),
                                        "z_order": item.z_order, "visible": item.visible,
                                        "locked": item.locked, "group_id": item.group_id,
                                        "animation": asdict(item.animation)}
                                       for item in screen.instances.values()],
                         "groups": {key: list(value) for key, value in screen.groups.items()},
                         "refresh": {**asdict(screen.refresh), "tile_area": list(screen.refresh.tile_area) if screen.refresh.tile_area else None}}
                        for screen in document.screens.values()],
            "active_screen_id": document.active_screen_id,
            "creation_defaults": defaults,
            "export_settings": _export_settings(document.export_settings, project_path, saving=True),
            "retained_legacy": deepcopy(document.retained_legacy)}
    document_from_data(data, project_path=project_path)
    return data


def document_from_data(data, *, project_path=None):
    """Parse v3 only; absent/changed external fonts are retained for rendering diagnostics."""
    _mapping(data, "project")
    if data.get("format") != PROJECT_FORMAT:
        raise ValueError("legacy or unsupported project format; explicit migration is required (stage 10)")
    if type(data.get("format_version")) is not int or data["format_version"] != PROJECT_VERSION:
        raise ValueError("unsupported v3 project format/version")
    _keys(data, {"format", "format_version", "id", "schema_version", "name", "elements", "screens",
                 "active_screen_id", "creation_defaults", "export_settings", "retained_legacy"})
    _json_value(data)
    missing = [item for item in _list(data["elements"], "elements") if type(item) is dict
               and type(item.get("source")) is dict and item["source"].get("kind") == "legacy_missing_image"]
    if missing:
        retained = _mapping(data["retained_legacy"], "retained legacy")
        raw = _mapping(retained.get("raw"), "legacy source snapshot")
        if type(raw.get("version")) is not int or raw["version"] not in (1, 2):
            raise ValueError("missing image requires a migrated v1/v2 source snapshot")
        resources = raw.get("objects" if raw["version"] == 2 else "resources")
        _list(resources, "legacy image resources")
        source_path = retained.get("source_path")
        if type(source_path) is not str or not Path(source_path).is_absolute():
            raise ValueError("missing image requires the original legacy project path")
        identities = {(str((Path(source_path).parent / item["image_path"]).resolve()), item["image_hash"])
                      for item in resources if type(item) is dict and item.get("kind") == "image"
                      and type(item.get("image_path")) is str and item["image_path"]
                      and type(item.get("image_hash")) is str and item["image_hash"]}
        for item in missing:
            source = item["source"]
            if (source.get("original_path"), source.get("accepted_sha256")) not in identities:
                raise ValueError("missing image does not match migrated legacy source identity")
    _string(data["id"], "document ID", identity=True)
    _string(data["name"], "document name")
    _string(data["active_screen_id"], "active screen ID", identity=True)
    integer(data["schema_version"], "schema version", 3, 3)
    elements = _index_unique((_element_from_data(value, project_path) for value in _list(data["elements"], "elements")), "element")
    screens = []
    for value in _list(data["screens"], "screens"):
        _keys(value, {"id", "width", "height", "instances", "groups", "refresh"})
        refresh_data = _mapping(value.get("refresh", {}), "screen refresh")
        _keys(refresh_data, {"buffer_mode", "api", "controller", "tile_area"})
        refresh_data = {**refresh_data, "tile_area": tuple(refresh_data["tile_area"]) if refresh_data.get("tile_area") is not None else None}
        refresh = RefreshConfig(**refresh_data)
        instances = []
        for item in _list(value["instances"], "instances"):
            _keys(item, {"id", "element_id", "rect", "presentation", "z_order", "visible", "locked", "group_id", "animation"})
            _string(item["element_id"], "element reference", identity=True)
            if item["group_id"] is not None:
                _string(item["group_id"], "group reference", identity=True)
            animation_data = _mapping(item.get("animation", {}), "animation")
            _keys(animation_data, {"type", "delay_ms", "duration_ms", "repeat", "dx", "dy"})
            instances.append(Instance(item["id"], item["element_id"], _dataclass_from_data(Rect, item["rect"]),
                                      _dataclass_from_data(Presentation, item["presentation"]), item["z_order"],
                                      item["visible"], item["locked"], item["group_id"], Animation(**animation_data)))
        groups = {}
        for key, members in _mapping(value["groups"], "groups").items():
            _string(key, "group ID", identity=True)
            groups[key] = tuple(_string(member, "group member", identity=True) for member in _list(members, "group members"))
        screens.append(Screen(value["id"], value["width"], value["height"], _index_unique(instances, "instance"), groups, refresh))
    if not screens:
        raise ValueError("project must contain at least one screen")
    defaults = data["creation_defaults"]
    _keys(defaults, {"text", "image"})
    document = ProjectDocument(data["id"], data["schema_version"], data["name"], elements,
                               _index_unique(screens, "screen"), data["active_screen_id"],
                               {"text": _dataclass_from_data(TextParameters, defaults["text"]),
                                "image": _dataclass_from_data(ImageParameters, defaults["image"])},
                               _export_settings(data["export_settings"], project_path),
                               deepcopy(_mapping(data["retained_legacy"], "retained legacy")))
    validate_document(document)
    return document


def save_project(document, path):
    """Save a detached snapshot; caller marks exactly that snapshot saved on success."""
    payload = document_to_data(document, project_path=path)
    _atomic_json(path, payload, lambda data: document_from_data(data, project_path=path))


def load_project(path):
    return document_from_data(_read_json(path), project_path=path)


def _preset_payload(data):
    _keys(data, {"format", "version", "category", "name", "values"})
    if data["format"] != PRESET_FORMAT or type(data["version"]) is not int or data["version"] != PRESET_VERSION:
        raise ValueError("unsupported parameter preset format/version")
    if type(data["name"]) is not str or not data["name"].strip() or "\x00" in data["name"]:
        raise ValueError("invalid preset name")
    from .presets import validate_preset_values
    validate_preset_values(data["category"], data["values"])
    return deepcopy(data)


def save_preset(category, name, values, directory, *, path=None):
    payload = _preset_payload({"format": PRESET_FORMAT, "version": PRESET_VERSION,
                               "category": category, "name": name, "values": values})
    # Names are display labels. Hash them so separators, traversal and platform
    # reserved names can never escape the selected directory.
    target = Path(path) if path is not None else Path(directory) / f"{category}-{digest(name.encode('utf-8'))}.json"
    _atomic_json(target, payload, _preset_payload)
    return target


def load_preset(path):
    return _preset_payload(_read_json(path))


THEME_DEFAULTS = {"appearance": "system", "accent": "#65529A"}
THEME_PRESETS = {"purple": "#65529A", "blue": "#2563EB", "green": "#16835D",
                 "orange": "#D97706", "pink": "#DB2777"}


def validate_theme(value):
    """Theme belongs only to local V3 preferences; require an opaque RGB color."""
    import re
    _keys(value, {"appearance", "accent"})
    if type(value["appearance"]) is not str or value["appearance"] not in ("system", "light", "dark"):
        raise ValueError("invalid theme appearance")
    color = value["accent"]
    if type(color) is not str or re.fullmatch(r"#[0-9a-fA-F]{6}", color) is None:
        raise ValueError("theme accent must be #RRGGBB")
    return {"appearance": value["appearance"], "accent": color.upper()}


def validate_preferences(preferences):
    allowed = {"default_presets", "window_geometry", "horizontal_splitter", "vertical_splitter",
               "update_source", "auto_update", "recent_projects", "sidebar_expanded", "page_animations", "theme"}
    if type(preferences) is not dict or set(preferences) - allowed:
        raise ValueError("unknown local preference")
    result = deepcopy(preferences)
    if "theme" in result:
        result["theme"] = validate_theme(result["theme"])
    if "default_presets" in result:
        refs = _mapping(result["default_presets"], "default presets")
        if set(refs) - PRESET_FIELDS.keys():
            raise ValueError("unknown default preset category")
        for value in refs.values():
            _string(value, "default preset path", identity=True)
    if "window_geometry" in result:
        geometry = _string(result["window_geometry"], "window geometry")
        try:
            base64.b64decode(geometry, validate=True)
        except (ValueError, TypeError) as exc:
            raise ValueError("window_geometry must be Base64") from exc
    for name, length in (("horizontal_splitter", 3), ("vertical_splitter", 2)):
        if name in result:
            values = _list(result[name], name)
            if len(values) != length or any(type(n) is not int or n < 0 for n in values):
                raise ValueError(f"{name} requires {length} nonnegative integers")
    if "update_source" in result:
        _string(result["update_source"], "update source")
    if "auto_update" in result and type(result["auto_update"]) is not bool:
        raise ValueError("auto_update must be boolean")
    result.setdefault("auto_update", False)
    for name in ("sidebar_expanded", "page_animations"):
        if name in result and type(result[name]) is not bool:
            raise ValueError(f"{name} must be boolean")
    if "recent_projects" in result:
        paths = _list(result["recent_projects"], "recent projects")
        if len(paths) > 12 or len(set(paths)) != len(paths):
            raise ValueError("recent projects must be unique and limited to 12 paths")
        for path in paths:
            _string(path, "recent project path", identity=True)
            if not Path(path).is_absolute():
                raise ValueError("recent project path must be absolute")
    return result


def _preferences_payload(data):
    _keys(data, {"format", "version", "preferences"})
    if data["format"] != PREFERENCE_FORMAT or type(data["version"]) is not int or data["version"] != PREFERENCE_VERSION:
        raise ValueError("unsupported local preference format/version")
    return validate_preferences(data["preferences"])


def save_preferences(path, preferences):
    values = validate_preferences(preferences)
    _atomic_json(path, {"format": PREFERENCE_FORMAT, "version": PREFERENCE_VERSION,
                        "preferences": values}, _preferences_payload)


def load_preferences(path):
    try:
        data = _read_json(path)
    except FileNotFoundError:
        return {"auto_update": False}
    return _preferences_payload(data)
