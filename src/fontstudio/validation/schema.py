"""Strict project schema for v1 compatibility and the v2 object model."""
from __future__ import annotations

from dataclasses import fields, asdict
import math
import re
import string

from fontstudio.core.model import (Animation, GLYPH_SETTING_FIELDS, Layout, LayoutInstance,
                                    ObjectDefinition, Project, Resource, ScreenProfile,
                                    is_text_kind, screen_profile_for)
from fontstudio.core.packing import validate_layout, validate_pixels


_C_KEYWORDS = set(("auto break case char const continue default do double else enum extern float for "
                   "goto if inline int long register restrict return short signed sizeof static struct "
                   "switch typedef union unsigned void volatile while _Alignas _Alignof _Atomic _Bool "
                   "_Complex _Generic _Imaginary _Noreturn _Static_assert _Thread_local").split())


def integer(value, name: str, low: int, high: int) -> None:
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"{name} must be an integer in [{low}, {high}]")


def validate_glyph_setting(name: str, value) -> None:
    if name not in GLYPH_SETTING_FIELDS:
        raise ValueError(f"unknown glyph setting: {name}")
    if name == "smoothing":
        if type(value) not in (int, float) or not 0 <= value <= 3 or not math.isfinite(value):
            raise ValueError("smoothing must be a finite number in [0, 3]")
        return
    bounds = {
        "threshold": (0, 255), "tolerance": (0, 255), "weight": (-100, 100),
        "stroke": (-2, 2), "despeckle": (0, 16), "pixel_size": (1, 4096),
        "baseline": (-32768, 32767), "offset_x": (-32768, 32767),
        "offset_y": (-32768, 32767), "spacing": (-32768, 32767),
    }
    integer(value, name, *bounds[name])


def _strings(obj, names) -> None:
    for name in names:
        if not isinstance(getattr(obj, name), str):
            raise ValueError(f"{name} must be a string")


def _booleans(obj, names) -> None:
    for name in names:
        if type(getattr(obj, name)) is not bool:
            raise ValueError(f"{name} must be boolean")


def validate_template(template: str) -> None:
    if not isinstance(template, str):
        raise ValueError("custom_template must be a string")
    try:
        for _, name, spec, conversion in string.Formatter().parse(template):
            if name is not None and (name not in ("name", "data") or spec or conversion):
                raise ValueError("custom_template supports only {name} and {data}")
        template.format(name="asset", data="0x00")
    except (ValueError, KeyError, IndexError) as exc:
        raise ValueError(f"invalid custom_template: {exc}") from exc


def validate_resource(resource: Resource) -> None:
    if not isinstance(resource, Resource):
        raise ValueError("each object must be a Resource/ObjectDefinition")
    _strings(resource, ("id", "name", "kind", "text", "extra_text", "font_path", "font_hash", "image_path", "image_hash", "fit"))
    if not resource.id or "\x00" in resource.id:
        raise ValueError("resource id must be nonempty without NUL")
    if resource.kind not in ("font", "text", "image"):
        raise ValueError("object kind must be text or image")
    if resource.fit not in ("contain", "cover", "stretch"):
        raise ValueError("fit must be contain, cover or stretch")
    _booleans(resource, ("sort", "proportional", "dither", "smooth", "invert", "mirror_x", "mirror_y"))
    for name in ("width", "height"):
        integer(getattr(resource, name), name, 1, 4096)
    if resource.width * resource.height > 4_194_304:
        raise ValueError("resource matrix exceeds supported area")
    for name in GLYPH_SETTING_FIELDS:
        validate_glyph_setting(name, getattr(resource, name))
    integer(resource.font_index, "font_index", 0, 65535)
    if not isinstance(resource.glyph_settings, dict):
        raise ValueError("glyph_settings must be an object")
    if not is_text_kind(resource.kind) and resource.glyph_settings:
        raise ValueError("glyph_settings is supported only for text objects")
    for key, settings in resource.glyph_settings.items():
        if not isinstance(key, str) or len(key) != 1:
            raise ValueError("glyph_settings keys must be single characters")
        if not isinstance(settings, dict):
            raise ValueError("each glyph setting must be an object")
        for name, value in settings.items():
            validate_glyph_setting(name, value)
    integer(resource.background, "background", 0, 255)
    integer(resource.rotation, "rotation", -360, 360)
    for name in ("font_hash", "image_hash"):
        value = getattr(resource, name)
        if value and not re.fullmatch(r"[0-9a-fA-F]{64}", value):
            raise ValueError(f"{name} must be an SHA-256 hex digest")
    for name in ("font_path", "image_path"):
        if "\x00" in getattr(resource, name):
            raise ValueError(f"{name} contains NUL")
    if resource.crop is not None:
        if not isinstance(resource.crop, list) or len(resource.crop) != 4:
            raise ValueError("crop must be [left, top, right, bottom]")
        for value in resource.crop:
            integer(value, "crop coordinate", 0, 1_000_000)
        left, top, right, bottom = resource.crop
        if right <= left or bottom <= top:
            raise ValueError("crop must have positive area")
    if not isinstance(resource.overrides, dict):
        raise ValueError("overrides must be an object")
    for key, override in resource.overrides.items():
        if not isinstance(key, str) or not key:
            raise ValueError("override keys must be nonempty strings")
        if not isinstance(override, dict) or set(override) != {"signature", "pixels"}:
            raise ValueError("override must have exactly signature and pixels")
        if not isinstance(override["signature"], str):
            raise ValueError("override signature must be a string")
        validate_pixels(override["pixels"])
    if isinstance(resource, ObjectDefinition):
        if not isinstance(resource.generated_pixels, dict) or not isinstance(resource.source_status, str):
            raise ValueError("object generated_pixels/source_status are invalid")


def validate_animation(value) -> None:
    if not isinstance(value, dict):
        raise ValueError("layout animation must be an object")
    names = {field.name for field in fields(Animation)}
    unknown = set(value) - names
    if unknown:
        raise ValueError(f"unknown animation fields: {sorted(unknown)}")
    animation = Animation(**value)
    if animation.type not in ("static", "reveal", "blink", "slide"):
        raise ValueError("animation type must be static, reveal, blink or slide")
    integer(animation.delay_ms, "animation delay_ms", 0, 0xFFFFFFFF)
    integer(animation.duration_ms, "animation duration_ms", 1, 65535)
    integer(animation.repeat, "animation repeat", 1, 65535)
    integer(animation.dx, "animation dx", -32768, 32767)
    integer(animation.dy, "animation dy", -32768, 32767)


def _validate_instances(project: Project) -> None:
    if not isinstance(project.screen_items, list) or len(project.screen_items) > 4096:
        raise ValueError("layout_instances must be a list with at most 4096 items")
    seen = set()
    for raw_item in project.screen_items:
        try:
            item = LayoutInstance.from_mapping(raw_item)
        except (AttributeError, KeyError, TypeError, ValueError) as exc:
            raise ValueError("invalid layout instance") from exc
        if not item.id or not item.object_id:
            raise ValueError("layout instance id and object_id must be nonempty")
        if item.id in seen:
            raise ValueError("layout instance ids must be unique")
        seen.add(item.id)
        for name in ("x", "y", "z_order"):
            integer(getattr(item, name), f"layout instance {name}", -32768, 32767)
        if type(item.visible) is not bool or not isinstance(item.display, dict):
            raise ValueError("layout instance visibility/display is invalid")
        if "animation" in item.display:
            validate_animation(item.display["animation"])


def validate_project(project: Project) -> None:
    if not isinstance(project, Project):
        raise ValueError("project must be a Project")
    integer(project.version, "version", 1, 2)
    _strings(project, ("name", "encoding", "template", "symbol", "custom_template", "preview_text"))
    if project.encoding not in ("unicode", "gb2312", "gbk"):
        raise ValueError("encoding must be unicode, gb2312 or gbk")
    if project.template not in ("standard", "c51", "asm", "custom"):
        raise ValueError("unknown export template")
    if (not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", project.symbol)
            or project.symbol in _C_KEYWORDS or len(project.symbol) > 96):
        raise ValueError("symbol must be a non-reserved C identifier (1..96 characters)")
    if project.template == "custom":
        validate_template(project.custom_template)
    for name in ("screen_width", "screen_height"):
        integer(getattr(project, name), name, 1, 16384)
    _booleans(project, ("screen_layout_enabled",))
    if project.screen_profile.width != project.screen_width or project.screen_profile.height != project.screen_height:
        raise ValueError("screen_profile dimensions must match screen dimensions")
    if project.screen_profile.display_class != "monochrome_oled" or project.screen_profile.color_mode != "mono":
        raise ValueError("only verified monochrome OLED profiles are supported")
    _validate_instances(project)
    validate_layout(project.layout)
    if not isinstance(project.oled_refresh, dict):
        raise ValueError("oled_refresh must be an object")
    if project.oled_refresh:
        from fontstudio.core.display_preview import normalize_oled_config, oled_refresh_steps
        known = {"buffer_mode", "api", "controller", "tile_area"}
        if set(project.oled_refresh) - known:
            raise ValueError("unknown oled_refresh fields")
        config = normalize_oled_config(project.oled_refresh)
        if config.controller and config.controller.lower() != "ssd1306":
            raise ValueError("unsupported OLED refresh controller")
        if config.tile_area is not None and not config.tile_area_allowed:
            raise ValueError("tile_area requires full/u8x8/ssd1306")
        oled_refresh_steps([[0] * project.screen_width for _ in range(project.screen_height)], config)
    if not isinstance(project.resources, list):
        raise ValueError("objects must be a list")
    seen = set()
    for resource in project.resources:
        validate_resource(resource)
        if resource.id in seen:
            raise ValueError(f"duplicate resource id: {resource.id}")
        seen.add(resource.id)
    object_ids = seen
    missing = [LayoutInstance.from_mapping(item).object_id for item in project.screen_items
               if LayoutInstance.from_mapping(item).object_id not in object_ids]
    if missing and project.version >= 2:
        raise ValueError("OLED 布局实例引用缺失对象: " + missing[0])


def _object(data, cls):
    if not isinstance(data, dict):
        raise ValueError(f"{cls.__name__} must be a JSON object")
    unknown = set(data) - {field.name for field in fields(cls)}
    if unknown:
        raise ValueError(f"unknown {cls.__name__} fields: {sorted(unknown)}")
    return cls(**data)


def _migrate_v1(data: dict) -> dict:
    resources = data.get("resources", [])
    items = data.get("screen_items", [])
    if not isinstance(resources, list) or not isinstance(items, list):
        raise ValueError("legacy resources and screen_items must be lists")
    objects = []
    for value in resources:
        if not isinstance(value, dict):
            raise ValueError("legacy resource must be an object")
        value = dict(value)
        value["kind"] = "text" if value.get("kind", "font") == "font" else value.get("kind", "image")
        value.setdefault("generated_pixels", {})
        value.setdefault("source_status", "unknown")
        objects.append(value)
    instances = []
    for index, raw_value in enumerate(items):
        if isinstance(raw_value, LayoutInstance):
            value = raw_value.as_mapping()
        elif isinstance(raw_value, dict):
            value = raw_value
        else:
            raise ValueError("legacy screen item must be an object")
        display = dict(value.get("display", {}))
        if "animation" in value and "animation" not in display:
            display["animation"] = dict(value["animation"])
        instances.append({"id": value["id"], "object_id": value.get("resource_id", value.get("object_id", "")),
                          "glyph_key": value.get("key", value.get("glyph_key", "")), "x": value["x"], "y": value["y"],
                          "z_order": value.get("z_order", index), "visible": value.get("visible", True),
                          "display": display})
    result = {key: value for key, value in data.items() if key not in ("version", "resources", "screen_items")}
    result.update({"version": 1, "objects": objects, "layout_instances": instances,
                   "screen_profile": asdict(screen_profile_for(data.get("screen_width", 128), data.get("screen_height", 64)))})
    return result


def project_from_dict(data: dict) -> Project:
    if not isinstance(data, dict) or type(data.get("version")) is not int or data["version"] not in (1, 2):
        raise ValueError("unsupported or missing project version (only version 1 or 2 is supported)")
    legacy = data["version"] == 1
    values = _migrate_v1(data) if legacy else dict(data)
    if not legacy and "objects" not in values and "resources" not in values:
        raise ValueError("version 2 project requires objects")

    objects = values.pop("objects", values.get("resources", []))
    legacy_objects = values.pop("resources", objects)
    if not isinstance(objects, list):
        raise ValueError("objects must be a list")
    if legacy_objects != objects:
        raise ValueError("objects/resources compatibility mirror mismatch")

    instances = values.pop("layout_instances", values.get("screen_items", []))
    legacy_instances = values.pop("screen_items", instances)
    if not isinstance(instances, list):
        raise ValueError("layout_instances must be a list")
    if not legacy and legacy_instances != instances:
        normalized = [LayoutInstance.from_mapping(item).as_mapping() for item in instances]
        compatible = [LayoutInstance.from_mapping(item).as_mapping() for item in legacy_instances]
        if compatible != normalized:
            raise ValueError("layout_instances/screen_items compatibility mirror mismatch")

    profile = values.pop("screen_profile", {})
    if isinstance(profile, dict) and "packing_rules" in profile:
        profile = dict(profile)
        profile["packing_rules"] = tuple(profile["packing_rules"])
    values["layout"] = _object(values.pop("layout", {}), Layout)
    values["resources"] = [
        _object(item, ObjectDefinition if "generated_pixels" in item or "source_status" in item else Resource)
        for item in objects
    ]
    values["screen_items"] = [LayoutInstance.from_mapping(item) for item in instances]
    values["screen_profile"] = _object(profile, ScreenProfile)
    try:
        project = Project(**values)
    except TypeError as exc:
        raise ValueError(f"invalid project fields: {exc}") from exc
    validate_project(project)
    return project
