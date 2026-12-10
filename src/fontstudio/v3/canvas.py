"""Stage 07 pure canvas commands and bounded transparent screen composition.

Ordering is ascending z_order with insertion order breaking ties. X/Y edits set
selection-union coordinates by translation; width/height edits set each ungrouped
instance's size and reject groups. Integer rounding is nearest, ties away from zero.
Every document mutation is one DocumentSession.commit; selection is session state.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, replace
from typing import Iterable, Mapping, TYPE_CHECKING

from .model import Instance, Presentation, Rect, Screen, integer, new_id
from .session import DocumentSession

if TYPE_CHECKING:
    from .image import FittedImage
    from .text import TextLayoutResult

MAX_PIXELS = 4_194_304


@dataclass(frozen=True)
class ResizeAnalysis:
    session_id: str
    revision: int
    screen_id: str
    width: int
    height: int
    affected: tuple[str, ...]
    oversized: tuple[str, ...]


@dataclass(frozen=True)
class ScreenDiagnostic:
    instance_id: str
    code: str
    message: str


def _ordered(screen: Screen) -> tuple[str, ...]:
    return tuple(sorted(screen.instances, key=lambda iid: screen.instances[iid].z_order))


def _expanded(screen: Screen, ids: Iterable[str]) -> tuple[str, ...]:
    if isinstance(ids, (str, bytes)):
        raise ValueError("instance IDs must be a nonempty collection of unique IDs")
    try:
        requested = tuple(ids)
    except TypeError as exc:
        raise ValueError("instance IDs must be a nonempty collection of unique IDs") from exc
    if not requested or any(type(iid) is not str for iid in requested):
        raise ValueError("instance IDs must be nonempty valid strings")
    if len(set(requested)) != len(requested):
        raise ValueError("instance IDs must be unique")
    if any(iid not in screen.instances for iid in requested):
        raise ValueError("instance ID does not exist on the active screen")
    selected = set(requested)
    for iid in requested:
        gid = screen.instances[iid].group_id
        if gid is not None:
            selected.update(screen.groups[gid])
    return tuple(iid for iid in _ordered(screen) if iid in selected)


def _bounds(screen: Screen, ids: Iterable[str]) -> Rect:
    rects = [screen.instances[iid].rect for iid in ids]
    x, y = min(r.x for r in rects), min(r.y for r in rects)
    return Rect(x, y, max(r.x + r.width for r in rects) - x,
                max(r.y + r.height for r in rects) - y)


def _units(screen: Screen, ids: tuple[str, ...]) -> tuple[tuple[str, ...], ...]:
    result, seen = [], set()
    for iid in ids:
        if iid in seen:
            continue
        gid = screen.instances[iid].group_id
        members = set(screen.groups[gid]) if gid is not None else {iid}
        unit = tuple(member for member in ids if member in members)
        result.append(unit)
        seen.update(unit)
    return tuple(result)


def _unlocked(screen: Screen, ids: Iterable[str]) -> None:
    if any(screen.instances[iid].locked for iid in ids):
        raise ValueError("operation includes a locked instance")


def _translate(screen: Screen, ids: Iterable[str], dx: int, dy: int) -> None:
    for iid in ids:
        item = screen.instances[iid]
        item.rect = replace(item.rect, x=item.rect.x + dx, y=item.rect.y + dy)


def _outside(rect: Rect, width: int, height: int) -> bool:
    return rect.x < 0 or rect.y < 0 or rect.x + rect.width > width or rect.y + rect.height > height


def _round_ratio(numerator: int, denominator: int) -> int:
    sign = -1 if numerator < 0 else 1
    return sign * ((2 * abs(numerator) + denominator) // (2 * denominator))


def _move_units_inside(screen: Screen, ids: tuple[str, ...], width: int, height: int) -> None:
    _unlocked(screen, ids)
    units = [(unit, _bounds(screen, unit)) for unit in _units(screen, ids)]
    if any(rect.width > width or rect.height > height for _, rect in units):
        raise ValueError("oversized instance or group cannot fit inside the screen")
    for unit, rect in units:
        x = min(max(rect.x, 0), width - rect.width)
        y = min(max(rect.y, 0), height - rect.height)
        _translate(screen, unit, x - rect.x, y - rect.y)


def screen_diagnostics(screen: Screen) -> tuple[ScreenDiagnostic, ...]:
    """Frame diagnostics include hidden instances; they never change coordinates."""
    result = []
    for iid in _ordered(screen):
        rect = screen.instances[iid].rect
        if _outside(rect, screen.width, screen.height):
            result.append(ScreenDiagnostic(iid, "frame_outside", "instance frame extends outside the screen"))
        if rect.width > screen.width or rect.height > screen.height:
            result.append(ScreenDiagnostic(iid, "oversized", "instance frame cannot fit inside the screen"))
    return tuple(result)


class CanvasService:
    def __init__(self, session: DocumentSession):
        self.session = session

    def expanded(self, ids: Iterable[str]) -> tuple[str, ...]:
        doc = self.session.document
        return _expanded(doc.screens[doc.active_screen_id], ids)

    def _commit(self, ids, operation, *, allow_locked=False) -> bool:
        # Freeze generators before the callback, and validate against the candidate.
        if isinstance(ids, (str, bytes)):
            raise ValueError("instance IDs must be a nonempty collection of unique IDs")
        try:
            requested = tuple(ids)
        except TypeError as exc:
            raise ValueError("instance IDs must be a nonempty collection of unique IDs") from exc
        def change(doc):
            screen = doc.screens[doc.active_screen_id]
            selected = _expanded(screen, requested)
            if not allow_locked:
                _unlocked(screen, selected)
            operation(doc, screen, selected)
        return self.session.commit(change)

    def move(self, ids: Iterable[str], dx: int, dy: int) -> bool:
        if type(dx) is not int or type(dy) is not int:
            raise ValueError("move deltas must be integers")
        return self._commit(ids, lambda doc, screen, selected: _translate(screen, selected, dx, dy))

    def edit(self, ids: Iterable[str], field: str, value: int) -> bool:
        if field not in ("x", "y", "width", "height"):
            raise ValueError("rect field must be x, y, width, or height")
        integer(value, field, -32768 if field in ("x", "y") else 1,
                32767 if field in ("x", "y") else 4096)
        def operation(doc, screen, selected):
            if field in ("x", "y"):
                delta = value - getattr(_bounds(screen, selected), field)
                _translate(screen, selected, delta if field == "x" else 0, delta if field == "y" else 0)
            else:
                if any(screen.instances[iid].group_id is not None for iid in selected):
                    raise ValueError("width/height edits require ungrouped instances")
                for iid in selected:
                    item = screen.instances[iid]
                    item.rect = replace(item.rect, **{field: value})
                # Preflight the entire image batch before publishing any frames.
                from .image import MAX_PIXELS as IMAGE_MAX_PIXELS, fit_image, generate_image
                images = [screen.instances[iid] for iid in selected
                          if doc.elements[screen.instances[iid].element_id].kind == "image"]
                if any(item.rect.width * item.rect.height > IMAGE_MAX_PIXELS for item in images):
                    raise ValueError("image target exceeds supported processing budget")
                generated = {}
                for item in images:
                    if item.element_id not in generated:
                        generated[item.element_id] = generate_image(doc.elements[item.element_id])
                    fit_image(generated[item.element_id], item.rect, item.presentation.fit)
        return self._commit(ids, operation)

    def split_text_instance(self, instance_id: str) -> tuple[str, ...]:
        """Replace one text placement with per-character elements at identical pixels.

        The original shared definition remains in the library and continues to
        serve every other placement. The complete split is a single document
        command and refuses unsupported/overflowing content atomically.
        """
        from .text import GeneratedText, generate_text, layout_text

        doc = self.session.document
        screen = doc.screens[doc.active_screen_id]
        if type(instance_id) is not str or instance_id not in screen.instances:
            raise ValueError("text placement does not exist on the active screen")
        original_instance = screen.instances[instance_id]
        if original_instance.locked:
            raise ValueError("locked text placement cannot be split")
        if original_instance.group_id is not None:
            raise ValueError("ungroup the text placement before splitting")
        original_element = doc.elements[original_instance.element_id]
        if original_element.kind != "text":
            raise ValueError("only a text placement can be split into characters")
        if not original_element.text:
            raise ValueError("empty text cannot be split")

        generated = generate_text(original_element)
        layout = layout_text(original_element, original_instance.rect,
                             original_instance.presentation,
                             (screen.width, screen.height), generated=generated)
        if any(item.code == "content_overflow" for item in layout.diagnostics):
            raise ValueError("text placement overflows its frame; resize or resolve overflow before splitting")
        if len(layout.glyph_placements) < 2:
            raise ValueError("text placement has fewer than two drawable character cells")

        original_pixels = {(layout.raster_origin[0] + x, layout.raster_origin[1] + y)
                           for y, row in enumerate(layout.pixels)
                           for x, bit in enumerate(row) if bit}
        replacement_pixels = set()
        presentation = replace(original_instance.presentation, wrap="none", align="left",
                               line_spacing=0, overflow="mark")
        replacements = []
        for ordinal, placement in enumerate(layout.glyph_placements, 1):
            character = placement.character
            element = deepcopy(original_element)
            element.id = new_id()
            element.text = character
            element.name = f"单字{ordinal} · {character}"
            element.glyph_settings = ({character: deepcopy(original_element.glyph_settings[character])}
                                      if character in original_element.glyph_settings else {})
            element.glyph_overrides = ({character: deepcopy(original_element.glyph_overrides[character])}
                                       if character in original_element.glyph_overrides else {})
            glyph = generated.glyphs[character]
            char_generated = GeneratedText({character: glyph}, (), ((character,),))
            frame_width = max(1, glyph.width, glyph.advance) - min(0, glyph.advance)
            frame = Rect(0, 0, frame_width, glyph.height)
            local = layout_text(element, frame, presentation, generated=char_generated)
            if any(item.code == "content_overflow" for item in local.diagnostics):
                raise ValueError(f"U+{ord(character):04X} cannot fit its own frame")
            local_placement = local.glyph_placements[0]
            rect = Rect(placement.x - local_placement.x, placement.y - local_placement.y,
                        frame.width, frame.height)
            if not -32768 <= rect.x <= 32767 or not -32768 <= rect.y <= 32767 or frame.width > 4096:
                raise ValueError("split placement exceeds supported coordinate bounds")
            positioned = layout_text(element, rect, presentation, generated=char_generated)
            replacement_pixels.update((positioned.raster_origin[0] + x, positioned.raster_origin[1] + y)
                                      for y, row in enumerate(positioned.pixels)
                                      for x, bit in enumerate(row) if bit)
            replacements.append((element, rect, presentation))
        if replacement_pixels != original_pixels:
            raise ValueError("split would change rendered pixels; resolve clipping or overflow first")

        new_instance_ids = [instance_id]
        def operation(candidate, target_screen, selected):
            if selected != (instance_id,):
                raise ValueError("split requires exactly one ungrouped placement")
            source = target_screen.instances[instance_id]
            if source.locked or source.group_id is not None:
                raise ValueError("locked or grouped text placement cannot be split")
            if candidate.elements[source.element_id].kind != "text":
                raise ValueError("only a text placement can be split into characters")
            for ordinal, (element, rect, presentation) in enumerate(replacements):
                candidate.elements[element.id] = deepcopy(element)
                if ordinal == 0:
                    source.element_id = element.id
                    source.rect = rect
                    source.presentation = presentation
                else:
                    iid = new_id()
                    new_instance_ids.append(iid)
                    target_screen.instances[iid] = replace(
                        deepcopy(source), id=iid, element_id=element.id, rect=rect,
                        presentation=presentation, group_id=None)
        self._commit([instance_id], operation)
        self.session.select("instance", instance_id)
        return tuple(new_instance_ids)

    def duplicate(self, ids: Iterable[str], independent: bool = False) -> tuple[str, ...]:
        if type(independent) is not bool:
            raise ValueError("independent must be a boolean")
        copied_ids = []
        def operation(doc, screen, selected):
            definitions, placements = {}, {}
            for iid in selected:
                original = screen.instances[iid]
                copied = deepcopy(original)
                copied.id, copied.group_id = new_id(), None
                if independent:
                    if original.element_id not in definitions:
                        element = deepcopy(doc.elements[original.element_id])
                        element.id = new_id()
                        element.name += " 副本"
                        doc.elements[element.id] = element
                        definitions[original.element_id] = element.id
                    copied.element_id = definitions[original.element_id]
                placements[iid] = copied.id
                screen.instances[copied.id] = copied
                copied_ids.append(copied.id)
            for gid, members in list(screen.groups.items()):
                if all(iid in placements for iid in members):
                    new_gid = new_id()
                    screen.groups[new_gid] = tuple(placements[iid] for iid in members)
                    for iid in screen.groups[new_gid]:
                        screen.instances[iid].group_id = new_gid
        self._commit(ids, operation, allow_locked=True)
        self.session.select("instance", copied_ids[0])
        return tuple(copied_ids)

    def delete(self, ids: Iterable[str]) -> bool:
        removed = set()
        def operation(doc, screen, selected):
            removed.update(selected)
            for iid in selected:
                del screen.instances[iid]
            for gid, members in list(screen.groups.items()):
                remaining = tuple(iid for iid in members if iid in screen.instances)
                if len(remaining) < 2:
                    del screen.groups[gid]
                    for iid in remaining:
                        screen.instances[iid].group_id = None
                else:
                    screen.groups[gid] = remaining
        result = self._commit(ids, operation)
        if self.session.selection and self.session.selection[0] == "instance" and self.session.selection[1] in removed:
            self.session.select(None)
        return result

    def group(self, ids: Iterable[str]) -> str:
        gid = new_id()
        def operation(doc, screen, selected):
            if any(screen.instances[iid].group_id is not None for iid in selected):
                raise ValueError("instances already grouped; nested groups are not supported")
            if len(selected) < 2:
                raise ValueError("group requires at least two instances")
            screen.groups[gid] = selected
            for iid in selected:
                screen.instances[iid].group_id = gid
        self._commit(ids, operation)
        return gid

    def ungroup(self, ids: Iterable[str]) -> bool:
        def operation(doc, screen, selected):
            groups = {screen.instances[iid].group_id for iid in selected} - {None}
            for gid in groups:
                for iid in screen.groups.pop(gid):
                    screen.instances[iid].group_id = None
        return self._commit(ids, operation)

    def flags(self, ids: Iterable[str], visible: bool | None = None, locked: bool | None = None) -> bool:
        if any(value is not None and type(value) is not bool for value in (visible, locked)):
            raise ValueError("visible and locked must be booleans or None")
        def operation(doc, screen, selected):
            for iid in selected:
                if visible is not None:
                    screen.instances[iid].visible = visible
                if locked is not None:
                    screen.instances[iid].locked = locked
        return self._commit(ids, operation, allow_locked=True)

    def layer(self, ids: Iterable[str], action: str) -> bool:
        if action not in ("front", "back", "raise", "lower"):
            raise ValueError("layer action must be front, back, raise, or lower")
        def operation(doc, screen, selected):
            order, selected_set = list(_ordered(screen)), set(selected)
            if len(order) > 65536:
                raise ValueError("too many instances to renormalize integer z_order")
            if action in ("front", "back"):
                other = [iid for iid in order if iid not in selected_set]
                order = other + list(selected) if action == "front" else list(selected) + other
            elif action == "raise":
                for index in range(len(order) - 2, -1, -1):
                    if order[index] in selected_set and order[index + 1] not in selected_set:
                        order[index], order[index + 1] = order[index + 1], order[index]
            else:
                for index in range(1, len(order)):
                    if order[index] in selected_set and order[index - 1] not in selected_set:
                        order[index], order[index - 1] = order[index - 1], order[index]
            start = 0 if len(order) <= 32768 else -32768
            for z, iid in enumerate(order, start):
                screen.instances[iid].z_order = z
        return self._commit(ids, operation)

    def align(self, ids: Iterable[str], mode: str, to_screen: bool = False) -> bool:
        if mode not in ("left", "right", "top", "bottom", "hcenter", "vcenter"):
            raise ValueError("align mode must be left, right, top, bottom, hcenter, or vcenter")
        if type(to_screen) is not bool:
            raise ValueError("to_screen must be a boolean")
        def operation(doc, screen, selected):
            units = _units(screen, selected)
            if not to_screen and len(units) < 2:
                raise ValueError("selection alignment requires at least two units")
            target = Rect(0, 0, screen.width, screen.height) if to_screen else _bounds(screen, selected)
            for unit in units:
                rect = _bounds(screen, unit)
                dx = dy = 0
                if mode == "left":
                    dx = target.x - rect.x
                elif mode == "right":
                    dx = target.x + target.width - rect.width - rect.x
                elif mode == "top":
                    dy = target.y - rect.y
                elif mode == "bottom":
                    dy = target.y + target.height - rect.height - rect.y
                elif mode == "hcenter":
                    dx = _round_ratio(2 * target.x + target.width - rect.width, 2) - rect.x
                else:
                    dy = _round_ratio(2 * target.y + target.height - rect.height, 2) - rect.y
                _translate(screen, unit, dx, dy)
        return self._commit(ids, operation)

    def distribute(self, ids: Iterable[str], axis: str) -> bool:
        if axis not in ("x", "y"):
            raise ValueError("distribution axis must be x or y")
        def operation(doc, screen, selected):
            units = [(unit, _bounds(screen, unit)) for unit in _units(screen, selected)]
            if len(units) < 3:
                raise ValueError("distribution requires at least three units")
            units.sort(key=lambda pair: getattr(pair[1], axis))
            size = "width" if axis == "x" else "height"
            first, last = units[0][1], units[-1][1]
            start = getattr(first, axis)
            end = getattr(last, axis) + getattr(last, size)
            free = end - start - sum(getattr(rect, size) for _, rect in units)
            count, consumed = len(units) - 1, 0
            for index, (unit, rect) in enumerate(units):
                position = _round_ratio((start + consumed) * count + index * free, count)
                delta = position - getattr(rect, axis)
                _translate(screen, unit, delta if axis == "x" else 0, delta if axis == "y" else 0)
                consumed += getattr(rect, size)
        return self._commit(ids, operation)

    def move_inside(self, ids: Iterable[str]) -> bool:
        return self._commit(ids, lambda doc, screen, selected:
                            _move_units_inside(screen, selected, screen.width, screen.height))

    def analyze_resize(self, width: int, height: int) -> ResizeAnalysis:
        integer(width, "screen width", 1, 16384)
        integer(height, "screen height", 1, 16384)
        doc = self.session.document
        screen = doc.screens[doc.active_screen_id]
        return self._analysis(screen, width, height)

    def _analysis(self, screen: Screen, width: int, height: int) -> ResizeAnalysis:
        affected, oversized = set(), set()
        order = _ordered(screen)
        for unit in _units(screen, order):
            rect = _bounds(screen, unit)
            if _outside(rect, width, height):
                affected.update(unit)
            if rect.width > width or rect.height > height:
                oversized.update(unit)
        return ResizeAnalysis(self.session.session_id, self.session.revision, screen.id, width, height,
                              tuple(iid for iid in order if iid in affected),
                              tuple(iid for iid in order if iid in oversized))

    def resize(self, analysis: ResizeAnalysis, decision: str = "keep") -> bool:
        if not isinstance(analysis, ResizeAnalysis):
            raise ValueError("resize requires a ResizeAnalysis")
        if decision not in ("keep", "move", "cancel"):
            raise ValueError("resize decision must be keep, move, or cancel")
        def validate(screen):
            if (analysis.session_id != self.session.session_id or analysis.revision != self.session.revision
                    or analysis.screen_id != screen.id):
                raise ValueError("stale resize analysis: session, revision, or active screen changed")
            integer(analysis.width, "screen width", 1, 16384)
            integer(analysis.height, "screen height", 1, 16384)
            if analysis != self._analysis(screen, analysis.width, analysis.height):
                raise ValueError("resize analysis does not match the current screen")
        if decision == "cancel":
            doc = self.session.document
            validate(doc.screens[doc.active_screen_id])
            return False
        def change(doc):
            screen = doc.screens[doc.active_screen_id]
            validate(screen)
            if decision == "move":
                if analysis.oversized:
                    raise ValueError("oversized instance or group cannot fit inside the screen")
                _move_units_inside(screen, analysis.affected, analysis.width, analysis.height)
            screen.width, screen.height = analysis.width, analysis.height
        return self.session.commit(change)


def compose_screen(screen: Screen, text_layouts: Mapping[str, TextLayoutResult],
                   image_layouts: Mapping[str, FittedImage]) -> tuple[tuple[int, ...], ...]:
    """OR visible rasters at their real origins, clipping only to the screen.

    Layout maps are keyed by instance ID. Every visible instance needs exactly one
    layout; hidden instances require none. This function never regenerates pixels.
    """
    integer(screen.width, "screen width", 1, 16384)
    integer(screen.height, "screen height", 1, 16384)
    if screen.width * screen.height > MAX_PIXELS:
        raise ValueError("screen composition exceeds supported area budget of 4194304 pixels")
    rows = [bytearray(screen.width) for _ in range(screen.height)]
    for iid in _ordered(screen):
        if not screen.instances[iid].visible:
            continue
        if iid in text_layouts and iid in image_layouts:
            raise ValueError(f"ambiguous text/image layout for visible instance {iid}")
        if iid in text_layouts:
            layout = text_layouts[iid]
            ox, oy = layout.raster_origin
        elif iid in image_layouts:
            layout = image_layouts[iid]
            ox, oy = layout.origin
        else:
            raise ValueError(f"missing layout for visible instance {iid}")
        for y in range(max(0, -oy), min(len(layout.pixels), screen.height - oy)):
            row = layout.pixels[y]
            for x in range(max(0, -ox), min(len(row), screen.width - ox)):
                if row[x]:
                    rows[oy + y][ox + x] = 1
    return tuple(tuple(row) for row in rows)
