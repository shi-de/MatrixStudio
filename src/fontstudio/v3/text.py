"""Real FreeType text generation and deterministic v3 frame layout (no Qt/v2 model)."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, replace
import io
from pathlib import Path
import unicodedata

import freetype
from PIL import Image
import regex

from fontstudio.core.effects import prepare_gray, finish_pixels
from .model import (Element, FontSource, Presentation, Rect, check_source, digest, effective_parameters,
                    override_signature, validate_override, validate_presentation,
                    validate_text_parameters)

RENDERER_VERSION = "freetype-v3-1"
MAX_PIXELS = 4_194_304
NO_START = "，。！？；：、）》」』】"
NO_END = "（《「『【"
# Scripts with independent scalar glyphs only; shaping-dependent scripts fail explicitly.
SIMPLE = regex.compile(r"\A[\p{Latin}\p{Han}\p{Hiragana}\p{Katakana}\p{Hangul}\p{Greek}\p{Cyrillic}\p{Bopomofo}\p{Deseret}\p{Gothic}\p{Common}]\Z")
WORD = regex.compile(r"\A[A-Za-z0-9_]\Z")


@dataclass(frozen=True)
class Diagnostic:
    code: str
    message: str
    severity: str = "warning"


@dataclass(frozen=True)
class GlyphRaster:
    character: str
    pixels: tuple[tuple[int, ...], ...]
    width: int
    height: int
    advance: int
    natural_advance: int
    bitmap_left: int
    bitmap_top: int
    bitmap_origin: tuple[int, int]
    baseline: int
    clipped: bool
    # Thresholded FreeType coverage before smoothing/weight/tolerance/morphology.
    raw_pixels: tuple[tuple[int, ...], ...] | None = None


@dataclass(frozen=True)
class GeneratedText:
    glyphs: dict[str, GlyphRaster]
    diagnostics: tuple[Diagnostic, ...]
    # Includes empty paragraphs, so trailing/consecutive hard breaks survive.
    paragraphs: tuple[tuple[str, ...], ...]


@dataclass(frozen=True)
class GlyphPlacement:
    character: str
    line: int
    pen_x: int
    x: int
    y: int
    advance: int
    cell_rect: Rect


@dataclass(frozen=True)
class LayoutLine:
    characters: tuple[str, ...]
    pen_positions: tuple[int, ...]
    min_x: int
    max_x: int
    y: int
    height: int
    width: int


@dataclass(frozen=True)
class TextLayoutResult:
    frame_rect: Rect
    pixels: tuple[tuple[int, ...], ...]
    raster_origin: tuple[int, int]
    glyph_placements: tuple[GlyphPlacement, ...]
    lines: tuple[LayoutLine, ...]
    line_count: int
    fitting_lines: int
    required_width: int
    required_height: int
    content_origin: tuple[int, int]
    content_bounds: Rect
    ink_bounds: Rect | None
    diagnostics: tuple[Diagnostic, ...]


@dataclass(frozen=True)
class PlacementPlan:
    rect: Rect
    needs_decision: bool
    diagnostics: tuple[Diagnostic, ...] = ()


def _paragraphs(text):
    result = []
    for paragraph in text.replace("\r\n", "\n").split("\n"):
        clusters = tuple(regex.findall(r"\X", paragraph))
        for cluster in clusters:
            if (len(cluster) != 1 or unicodedata.category(cluster) in ("Mn", "Mc", "Me", "Cf", "Cc", "Cs")
                    or not SIMPLE.fullmatch(cluster) or regex.search(r"\p{Extended_Pictographic}", cluster)):
                raise ValueError(f"unsupported_text: 不支持当前字体排版 U+{ord(cluster[0]):04X}（需塑形或不支持的控制字符/字素簇）")
        result.append(clusters)
    return tuple(result)


def _raster(face, char, params):
    face.set_pixel_sizes(0, params.pixel_size)
    face.load_char(char, freetype.FT_LOAD_RENDER | freetype.FT_LOAD_TARGET_NORMAL)
    slot = face.glyph
    natural = (slot.advance.x + 32) // 64
    width = min(params.width, max(1, natural)) if params.proportional else params.width
    advance = (natural if params.proportional else params.width) + params.spacing
    bitmap = slot.bitmap
    gray = Image.new("L", (width, params.height))
    values = [0] * (width * params.height)
    data, pitch = bitmap.buffer, abs(bitmap.pitch)
    ox, oy = slot.bitmap_left + params.offset_x, params.baseline - slot.bitmap_top + params.offset_y
    clipped = False
    for y in range(bitmap.rows):
        start = (y if bitmap.pitch >= 0 else bitmap.rows - 1 - y) * pitch
        for x in range(bitmap.width):
            if bitmap.pixel_mode == freetype.FT_PIXEL_MODE_MONO:
                coverage = 255 if data[start + x // 8] & (128 >> (x % 8)) else 0
            elif bitmap.pixel_mode == freetype.FT_PIXEL_MODE_GRAY:
                coverage = data[start + x]
            else:
                raise ValueError("unsupported_bitmap: 不支持的 FreeType 位图模式")
            dx, dy = ox + x, oy + y
            if 0 <= dx < width and 0 <= dy < params.height:
                values[dy * width + dx] = coverage
            elif coverage > params.tolerance and coverage >= params.threshold:
                clipped = True
    gray.putdata(values)
    raw_pixels = tuple(tuple(int(values[y * width + x] > 0 and values[y * width + x] >= params.threshold)
                             for x in range(width)) for y in range(params.height))
    values = list(prepare_gray(gray, params, font=True).getdata())
    pixels = [[int(values[y * width + x] > 0 and values[y * width + x] >= params.threshold)
               for x in range(width)] for y in range(params.height)]
    pixels = tuple(tuple(row) for row in finish_pixels(pixels, params))
    return GlyphRaster(char, pixels, width, params.height, advance, natural,
                       slot.bitmap_left, slot.bitmap_top, (ox, oy), params.baseline, clipped, raw_pixels)


class TextRenderBatch:
    """Font snapshots shared only by one synchronous rendering operation.

    A fresh batch rereads and hashes every distinct source. No font/face cache
    survives between UI refreshes, so missing or changed files remain blocking.
    """
    def __init__(self):
        self._faces = {}

    def face(self, source):
        if not source.path or not source.accepted_sha256:
            raise ValueError("missing: 先选择字体文件")
        if source not in self._faces:
            try:
                data = Path(source.path).read_bytes()
            except FileNotFoundError as exc:
                raise ValueError("missing: 字体文件不存在") from exc
            if digest(data) != source.accepted_sha256.lower():
                raise ValueError("changed: 字体身份已变化，请明确重新选择")
            try:
                self._faces[source] = freetype.Face(io.BytesIO(data), index=source.font_index)
            except freetype.FT_Exception as exc:
                raise ValueError(f"invalid_font: 无法读取字体：{exc}") from exc
        return self._faces[source]

    def generate(self, element, *, apply_overrides=True):
        return _generate_text(element, apply_overrides=apply_overrides, batch=self)


def generate_text(element: Element, *, apply_overrides: bool = True) -> GeneratedText:
    return TextRenderBatch().generate(element, apply_overrides=apply_overrides)


def _generate_text(element, *, apply_overrides, batch):
    element = deepcopy(element)
    if element.kind != "text" or not isinstance(element.source, FontSource):
        raise ValueError("text element and external font required")
    validate_text_parameters(element.text_parameters)
    paragraphs = _paragraphs(element.text)
    face = batch.face(element.source)
    glyphs, diagnostics = {}, []
    for char in dict.fromkeys(c for paragraph in paragraphs for c in paragraph):
        if face.get_char_index(ord(char)) == 0:
            raise ValueError(f"missing_glyph: 字体缺少 U+{ord(char):04X}")
        params = effective_parameters(element, char)
        if sum(g.width * g.height for g in glyphs.values()) + params.width * params.height > MAX_PIXELS:
            raise ValueError("render_budget: 字形总面积超出本阶段处理预算")
        try:
            glyph = _raster(face, char, params)
        except freetype.FT_Exception as exc:
            raise ValueError(f"glyph_error: U+{ord(char):04X}：{exc}") from exc
        if glyph.clipped:
            diagnostics.append(Diagnostic("clipped_glyph", f"U+{ord(char):04X} 的非空笔画在字形单元外被裁切"))
        override = element.glyph_overrides.get(char) if apply_overrides else None
        if override is not None:
            validate_override(override)
            if (override.signature_version != 1 or override.signature.lower() != override_signature(element, RENDERER_VERSION, char)
                    or (override.width, override.height) != (glyph.width, glyph.height)):
                raise ValueError("stale_override: 手工覆盖与当前生成参数或实际尺寸不兼容；请明确保留同尺寸像素或重新生成")
            glyph = replace(glyph, pixels=override.pixels)
        glyphs[char] = glyph
    return GeneratedText(glyphs, tuple(diagnostics), paragraphs)


def _metrics(chars, glyphs):
    pen, lo, hi, height, positions = 0, 0, 0, 0, []
    for char in chars:
        glyph = glyphs[char]
        positions.append(pen)
        lo = min(lo, pen, pen + glyph.advance)
        hi = max(hi, pen + glyph.width, pen + glyph.advance)
        pen += glyph.advance
        height = max(height, glyph.height)
    return tuple(positions), lo, hi, height


def _legal(chars, boundary, smart):
    if not smart or boundary == len(chars):
        return True
    return chars[boundary] not in NO_START and chars[boundary - 1] not in NO_END


def _break_lines(chars, glyphs, width, wrap):
    if not chars or wrap == "none":
        return [chars]
    lines, start = [], 0
    while start < len(chars):
        # The span union is monotonic even when advance is negative.
        end = start
        pen = lo = hi = 0
        while end < len(chars):
            g = glyphs[chars[end]]
            next_lo = min(lo, pen, pen + g.advance)
            next_hi = max(hi, pen + g.width, pen + g.advance)
            if end > start and next_hi - next_lo > width:
                break
            lo, hi, pen = next_lo, next_hi, pen + g.advance
            end += 1
            if hi - lo > width:
                break
        if wrap == "smart" and end < len(chars):
            legal = [i for i in range(start + 1, end + 1) if _legal(chars, i, True)]
            if legal:
                end = legal[-1]
                # Prefer a word boundary when a word would be split; long words fall back to clusters.
                if WORD.fullmatch(chars[end - 1]) and WORD.fullmatch(chars[end]):
                    words = [i for i in legal if not (WORD.fullmatch(chars[i - 1]) and WORD.fullmatch(chars[i]))]
                    if words:
                        end = words[-1]
            else:
                # Keep a forbidden punctuation unit together, even in a 1px frame.
                while end < len(chars) and not _legal(chars, end, True):
                    end += 1
        lines.append(chars[start:end])
        start = end
    return lines


def _outside(rect, size):
    return rect.x < 0 or rect.y < 0 or rect.x + rect.width > size[0] or rect.y + rect.height > size[1]


def layout_text(element, rect, presentation=None, screen_size=None, *, generated=None):
    if not isinstance(rect, Rect) or type(rect.width) is not int or type(rect.height) is not int or min(rect.width, rect.height) < 1:
        raise ValueError("frame dimensions must be positive integers")
    presentation = presentation or element.default_presentation
    validate_presentation(presentation)
    generated = generated or generate_text(element)
    diagnostics = list(generated.diagnostics)
    chars_lines = [line for paragraph in generated.paragraphs
                   for line in _break_lines(paragraph, generated.glyphs, rect.width, presentation.wrap)]
    lines, placements, y = [], [], 0
    for index, chars in enumerate(chars_lines):
        positions, lo, hi, height = _metrics(chars, generated.glyphs)
        height = height or element.text_parameters.height
        lines.append(LayoutLine(chars, positions, lo, hi, y, height, max(1, hi - lo)))
        y += height + presentation.line_spacing
    min_y = min(0, *(line.y for line in lines))
    max_y = max(line.y + line.height for line in lines)
    required_height = max_y - min_y
    required_width = max(line.width for line in lines)
    points = set()
    total_area = sum(generated.glyphs[c].width * generated.glyphs[c].height for line in chars_lines for c in line)
    if total_area > MAX_PIXELS:
        raise ValueError("layout_budget: 排版字形总面积超出本阶段处理预算")
    fitting = 0
    content_rects = []
    for index, line in enumerate(lines):
        shift = 0 if presentation.align == "left" else (rect.width - line.width) // (2 if presentation.align == "center" else 1)
        origin = -line.min_x + shift
        content_rects.append(Rect(rect.x + shift, rect.y + line.y - min_y, line.width, line.height))
        if line.y - min_y + line.height <= rect.height:
            fitting += 1
        for char, pen in zip(line.characters, line.pen_positions):
            g = generated.glyphs[char]
            x, cy = rect.x + origin + pen, rect.y + line.y - min_y
            placements.append(GlyphPlacement(char, index, pen, x, cy, g.advance, Rect(x, cy, g.width, g.height)))
            for gy, row in enumerate(g.pixels):
                for gx, on in enumerate(row):
                    if on:
                        points.add((x + gx, cy + gy))
    ink = _point_bounds(points)
    if required_width > rect.width or required_height > rect.height:
        diagnostics.append(Diagnostic("content_overflow", f"内容超框：需要 {len(lines)} 行，可容纳 {fitting} 行；需要 {required_width}×{required_height} px"))
    if presentation.wrap == "smart" and any(line.width > rect.width and any(c in NO_START + NO_END for c in line.characters) for line in lines):
        diagnostics.append(Diagnostic("punctuation_overflow", "极窄框无合法标点断点；保留不可拆单元并标记溢出"))
    if screen_size:
        if _outside(rect, screen_size):
            diagnostics.append(Diagnostic("frame_outside_screen", "文字框超屏"))
        if ink is not None and _outside(ink, screen_size):
            diagnostics.append(Diagnostic("ink_outside_screen", "实际亮点超屏"))
    if presentation.overflow == "clip":
        points = {(x, cy) for x, cy in points if rect.x <= x < rect.x + rect.width and rect.y <= cy < rect.y + rect.height}
        if ink is not None and _outside(Rect(ink.x - rect.x, ink.y - rect.y, ink.width, ink.height), (rect.width, rect.height)):
            diagnostics.append(Diagnostic("content_clipped", "已按明确策略裁剪框外亮点；内容及溢出诊断保留"))
    raster = _point_bounds(points)
    if raster is None:
        pixels, raster_origin = (), (rect.x, rect.y)
    else:
        if raster.width * raster.height > MAX_PIXELS:
            raise ValueError("raster_budget: 实际位图边界超出本阶段处理预算")
        pixels = tuple(tuple(int((x, cy) in points) for x in range(raster.x, raster.x + raster.width))
                       for cy in range(raster.y, raster.y + raster.height))
        raster_origin = (raster.x, raster.y)
    left = min(r.x for r in content_rects)
    right = max(r.x + r.width for r in content_rects)
    content_bounds = Rect(left, rect.y, right - left, required_height)
    return TextLayoutResult(rect, pixels, raster_origin, tuple(placements), tuple(lines), len(lines), fitting,
                            required_width, required_height, (-lines[0].min_x, -min_y),
                            content_bounds, ink, tuple(diagnostics))


def _point_bounds(points):
    if not points:
        return None
    xs, ys = zip(*points)
    return Rect(min(xs), min(ys), max(xs) - min(xs) + 1, max(ys) - min(ys) + 1)


def suggest_frame(element, screen_width):
    generated = generate_text(element)
    unwrapped = layout_text(element, Rect(0, 0, screen_width, 1), replace(element.default_presentation, wrap="none"), generated=generated)
    width = min(screen_width, unwrapped.required_width)
    result = layout_text(element, Rect(0, 0, width, 1), generated=generated)
    # Shrinking to the actual longest line does not change chosen breakpoints.
    return Rect(0, 0, min(width, result.required_width), result.required_height)


def _separate(a, b):
    return (a.x + a.width < b.x or b.x + b.width < a.x or
            a.y + a.height < b.y or b.y + b.height < a.y)


def plan_placement(screen, width, height, manual=None):
    if type(width) is not int or type(height) is not int or min(width, height) < 1:
        raise ValueError("placement dimensions must be positive integers")
    occupied = [i.rect for i in screen.instances.values() if i.visible]
    size = (screen.width, screen.height)
    if manual is not None:
        rect = Rect(manual[0], manual[1], width, height)
        diagnostics = []
        if any(not (rect.x + rect.width <= b.x or b.x + b.width <= rect.x or rect.y + rect.height <= b.y or b.y + b.height <= rect.y) for b in occupied):
            diagnostics.append(Diagnostic("overlap", "手动位置与可见框重叠"))
        if _outside(rect, size):
            diagnostics.append(Diagnostic("frame_outside_screen", "手动文字框超屏"))
        return PlacementPlan(rect, False, tuple(diagnostics))
    intersecting = [r for r in occupied if r.x < screen.width and r.y < screen.height and r.x + r.width > 0 and r.y + r.height > 0]
    xs = sorted({0, *(r.x + r.width + 1 for r in intersecting)})
    ys = sorted({0, *(r.y + r.height + 1 for r in intersecting)})
    for y in ys:
        for x in xs:
            rect = Rect(x, y, width, height)
            if not _outside(rect, size) and all(_separate(rect, other) for other in occupied):
                return PlacementPlan(rect, False)
    rect = Rect(0, max(screen.height, 0, *(r.y + r.height for r in occupied)) + 1, width, height)
    return PlacementPlan(rect, True, (Diagnostic("no_space", "屏内空间不足：请选择屏外、调整框、仅存入库或取消"),))


class TextService:
    """Synchronous snapshot computation; commits happen only after complete validation."""

    def __init__(self, session):
        self.session = session

    @staticmethod
    def _require_source(element):
        status = check_source(element.source)
        if status.state != "valid":
            raise ValueError(f"{status.state}: {status.detail}")


    generate = staticmethod(generate_text)
    layout = staticmethod(layout_text)
    suggest_frame = staticmethod(suggest_frame)

    def placement(self, width, height, manual=None):
        doc = self.session.document
        return plan_placement(doc.screens[doc.active_screen_id], width, height, manual)

    def create(self, element, rect=None, *, library_only=False, outside=False, manual=None):
        doc = self.session.document
        element = deepcopy(element)
        self.generate(element)
        if library_only:
            self._require_source(element)
            return self.session.create(element)
        screen = doc.screens[doc.active_screen_id]
        rect = rect or self.suggest_frame(element, screen.width)
        plan = self.placement(rect.width, rect.height, manual)
        if plan.needs_decision and not outside:
            raise ValueError("no_space: 屏内空间不足，创建前需要明确决策")
        self.layout(element, plan.rect, screen_size=(screen.width, screen.height))
        self._require_source(element)
        return self.session.create(element, plan.rect)

    def render_element(self, element_id):
        token = self.session.request(element_id)
        try:
            result = self.generate(self.session.document.elements[element_id])
        except (ValueError, OSError) as exc:
            self.session.publish(token, error=str(exc))
            raise
        if not self.session.publish(token, result):
            raise ValueError("stale_result: 文档或来源已变化，生成结果过期")
        return result

    def apply_draft(self, decisions=None):
        # Import locally: advanced transactions themselves use this renderer.
        from .advanced import TextEdit
        draft = self.session.draft
        if draft is None or draft.session_id != self.session.session_id:
            raise ValueError("no current text draft")
        current = self.session.document.elements.get(draft.target_id)
        if current != draft.original:
            raise ValueError("stale_draft: shared element changed since draft began")
        edit = TextEdit(self.session, draft.target_id)
        edit.candidate.text = draft.text
        committed = edit.apply(decisions)
        self.session.discard_draft()
        return committed

    def edit_rect(self, instance_id, rect):
        doc = self.session.document
        screen = doc.screens[doc.active_screen_id]
        inst = screen.instances[instance_id]
        self.layout(doc.elements[inst.element_id], rect, inst.presentation, (screen.width, screen.height))
        self._require_source(doc.elements[inst.element_id])
        return self.session.edit_rect(instance_id, rect)

    def fit_height(self, instance_id):
        doc = self.session.document
        screen = doc.screens[doc.active_screen_id]
        inst = screen.instances[instance_id]
        result = self.layout(doc.elements[inst.element_id], inst.rect, inst.presentation)
        return self.edit_rect(instance_id, replace(inst.rect, height=result.required_height))

    def place(self, element_id, rect=None, *, outside=False, manual=None):
        doc = self.session.document
        screen = doc.screens[doc.active_screen_id]
        element = doc.elements[element_id]
        rect = rect or self.suggest_frame(element, screen.width)
        plan = self.placement(rect.width, rect.height, manual)
        if plan.needs_decision and not outside:
            raise ValueError("no_space: 屏内空间不足，放置前需要明确决策")
        self.layout(element, plan.rect, screen_size=(screen.width, screen.height))
        self._require_source(element)
        return self.session.place(element_id, plan.rect)
