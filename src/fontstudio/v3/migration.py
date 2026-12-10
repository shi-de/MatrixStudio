"""Explicit v1/v2 project migration. Legacy aliases never enter v3 business logic."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict, dataclass
import hashlib
import json
from pathlib import Path

from fontstudio.core.engine import build_project
from fontstudio.core.model import is_text_kind
from fontstudio.core.packing import pack
from fontstudio.core.screen_layout import compose_layout, instance_bitmap
from fontstudio.project.storage import load_project as load_legacy
from fontstudio.v3.image import RENDERER_VERSION as IMAGE_RENDERER, generate_image
from fontstudio.v3.model import (Animation, RefreshConfig, Element, FontSource, ImageParameters, ImageSource, Instance,
                                 PixelOverride, Presentation, ProjectDocument, Rect,
                                 TextParameters, check_source, override_signature, validate_document)
from fontstudio.v3.text import RENDERER_VERSION as TEXT_RENDERER, generate_text, layout_text
from fontstudio.v3.storage import _invalid_constant, _unique_pairs
TEXT_FIELDS = tuple(TextParameters.__dataclass_fields__)
IMAGE_FIELDS = ("threshold", "tolerance", "smoothing", "weight", "stroke", "despeckle",
                "dither", "smooth", "background", "invert", "rotation", "mirror_x", "mirror_y")


@dataclass(frozen=True)
class MigrationCandidate:
    document: ProjectDocument
    source_path: Path
    source_sha256: str
    summary: tuple[str, ...]
    warnings: tuple[str, ...]
    verified: tuple[str, ...]

    def verify_source(self):
        if hashlib.sha256(self.source_path.read_bytes()).hexdigest() != self.source_sha256:
            raise ValueError("旧项目在预览后发生变化，请重新预览迁移")


def _raw(path):
    data = json.loads(Path(path).read_text(encoding="utf-8-sig"),
                      object_pairs_hook=_unique_pairs, parse_constant=_invalid_constant)
    if type(data) is not dict or type(data.get("version")) is not int or data["version"] not in (1, 2):
        raise ValueError("不是受支持的 v1/v2 旧项目")
    return data


def _override(old, resource, key, dimensions, element, renderer, warnings):
    if old["signature"].lower() != resource.signature(key).lower():
        warnings.append(f"{resource.id}/{key}: 旧手工覆盖签名冲突，像素保留但禁止作为有效输出")
        valid = False
    else:
        valid = True
    pixels = tuple(tuple(row) for row in old["pixels"])
    size = (len(pixels[0]), len(pixels))
    if dimensions is None:
        warnings.append(f"{resource.id}/{key}: 来源缺失，无法验证手工覆盖目标尺寸")
        valid = False
    elif size != dimensions:
        warnings.append(f"{resource.id}/{key}: 手工覆盖尺寸 {size} 与目标 {dimensions} 冲突，禁止作为有效输出")
        valid = False
    signature = (override_signature(element, renderer, key if element.kind == "text" else None)
                 if valid else hashlib.sha256(old["signature"].encode("utf-8")).hexdigest())
    return PixelOverride(pixels, *size, signature, 1 if valid else 2)


def _bitmap(result, item):
    glyph = instance_bitmap(result, item)
    return tuple(tuple(row) for row in glyph.pixels) if glyph is not None else None

def _text_frame(element, rect, presentation):
    rendered = layout_text(element, rect, presentation)
    frame = [[0] * rect.width for _ in range(rect.height)]
    ox, oy = rendered.raster_origin[0] - rect.x, rendered.raster_origin[1] - rect.y
    for y, row in enumerate(rendered.pixels):
        for x, bit in enumerate(row):
            if bit and 0 <= x + ox < rect.width and 0 <= y + oy < rect.height:
                frame[y + oy][x + ox] = 1
    return tuple(tuple(row) for row in frame)

def preview_migration(path) -> MigrationCandidate:
    """Build and check a detached candidate. No UI session or old file is mutated."""
    path = Path(path).resolve()
    raw_bytes = path.read_bytes()
    raw = _raw(path)
    legacy = load_legacy(path)  # Existing strict parser enforces v2 mirror equality.
    if hashlib.sha256(path.read_bytes()).hexdigest() != hashlib.sha256(raw_bytes).hexdigest():
        raise ValueError("旧项目在候选读取期间变化")
    doc = ProjectDocument(name=legacy.name)
    screen = doc.screens[doc.active_screen_id]
    screen.width, screen.height = legacy.screen_width, legacy.screen_height
    if legacy.oled_refresh:
        refresh = dict(legacy.oled_refresh)
        if refresh.get("tile_area") is not None:
            refresh["tile_area"] = tuple(refresh["tile_area"])
        screen.refresh = RefreshConfig(**refresh)
    doc.export_settings = {"bytes": asdict(legacy.layout), "output": {
        "encoding": legacy.encoding, "template": legacy.template, "symbol": legacy.symbol,
        "custom_template": legacy.custom_template}}
    doc.retained_legacy = {"version": legacy.version, "raw": raw, "source_path": str(path),
                           "availability": {"static": "conditional-source-and-pixel-validation", "animation": "software-preview; bundle-callback-only",
                                            "refresh": "software-steps-only; no-device-driver"}}
    warnings, verified = [], []
    summary = [f"v{legacy.version} -> v3；对象 {len(legacy.resources)}；放置 {len(legacy.screen_items)}",
               "v1 resources/screen_items 或 v2 objects/layout_instances -> 元素/实例；v2 镜像由旧解析器校验",
               "preview_text 仅供旧预览；extra_text/sort 仅供额外逐字取模，不自动变为作品或画布实例",
               "screen_profile 尺寸 -> 活动屏幕；layout/encoding/template/symbol -> 输出参数",
               "动画映射为软件预览配置；刷新映射为软件步骤配置；旧原始 JSON 保留；均不代表硬件驱动"]
    if legacy.preview_text:
        warnings.append("旧 preview_text 仅保留在原始迁移数据，未成为新元素")
    if legacy.oled_refresh:
        warnings.append("旧 oled_refresh 映射到 v3 软件刷新配置；不表示驱动/实屏可用")
    if not legacy.screen_layout_enabled and legacy.screen_items:
        warnings.append("旧屏幕布局未启用；位置保留，v3 静态页面会显示这些实例，输出语义不同")
    old_by_id = {resource.id: resource for resource in legacy.resources}
    for item in legacy.screen_items:
        if item.object_id not in old_by_id:
            raise ValueError(f"旧布局缺少对象引用: {item.id} -> {item.object_id}")
        animation = Animation(**item.display.get("animation", {})) if item.display else Animation()
        if animation.type != "static":
            warnings.append(f"{item.id}: 动画映射到 v3 软件预览；回调仅支持兼容资源包")
            verified.append(f"{item.id}: 动画字段已类型化映射，原 JSON 保留")
    for resource in legacy.resources:
        if not is_text_kind(resource.kind) and resource.kind != "image":
            raise ValueError(f"不支持的旧对象类型: {resource.kind}")
        if is_text_kind(resource.kind):
            element = Element.text_element(resource.text, resource.name,
                FontSource(resource.font_path, resource.font_hash, resource.font_index))
            element.id = resource.id
            element.text_parameters = TextParameters(**{field: getattr(resource, field) for field in TEXT_FIELDS})
            element.glyph_settings = deepcopy(resource.glyph_settings)
            if resource.extra_text or resource.sort:
                warnings.append(f"{resource.id}: extra_text/sort 原样保留，不参与 v3 独立取模；可能改变数组集合或顺序")
        else:
            source = ImageSource(b"", resource.image_hash, resource.image_path)
            if resource.image_path and resource.image_hash:
                try:
                    content = Path(resource.image_path).read_bytes()
                except OSError:
                    content = b""
                if content and hashlib.sha256(content).hexdigest() == resource.image_hash.lower():
                    source = ImageSource.from_bytes(content, resource.image_path)
                else:
                    warnings.append(f"{resource.id}: 旧外链图片缺失或哈希变化；保留路径/摘要，不伪造原图副本，无法验证像素")
            else:
                raise ValueError(f"{resource.id}: 旧图片没有完整路径和哈希，不能安全保留来源身份")
            element = Element.image_element(resource.name, source, ImageParameters(
                base_width=resource.width, base_height=resource.height, crop=tuple(resource.crop) if resource.crop else None,
                **{field: getattr(resource, field) for field in IMAGE_FIELDS}))
            element.id = resource.id
            if resource.fit != "stretch":
                warnings.append(f"{resource.id}: 旧图片 fit={resource.fit} 属于基础处理；v3 基础缩放语义不同，须逐点验证")
        doc.elements[element.id] = element
    legacy_result = build_project(legacy)
    old_built = {entry.resource.id: entry for entry in legacy_result.resources}
    conflicted = set()
    for resource in legacy.resources:
        element = doc.elements[resource.id]
        built = old_built.get(resource.id)
        glyphs = {g.key: g for g in built.glyphs} if built else {}
        for key, old in resource.overrides.items():
            if element.kind == "text":
                if key not in element.text:
                    dims = (glyphs[key].width, glyphs[key].height) if key in glyphs else None
                    _override(old, resource, key, dims, element, TEXT_RENDERER, warnings)
                    if key not in {i.glyph_key for i in legacy.screen_items if i.object_id == resource.id}:
                        doc.retained_legacy.setdefault("unplaced_overrides", {}).setdefault(resource.id, {})[key] = deepcopy(old)
                        warnings.append(f"{resource.id}/{key}: 未放置覆盖仅原样保留，不自动创建普通元素")
                    continue
                dims = (glyphs[key].width, glyphs[key].height) if key in glyphs else None
                element.glyph_overrides[key] = _override(old, resource, key, dims, element, TEXT_RENDERER, warnings)
                if element.glyph_overrides[key].signature_version != 1:
                    conflicted.add(resource.id)
            else:
                if key != resource.id:
                    raise ValueError(f"{resource.id}: 图片覆盖键不属于图片对象: {key}")
                dims = (glyphs[key].width, glyphs[key].height) if key in glyphs else None
                element.image_override = _override(old, resource, key, dims, element, IMAGE_RENDERER, warnings)
                if element.image_override.signature_version != 1:
                    conflicted.add(resource.id)
        if (resource.id not in conflicted and check_source(element.source).state == "valid"
                and not any(issue.severity == "error" and issue.resource_id == resource.id for issue in legacy_result.issues)):
            try:
                if element.kind == "text":
                    new = generate_text(element).glyphs
                    for key, old in glyphs.items():
                        if key in new and (tuple(tuple(row) for row in old.pixels) != new[key].pixels
                                           or old.advance != new[key].advance):
                            raise ValueError(f"{resource.id}/{key}: 逐字像素或 advance 不一致")
                    verified.append(f"{resource.id}: 已对照 {len(set(glyphs) & set(new))} 个字形像素/advance")
                else:
                    new = generate_image(element)
                    if tuple(tuple(row) for row in glyphs[resource.id].pixels) != new.pixels:
                        raise ValueError(f"{resource.id}: 旧图片处理像素与 v3 不一致；当前不支持等价迁移")
                    verified.append(f"{resource.id}: 基础图片逐像素一致")
            except (ValueError, KeyError) as exc:
                raise ValueError(f"无法保真迁移: {exc}") from exc
        else:
            warnings.append(f"{resource.id}: 来源不可用、覆盖冲突或旧生成失败；原参数和覆盖保留，无法验证像素/字节")
    for item in legacy.screen_items:
        resource = old_by_id[item.object_id]
        element = doc.elements[resource.id]
        if item.glyph_key and (is_text_kind(resource.kind) or item.glyph_key != resource.id):
            if not is_text_kind(resource.kind) or item.glyph_key not in resource.text + resource.extra_text or len(item.glyph_key) != 1:
                raise ValueError(f"{item.id}: 单字实例引用不存在或类型不符: {item.glyph_key}")
            key = f"{resource.id}:glyph:{ord(item.glyph_key):X}"
            if key not in doc.elements:
                clone = deepcopy(element)
                clone.id, clone.name, clone.text = key, f"{resource.name} · {item.glyph_key}", item.glyph_key
                clone.glyph_settings = {item.glyph_key: deepcopy(resource.glyph_settings.get(item.glyph_key, {}))}
                clone.glyph_overrides = {}
                if item.glyph_key in resource.overrides:
                    old = resource.overrides[item.glyph_key]
                    built = old_built.get(resource.id)
                    glyphs = {g.key: g for g in built.glyphs} if built else {}
                    dims = (glyphs[item.glyph_key].width, glyphs[item.glyph_key].height) if item.glyph_key in glyphs else None
                    clone.glyph_overrides[item.glyph_key] = _override(old, resource, item.glyph_key, dims, clone, TEXT_RENDERER, warnings)
                    if clone.glyph_overrides[item.glyph_key].signature_version != 1:
                        conflicted.add(resource.id)
                doc.elements[key] = clone
            element = doc.elements[key]
        bitmap = _bitmap(legacy_result, item)
        if bitmap is None:
            width = resource.width
            height = resource.height
            if element.kind == "text" and not item.glyph_key:
                width = max(1, len(resource.text) * resource.width)
                height = max(1, (resource.text.count("\n") + 1) * resource.height)
            warnings.append(f"{item.id}: 来源/字形不可用，实例尺寸仅为暂存估计，无法验证布局像素")
        else:
            width, height = len(bitmap[0]), len(bitmap)
        if width > 4096 or height > 4096:
            raise ValueError(f"{item.id}: 旧实例位图尺寸超过 v3 框范围")
        presentation = Presentation(wrap="none", fit="stretch")
        animation = Animation(**item.display.get("animation", {})) if item.display else Animation()
        instance = Instance(item.id, element.id, Rect(item.x, item.y, width, height), presentation,
                             item.z_order, item.visible, animation=animation)
        screen.instances[instance.id] = instance
        if bitmap is not None and resource.id not in conflicted:
            try:
                if element.kind == "text":
                    rendered = _text_frame(element, instance.rect, presentation)
                else:
                    rendered = generate_image(element).pixels
                if tuple(tuple(row) for row in rendered) != bitmap:
                    raise ValueError(f"{item.id}: 旧实例像素与 v3 无自动换行布局不一致")
                verified.append(f"{item.id}: 实例逐像素一致")
            except ValueError as exc:
                raise ValueError(f"无法保真迁移: {exc}") from exc
    validate_document(doc)
    if (legacy.screen_layout_enabled and legacy.screen_items and not conflicted
            and any(i.visible for i in legacy.screen_items)
            and all(_bitmap(legacy_result, item) is not None for item in legacy.screen_items)):
        from fontstudio.v3.output import render_snapshot
        old_screen = compose_layout(legacy, legacy_result).pixels
        new_screen = render_snapshot(doc, "page").screen_pixels
        if tuple(map(tuple, old_screen)) != new_screen:
            raise ValueError("无法保真迁移: 整屏像素不一致")
        verified.append("整屏逐像素一致")
        # Different output formats are not claimed byte-identical. Compare identical
        # raster/packing input only; v3 headers and bundle format have new contracts.
        old_bytes = pack(old_screen, legacy.layout)
        if pack([list(row) for row in new_screen], legacy.layout) != old_bytes:
            raise ValueError("无法保真迁移: 同排列整屏导出字节不一致")
        verified.append(f"同排列整屏点阵字节一致 ({len(old_bytes)} bytes)；文件格式不同")
    else:
        warnings.append("整屏/导出字节缺少可验证来源或放置，未宣称无损")
    summary.append(f"完整文本 {sum(is_text_kind(r.kind) for r in legacy.resources)}；图片 {sum(r.kind == 'image' for r in legacy.resources)}；旧单字放置 {sum(bool(i.glyph_key) and is_text_kind(old_by_id[i.object_id].kind) for i in legacy.screen_items)}")
    return MigrationCandidate(doc, path, hashlib.sha256(raw_bytes).hexdigest(), tuple(summary),
                              tuple(dict.fromkeys(warnings)), tuple(verified))
