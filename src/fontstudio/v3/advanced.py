"""Fixed-target text transactions and local pixel history, independent of Qt.

Trials never publish session results. Only apply() may change the document, and
all conflict decisions, source checks and layout checks precede that one command.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, replace

from .model import (Element, PixelOverride, check_source, digest, override_signature,
                    validate_document, validate_override)
from .text import RENDERER_VERSION, generate_text, layout_text


def _fingerprint(element):
    return digest(repr(element).encode("utf-8"))


def _require_source(element):
    status = check_source(element.source)
    if status.state != "valid":
        raise ValueError(f"{status.state}: {status.detail}")

def _glyph_element(element, character):
    """Narrow generation dependencies without changing this glyph's signature."""
    narrowed = deepcopy(element)
    narrowed.text = character
    narrowed.glyph_settings = {c: p for c, p in narrowed.glyph_settings.items() if c == character}
    narrowed.glyph_overrides = {c: o for c, o in narrowed.glyph_overrides.items() if c == character}
    return narrowed


def _validate_layouts(doc, element, generated):
    for screen in doc.screens.values():
        for instance in screen.instances.values():
            if instance.element_id == element.id:
                layout_text(element, instance.rect, instance.presentation,
                            (screen.width, screen.height), generated=generated)


@dataclass(frozen=True)
class GlyphConflict:
    character: str
    kind: str  # removed / changed
    can_keep: bool
    old_size: tuple[int, int] | None
    new_size: tuple[int, int] | None
    can_merge: bool = False


class _Target:
    def __init__(self, session, element_id):
        self.session = session
        self.element_id = element_id
        self._session_id = session.session_id
        self._revision = session.revision
        self._base = session.document.elements[element_id]
        if self._base.kind != "text":
            raise ValueError("text element required")
        self._base_fingerprint = _fingerprint(self._base)
        self._closed = False

    @property
    def original(self):
        return deepcopy(self._base)

    @property
    def base_fingerprint(self):
        return self._base_fingerprint

    def _check(self, doc=None, *, history=False):
        if self._closed:
            raise ValueError("closed_draft: draft was applied or cancelled")
        if (self.session.session_id != self._session_id or
                history and self.session.revision != self._revision):
            raise ValueError("stale_draft: session or document history changed")
        doc = doc if doc is not None else self.session.document
        current = doc.elements.get(self.element_id)
        if current is None or _fingerprint(current) != self._base_fingerprint:
            raise ValueError("stale_draft: target changed since draft began")
        return doc

    def cancel(self):
        """Discard this transaction; the document and its history are untouched."""
        self._closed = True


class TextEdit(_Target):
    """Edit text/source/defaults/sparse glyph settings on a deep-copy candidate.

    Pixel layers cannot be edited through candidate: use GlyphDraft. A removed
    character requires 'remove'; a changed override requires 'keep' (same actual
    raster size only) or 'regenerate'. Missing, extra or inappropriate decisions
    fail without changing the document, draft or original persistent layers.
    """
    def __init__(self, session, element_id):
        super().__init__(session, element_id)
        self.candidate = self.original

    @property
    def changed(self):
        return self.candidate != self._base

    def _trial(self):
        doc = self._check()
        candidate = deepcopy(self.candidate)
        if (not isinstance(candidate, Element) or candidate.id != self.element_id or
                candidate.kind != "text"):
            raise ValueError("candidate must retain target ID and text kind")
        if type(candidate.text) is not str:
            raise ValueError("candidate text must be a string")
        if candidate.glyph_overrides != self._base.glyph_overrides:
            raise ValueError("pixel layers must be edited through GlyphDraft or conflict decisions")
        # Removed layers remain in the actual draft until explicitly confirmed.
        # The validation-only copy must not contain an absent override key.
        validation = deepcopy(candidate)
        validation.glyph_overrides = {c: o for c, o in validation.glyph_overrides.items()
                                      if c in validation.text}
        doc.elements[self.element_id] = validation
        validate_document(doc)
        generated = generate_text(candidate, apply_overrides=False)
        return candidate, generated

    def preview(self):
        """Return unoverridden trial glyphs; never update the formal result cache."""
        return self._trial()[1]

    def _conflicts(self, candidate, generated):
        records = []
        keys = (set(self._base.glyph_settings) | set(candidate.glyph_settings) |
                set(self._base.glyph_overrides))
        for char in sorted(keys):
            override = self._base.glyph_overrides.get(char)
            old_size = (override.width, override.height) if override is not None else None
            if char not in generated.glyphs:
                records.append(GlyphConflict(char, "removed", False, old_size, None))
            elif override is not None:
                glyph = generated.glyphs[char]
                size = (glyph.width, glyph.height)
                signature = override_signature(candidate, RENDERER_VERSION, char)
                if (override.signature_version != 1 or override.signature.lower() != signature or
                        old_size != size):
                    records.append(GlyphConflict(char, "changed", old_size == size, old_size, size,
                                                 old_size == size and override.base_pixels is not None))
        return records

    def conflicts(self):
        candidate, generated = self._trial()
        return self._conflicts(candidate, generated)
    def apply(self, decisions: dict[str, str] | None = None, *, pixel_layer=None) -> bool:
        candidate, trial = self._trial()
        conflicts = self._conflicts(candidate, trial)
        decisions = {} if decisions is None else decisions
        if type(decisions) is not dict or set(decisions) != {c.character for c in conflicts}:
            raise ValueError("override_conflict: explicit decisions required for exactly the conflicting characters")
        for conflict in conflicts:
            char, choice = conflict.character, decisions[conflict.character]
            if conflict.kind == "removed":
                if choice != "remove":
                    raise ValueError("override_conflict: removed character requires explicit remove")
                candidate.glyph_settings.pop(char, None)
                candidate.glyph_overrides.pop(char, None)
            elif choice == "keep" and conflict.can_keep:
                old = candidate.glyph_overrides[char]
                candidate.glyph_overrides[char] = replace(
                    old, signature=override_signature(candidate, RENDERER_VERSION, char),
                    signature_version=1, base_pixels=None)
            elif choice == "merge" and conflict.can_keep and candidate.glyph_overrides[char].base_pixels is not None:
                old = candidate.glyph_overrides[char]
                raw = trial.glyphs[char].pixels
                from .model import rebase_override
                candidate.glyph_overrides[char] = replace(
                    old, pixels=rebase_override(raw, old), base_pixels=raw,
                    signature=override_signature(candidate, RENDERER_VERSION, char), signature_version=1)
            elif choice == "regenerate":
                candidate.glyph_overrides.pop(char, None)
            else:
                raise ValueError("override_conflict: keep/merge require identical actual raster dimensions; otherwise regenerate")
        if pixel_layer is not None:
            char, layer = pixel_layer
            if char not in trial.glyphs or layer.signature != override_signature(candidate, RENDERER_VERSION, char):
                raise ValueError("stale pixel layer")
            validate_override(layer)
            candidate.glyph_overrides[char] = layer
        generated = generate_text(candidate)

        def change(doc):
            self._check(doc)
            _validate_layouts(doc, candidate, generated)
            # Recheck after all computation, just before publication. Accepting a
            # new source identity is explicit in candidate, never implicit here.
            _require_source(candidate)
            doc.elements[self.element_id] = deepcopy(candidate)

        committed = self.session.commit(change)
        self._closed = True
        return committed


class GlyphDraft(_Target):
    """Local binary raster draft, one history entry per stroke/set_pixels call.
    The initial raster is freshly formally generated (including a current
    override), never a parameter trial. Any intervening document command or
    undo/redo invalidates this history, even if the target later looks identical.
    UI selection transforms can pass their completed fixed-grid matrix directly
    to set_pixels; no transform implementation or Qt dependency is needed here.
    """
    def __init__(self, session, element_id, character, candidate=None):
        super().__init__(session, element_id)
        if not isinstance(character, str) or len(character) != 1:
            raise ValueError("one glyph scalar required")
        if character not in self._base.text:
            raise ValueError("character is absent from the generated text")
        self._candidate = deepcopy(candidate if candidate is not None else self._base)
        generated = generate_text(_glyph_element(self._candidate, character), apply_overrides=candidate is None)
        if character not in generated.glyphs:
            raise ValueError("character is absent from the generated text")
        self.character = character
        self._glyph = generated.glyphs[character]
        self._signature = override_signature(self._candidate, RENDERER_VERSION, character)
        self._initial = self._glyph.pixels
        self._values = [self._initial]
        self._patches = [{}]
        self._cursor = 0
        self._stroke = None
        self._check(history=True)
        _require_source(self._base)

    def rebase(self, candidate):
        self._ready()
        glyph = generate_text(_glyph_element(candidate, self.character), apply_overrides=False).glyphs[self.character]
        if (glyph.width, glyph.height) != (self.width, self.height):
            raise ValueError("像素草稿尺寸改变；请先应用或取消像素草稿")
        from .model import rebase_override
        old = self._base.glyph_overrides.get(self.character)
        if old is not None and old.base_pixels is None and old.signature.lower() != override_signature(candidate, RENDERER_VERSION, self.character):
            raise ValueError("旧覆盖缺少基准；请先应用参数并明确处理覆盖冲突")
        baseline = (rebase_override(glyph.pixels, old) if old.base_pixels is not None else old.pixels) if old else glyph.pixels
        self._values = [tuple(tuple(patch.get((x, y), baseline[y][x])
                              for x in range(self.width)) for y in range(self.height)) for patch in self._patches]
        self._initial = self._values[0]
        self._glyph = glyph
        self._candidate = deepcopy(candidate)
        self._signature = override_signature(candidate, RENDERER_VERSION, self.character)

    def layer(self):
        raw = generate_text(_glyph_element(self._candidate, self.character), apply_overrides=False).glyphs[self.character].pixels
        return PixelOverride(self.pixels, self.width, self.height, self._signature, 1, raw)

    @property
    def signature(self):
        return self._signature

    @property
    def width(self):
        return self._glyph.width

    @property
    def height(self):
        return self._glyph.height

    @property
    def baseline(self):
        return self._glyph.baseline

    @property
    def raw_pixels(self):
        return self._glyph.raw_pixels

    @property
    def advance(self):
        return self._glyph.advance

    def validate_current(self):
        """Gate native pointer events before changing even the local display."""
        self._ready()

    @property
    def pixels(self):
        return self._stroke if self._stroke is not None else self._values[self._cursor]

    @property
    def changed(self):
        return self.pixels != self._initial

    @property
    def can_undo(self):
        return self._cursor > 0

    @property
    def can_redo(self):
        return self._cursor + 1 < len(self._values)

    def _ready(self):
        self._check(history=True)
        _require_source(self._base)

    def _matrix(self, pixels):
        if not isinstance(pixels, (tuple, list)) or any(not isinstance(row, (tuple, list)) for row in pixels):
            raise ValueError("pixels must be binary rows")
        matrix = tuple(tuple(row) for row in pixels)
        validate_override(PixelOverride(matrix, self.width, self.height, self._signature))
        return matrix

    def _push(self, pixels):
        if pixels == self._values[self._cursor]:
            return False
        patch = dict(self._patches[self._cursor])
        for y, row in enumerate(pixels):
            for x, bit in enumerate(row):
                if bit != self._values[self._cursor][y][x]:
                    patch[(x, y)] = bit
        self._patches = self._patches[:self._cursor + 1] + [patch]
        self._values = self._values[:self._cursor + 1] + [pixels]
        self._cursor += 1
        return True

    def set_pixels(self, pixels) -> bool:
        self._ready()
        matrix = self._matrix(pixels)
        if self._stroke is not None:
            changed = matrix != self._stroke
            self._stroke = matrix
            return changed
        return self._push(matrix)

    def begin_stroke(self):
        self._ready()
        if self._stroke is not None:
            raise ValueError("a stroke is already active")
        self._stroke = self.pixels

    def paint(self, x, y, bit):
        self._ready()
        if self._stroke is None:
            raise ValueError("begin_stroke is required")
        if (type(x) is not int or type(y) is not int or type(bit) is not int or
                not 0 <= x < self.width or not 0 <= y < self.height or bit not in (0, 1)):
            raise ValueError("pixel coordinate or binary value is invalid")
        rows = [list(row) for row in self._stroke]
        rows[y][x] = bit
        self._stroke = tuple(tuple(row) for row in rows)

    def end_stroke(self) -> bool:
        self._ready()
        if self._stroke is None:
            return False
        matrix, self._stroke = self._stroke, None
        return self._push(matrix)

    def cancel_stroke(self) -> bool:
        # Cancellation must remain possible even after a source/history change.
        active = self._stroke is not None
        self._stroke = None
        return active

    def undo(self) -> bool:
        self._ready()
        self.cancel_stroke()
        if not self.can_undo:
            return False
        self._cursor -= 1
        return True

    def redo(self) -> bool:
        self._ready()
        self.cancel_stroke()
        if not self.can_redo:
            return False
        self._cursor += 1
        return True

    def apply(self) -> bool:
        self._ready()
        if self._stroke is not None:
            raise ValueError("finish or cancel the active stroke before applying")
        if not self.changed:
            self._closed = True
            return False
        candidate = self.original
        old = candidate.glyph_overrides.get(self.character)
        raw = generate_text(_glyph_element(candidate, self.character), apply_overrides=False).glyphs[self.character].pixels
        base = old.base_pixels if old is not None else raw
        candidate.glyph_overrides[self.character] = PixelOverride(
            self.pixels, self.width, self.height, self._signature, 1, base)
        selected = generate_text(_glyph_element(candidate, self.character)).glyphs[self.character]
        # Unrelated stale layers must neither block this glyph nor become formal
        # pixels. Use a discarded unoverridden trial solely for layout validation.
        generated = generate_text(candidate, apply_overrides=False)
        for char, override in candidate.glyph_overrides.items():
            glyph = generated.glyphs[char]
            if (override.signature_version == 1 and
                    override.signature.lower() == override_signature(candidate, RENDERER_VERSION, char) and
                    (override.width, override.height) == (glyph.width, glyph.height)):
                generated.glyphs[char] = replace(glyph, pixels=override.pixels)
        generated.glyphs[self.character] = selected

        def change(doc):
            self._check(doc, history=True)
            _validate_layouts(doc, candidate, generated)
            _require_source(candidate)
            doc.elements[self.element_id] = deepcopy(candidate)

        committed = self.session.commit(change)
        self._closed = True
        return committed
