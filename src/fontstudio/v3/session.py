"""Atomic v3 in-memory commands, local drafts, and stale-result publication guard."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, replace
import hashlib
from typing import Callable
from uuid import uuid4

from .model import (Element, Instance, ProjectDocument, Rect, check_source,
                    new_id, validate_document)


@dataclass
class TextDraft:
    session_id: str
    target_id: str
    original: Element
    values: list[str]
    cursor: int = 0

    @property
    def text(self) -> str:
        return self.values[self.cursor]

    @property
    def changed(self) -> bool:
        return self.text != self.original.text

    def input(self, value: str) -> None:
        if type(value) is not str:
            raise ValueError("text must be a string")
        if value == self.text:
            return
        self.values = self.values[:self.cursor + 1] + [value]
        self.cursor += 1

    def undo(self) -> bool:
        if self.cursor == 0:
            return False
        self.cursor -= 1
        return True

    def redo(self) -> bool:
        if self.cursor + 1 == len(self.values):
            return False
        self.cursor += 1
        return True


@dataclass(frozen=True)
class RequestToken:
    session_id: str
    target_id: str
    sequence: int
    revision: int
    fingerprint: str


class DocumentSession:
    """Only committed document snapshots enter history; callers receive copies."""

    def __init__(self, document: ProjectDocument | None = None):
        current = deepcopy(document) if document is not None else ProjectDocument()
        validate_document(current)
        self._document = current
        self._saved = deepcopy(current)
        self._undo: list[ProjectDocument] = []
        self._redo: list[ProjectDocument] = []
        self._used_ids = self._ids(current)
        self.session_id = uuid4().hex
        self.revision = 0
        self.selection: tuple[str, str] | None = None  # library/instance, target ID
        self.workspace = "canvas"
        self.zoom = 1
        self.draft: TextDraft | None = None
        self._result_fingerprints: dict[str, str] = {}
        self._next_request = 0
        self._requests: dict[str, RequestToken] = {}
        self._results: dict[str, object] = {}
        self._errors: dict[str, str] = {}

    @property
    def document(self) -> ProjectDocument:
        return deepcopy(self._document)

    @property
    def dirty(self) -> bool:
        return self._document != self._saved

    @property
    def can_undo(self) -> bool:
        return bool(self._undo)

    @property
    def can_redo(self) -> bool:
        return bool(self._redo)

    @staticmethod
    def _ids(document):
        return ({document.id} | set(document.elements) | set(document.screens) |
                {iid for screen in document.screens.values() for iid in screen.instances} |
                {gid for screen in document.screens.values() for gid in screen.groups})

    def _clear_results(self):
        self._requests.clear()
        self._results.clear()
        self._result_fingerprints.clear()
        self._errors.clear()

    def cancel_pending_results(self):
        """Invalidate requests/results on accepted close without changing the document."""
        self._clear_results()

    def _invalidate(self):
        self.revision += 1
        self._clear_results()

    def commit(self, change: Callable[[ProjectDocument], None]) -> bool:
        """Run and validate a complete operation before publishing any changes."""
        candidate = deepcopy(self._document)
        change(candidate)
        validate_document(candidate)
        if candidate == self._document:
            return False
        added = self._ids(candidate) - self._ids(self._document)
        if added & self._used_ids:
            raise ValueError("document IDs cannot be reused")
        self._undo.append(self._document)
        self._document = deepcopy(candidate)
        self._used_ids.update(added)
        self._redo.clear()
        self._invalidate()
        return True

    def create(self, element: Element, rect: Rect | None = None, screen_id: str | None = None) -> str | None:
        instance_id = new_id() if rect is not None else None
        def change(doc):
            if element.id in doc.elements:
                raise ValueError("duplicate element ID")
            doc.elements[element.id] = deepcopy(element)
            if instance_id is not None:
                screen = doc.screens[screen_id or doc.active_screen_id]
                screen.instances[instance_id] = Instance(instance_id, element.id, rect, deepcopy(element.default_presentation))
        self.commit(change)
        self.selection = ("instance", instance_id) if instance_id else ("library", element.id)
        return instance_id

    def place(self, element_id: str, rect: Rect, screen_id: str | None = None) -> str:
        instance_id = new_id()
        def change(doc):
            element = doc.elements[element_id]
            screen = doc.screens[screen_id or doc.active_screen_id]
            screen.instances[instance_id] = Instance(instance_id, element_id, rect, deepcopy(element.default_presentation))
        self.commit(change)
        self.selection = ("instance", instance_id)
        return instance_id

    def edit_rect(self, instance_id: str, rect: Rect, screen_id: str | None = None) -> bool:
        def change(doc):
            instance = doc.screens[screen_id or doc.active_screen_id].instances[instance_id]
            if instance.locked:
                raise ValueError("instance is locked")
            instance.rect = rect
        return self.commit(change)

    def batch_move(self, instance_ids: list[str], dx: int, dy: int, screen_id: str | None = None) -> bool:
        if type(dx) is not int or type(dy) is not int or not instance_ids or len(set(instance_ids)) != len(instance_ids):
            raise ValueError("invalid batch move")
        def change(doc):
            screen = doc.screens[screen_id or doc.active_screen_id]
            for iid in instance_ids:
                instance = screen.instances[iid]
                if instance.locked:
                    raise ValueError("instance is locked")
                instance.rect = replace(instance.rect, x=instance.rect.x + dx, y=instance.rect.y + dy)
        return self.commit(change)

    def duplicate_instance(self, instance_id: str, screen_id: str | None = None) -> str:
        duplicate_id = new_id()
        def change(doc):
            screen = doc.screens[screen_id or doc.active_screen_id]
            origin = screen.instances[instance_id]
            copy = deepcopy(origin)
            copy.id = duplicate_id
            copy.group_id = None
            screen.instances[duplicate_id] = copy
        self.commit(change)
        self.selection = ("instance", duplicate_id)
        return duplicate_id

    def independent_copy(self, element_id: str, instance_id: str | None = None, screen_id: str | None = None) -> tuple[str, str | None]:
        copy_id = new_id()
        placement_id = new_id() if instance_id else None
        def change(doc):
            original = doc.elements[element_id]
            copied = deepcopy(original)
            copied.id = copy_id
            copied.name += " 副本"
            doc.elements[copy_id] = copied
            if instance_id:
                screen = doc.screens[screen_id or doc.active_screen_id]
                source = screen.instances[instance_id]
                if source.element_id != element_id:
                    raise ValueError("selected placement does not reference element")
                placed = deepcopy(source)
                placed.id, placed.element_id, placed.group_id = placement_id, copy_id, None
                screen.instances[placement_id] = placed
        self.commit(change)
        self.selection = ("instance", placement_id) if placement_id else ("library", copy_id)
        return copy_id, placement_id

    def reference_count(self, element_id: str) -> int:
        if element_id not in self._document.elements:
            raise KeyError(element_id)
        return sum(item.element_id == element_id for screen in self._document.screens.values() for item in screen.instances.values())

    def delete_element(self, element_id: str, *, expected_references: int | None = None) -> bool:
        count = self.reference_count(element_id)
        if count and count != expected_references:
            raise ValueError("confirm the current number of affected placements")
        def change(doc):
            del doc.elements[element_id]
            for screen in doc.screens.values():
                removed = {iid for iid, item in screen.instances.items() if item.element_id == element_id}
                for iid in removed:
                    del screen.instances[iid]
                for gid, members in list(screen.groups.items()):
                    remaining = tuple(iid for iid in members if iid not in removed)
                    if not remaining:
                        del screen.groups[gid]
                    else:
                        screen.groups[gid] = remaining
                for item in screen.instances.values():
                    if item.group_id not in screen.groups:
                        item.group_id = None
        result = self.commit(change)
        if self.selection:
            scope, target = self.selection
            active = self._document.screens[self._document.active_screen_id]
            if (scope == "library" and target not in self._document.elements or
                    scope == "instance" and target not in active.instances):
                self.selection = None
        return result

    def select(self, scope: str | None, target_id: str | None = None):
        if scope is None:
            selected = None
        elif scope == "library" and target_id in self._document.elements:
            selected = (scope, target_id)
        elif scope == "instance" and target_id in self._document.screens[self._document.active_screen_id].instances:
            selected = (scope, target_id)
        else:
            raise ValueError("selection target does not exist")
        if selected != self.selection:
            self.selection = selected
            self._clear_results()

    def undo(self) -> bool:
        if not self._undo:
            return False
        self._redo.append(self._document)
        self._document = self._undo.pop()
        self.selection = None
        self._invalidate()
        return True

    def redo(self) -> bool:
        if not self._redo:
            return False
        self._undo.append(self._document)
        self._document = self._redo.pop()
        self.selection = None
        self._invalidate()
        return True

    def mark_saved(self, snapshot: ProjectDocument):
        """Call only after a successful stage-08 write of exactly this snapshot."""
        validate_document(snapshot)
        if snapshot.id != self._document.id:
            raise ValueError("save snapshot belongs to another document")
        self._saved = deepcopy(snapshot)

    def replace_document(self, document: ProjectDocument, *, mark_saved=True):
        candidate = deepcopy(document)
        validate_document(candidate)
        self._document = candidate
        self._saved = deepcopy(candidate) if mark_saved else ProjectDocument()
        self._used_ids = self._ids(candidate)
        self._undo.clear()
        self._redo.clear()
        self.selection = None
        self.draft = None
        self.session_id = uuid4().hex
        self._invalidate()

    def begin_text_edit(self, element_id: str) -> TextDraft:
        if self.draft is not None:
            if self.draft.target_id != element_id:
                raise ValueError("resolve the current draft before editing another element")
            return self.draft
        element = self._document.elements[element_id]
        if element.kind != "text":
            raise ValueError("text editing requires a text element")
        self.draft = TextDraft(self.session_id, element_id, deepcopy(element), [element.text])
        return self.draft

    def discard_draft(self):
        self.draft = None

    def apply_draft(self, *, confirmed_removed: set[str] | None = None) -> bool:
        draft = self.draft
        if draft is None or draft.session_id != self.session_id:
            raise ValueError("no current text draft")
        removed = (set(draft.original.glyph_settings) | set(draft.original.glyph_overrides)) - set(draft.text)
        if removed - (confirmed_removed or set()):
            raise ValueError("confirm removal of settings and hand-edited pixels")
        status = check_source(draft.original.source)
        if status.state != "valid":
            raise ValueError(f"text font dependency is {status.state}: {status.detail}")
        def change(doc):
            current = doc.elements[draft.target_id]
            if current != draft.original:
                raise ValueError("shared element changed since draft began")
            current.text = draft.text
            for char in removed:
                current.glyph_settings.pop(char, None)
                current.glyph_overrides.pop(char, None)
        committed = self.commit(change)
        self.draft = None
        return committed

    def history_action(self, *, redo: bool = False, focus: str = "document", decision: str = "continue") -> str:
        if focus == "input":
            return "input"  # Let the focused Qt editor consume its own Ctrl+Z/Y.
        if focus == "draft" and self.draft is not None:
            return "draft" if (self.draft.redo() if redo else self.draft.undo()) else "none"
        if self.draft is not None and self.draft.changed:
            if decision == "continue":
                return "blocked"
            if decision == "apply":
                self.apply_draft()  # An error leaves draft and document intact.
            elif decision == "discard":
                self.discard_draft()
            else:
                raise ValueError("unknown draft decision")
        return "document" if (self.redo() if redo else self.undo()) else "none"

    def _dependency(self, target_id: str) -> tuple[str, bool]:
        doc = self._document
        if target_id in doc.elements:
            element = doc.elements[target_id]
            status = check_source(element.source)
            value = (element, status)
            valid = status.state == "valid"
        elif target_id in doc.screens:
            screen = doc.screens[target_id]
            elements = tuple((iid, doc.elements[item.element_id], check_source(doc.elements[item.element_id].source))
                             for iid, item in sorted(screen.instances.items()))
            value = (screen, elements, doc.export_settings)
            valid = bool(elements) and all(source.state == "valid" for _, _, source in elements)
        else:
            raise KeyError(target_id)
        return hashlib.sha256(repr(value).encode("utf-8")).hexdigest(), valid

    def request(self, target_id: str) -> RequestToken:
        fingerprint, _ = self._dependency(target_id)
        self._next_request += 1
        token = RequestToken(self.session_id, target_id, self._next_request, self.revision, fingerprint)
        self._requests[target_id] = token
        self._results.pop(target_id, None)
        self._result_fingerprints.pop(target_id, None)
        self._errors.pop(target_id, None)
        return token

    def cancel(self, token: RequestToken):
        if self._requests.get(token.target_id) == token:
            self._requests.pop(token.target_id)

    def publish(self, token: RequestToken, result: object = None, error: str | None = None) -> bool:
        if (token.session_id != self.session_id or token.revision != self.revision or
                self._requests.get(token.target_id) != token):
            return False
        try:
            fingerprint, valid = self._dependency(token.target_id)
        except KeyError:
            return False
        if fingerprint != token.fingerprint or not valid:
            self._requests.pop(token.target_id, None)
            self._results.pop(token.target_id, None)
            self._result_fingerprints.pop(token.target_id, None)
            return False
        self._requests.pop(token.target_id, None)
        if error is not None:
            self._errors[token.target_id] = error
            return True
        self._results[token.target_id] = deepcopy(result)
        self._result_fingerprints[token.target_id] = fingerprint
        return True

    def current_result(self, target_id: str):
        result = self._results.get(target_id)
        if result is None:
            return None
        fingerprint, valid = self._dependency(target_id)
        token = self._result_fingerprints.get(target_id)
        return deepcopy(result) if valid and token == fingerprint else None
