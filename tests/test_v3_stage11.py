"""Stage 11 cross-module static-core acceptance; no legacy user-work claims."""
import io
from dataclasses import replace

import pytest
from PIL import Image
from PySide6.QtWidgets import QApplication, QFileDialog

from fontstudio.core.engine import default_font, file_hash
from fontstudio.core.model import Layout
from fontstudio.core.packing import unpack
from fontstudio.ui.v3_workbench import MemoryWorkbench
from fontstudio.v3 import DocumentSession, Element, FontSource, ImageSource, ImageParameters, Rect
from fontstudio.v3.advanced import TextEdit
from fontstudio.v3.canvas import CanvasService
from fontstudio.v3.model import PixelOverride, override_signature
from fontstudio.v3.output import render_snapshot, render_files, export_snapshot, validate_snapshot
from fontstudio.v3.presets import capture_preset
from fontstudio.v3.storage import load_project, save_project, save_preset
from fontstudio.v3.text import RENDERER_VERSION, generate_text, layout_text
from test_v3_workbench import click, begin_creation, select_item, input_text, commit_number


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def _image():
    png = io.BytesIO()
    im = Image.new("RGBA", (3, 2), "white")
    im.putpixel((0, 0), (0, 0, 0, 255))
    im.putpixel((2, 1), (0, 0, 0, 255))
    im.save(png, "PNG")
    return Element.image_element("mixed", ImageSource.from_bytes(png.getvalue()),
                                 ImageParameters(base_width=3, base_height=2))


def test_a_blank_library_only_actual_bytes_clipboard_and_file(app, tmp_path, monkeypatch):
    font = default_font()
    assert font
    w = MemoryWorkbench(config_dir=tmp_path / "settings")
    w.resize(1024, 700)
    w.show()
    app.processEvents()
    try:
        assert not w.session.document.elements and not w._screen().instances
        assert w.project_path is None and not w.session.dirty
        begin_creation(w, app, FontSource(font, file_hash(font)), "AB")
        click(w.create_actions[1], app)
        assert len(w.session.document.elements) == 1 and not w._screen().instances
        w.tabs.setCurrentIndex(2)
        p = w.output_panel
        click(p.check_button, app)
        assert p.snapshot is not None, p.note.text()
        assert len(p.snapshot.records) == 2 and any(p.snapshot.records[0].data)
        expected = p.files[p.file_picker.currentText()]
        assert expected == p.code.toPlainText().encode("utf-8")
        click(p.copy, app)
        assert QApplication.clipboard().text().encode("utf-8") == expected
        monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *a, **k: str(tmp_path / "output"))
        click(p.export, app)
        assert (tmp_path / "output" / p.file_picker.currentText()).read_bytes() == expected
        assert w.project_path is None and w.session.dirty and not w._screen().instances
    finally:
        w.cancel_draft()
        w.session.mark_saved(w.session.document)
        w.close()
        app.processEvents()


def test_b_shared_text_override_cancel_undo_mixed_group_roundtrip_and_decoded_page(tmp_path):
    font = default_font()
    assert font
    session = DocumentSession()
    text = Element.text_element("ABAB", "shared", FontSource(font, file_hash(font)))
    first = session.create(text, Rect(0, 0, 64, 16))
    second = session.place(text.id, Rect(0, 20, 32, 32))
    session.edit_rect(second, Rect(0, 20, 16, 32))
    screen = session.document.screens[session.document.active_screen_id]
    assert screen.instances[first].rect.width == 64 and screen.instances[second].rect.width == 16
    before_edit = session.document
    draft = session.begin_text_edit(text.id)
    draft.input("ABA")
    assert session.document == before_edit
    session.discard_draft()
    assert session.document == before_edit
    edit = TextEdit(session, text.id)
    edit.candidate.text = "ABA"
    assert edit.apply()
    assert [len(layout_text(session.document.elements[text.id], screen.instances[i].rect).glyph_placements)
            for i in (first, second)] == [3, 3]
    glyph = generate_text(session.document.elements[text.id]).glyphs["A"]
    pixels = [list(row) for row in glyph.pixels]
    pixels[0][0] ^= 1
    signed = PixelOverride(tuple(map(tuple, pixels)), glyph.width, glyph.height,
                           override_signature(session.document.elements[text.id], RENDERER_VERSION, "A"))
    session.commit(lambda doc: doc.elements[text.id].glyph_overrides.update({"A": signed}))
    covered = session.document
    conflict = TextEdit(session, text.id)
    conflict.candidate.glyph_settings["A"] = {"weight": 30}
    assert [c.character for c in conflict.conflicts()] == ["A"]
    with pytest.raises(ValueError, match="override_conflict"):
        conflict.apply()
    assert session.document == covered
    conflict.cancel()
    assert session.undo() and not session.document.elements[text.id].glyph_overrides
    assert session.redo() and session.document == covered
    image = _image()
    picture = session.create(image, Rect(70, 0, 8, 8))
    canvas = CanvasService(session)
    group = canvas.group([second, picture])
    original = session.document
    assert canvas.move([second], 2, 0)
    assert session.undo() and session.document == original
    assert canvas.analyze_resize(64, 40).affected
    analysis = canvas.analyze_resize(64, 40)
    assert canvas.resize(analysis, "keep")
    assert session.document.screens[session.document.active_screen_id].groups[group] == (second, picture)
    preset_path = tmp_path / "font.preset.json"
    save_preset("bytes", "bytes", capture_preset(session.document, "bytes"), tmp_path, path=preset_path)
    assert session.dirty
    saved = tmp_path / "work.fontproj"
    save_project(session.document, saved)
    reopened = load_project(saved)
    assert reopened == session.document
    assert reopened.elements[text.id].glyph_overrides["A"] == signed
    page = render_snapshot(reopened, "page")
    parts = render_snapshot(reopened, "parts")
    assert page.screen_pixels == parts.screen_pixels
    layout = Layout(**capture_preset(reopened, "bytes"))
    screen = reopened.screens[reopened.active_screen_id]
    assert unpack(page.records[0].data, screen.width, screen.height, layout) == [list(row) for row in page.screen_pixels]
    reconstructed = [[0] * screen.width for _ in range(screen.height)]
    for record in parts.records:
        for y, row in enumerate(unpack(record.data, record.width, record.height, layout)):
            for x, bit in enumerate(row):
                px, py = record.origin[0] + x, record.origin[1] + y
                if 0 <= px < screen.width and 0 <= py < screen.height:
                    reconstructed[py][px] |= bit
    assert reconstructed == [list(row) for row in page.screen_pixels]


def test_cross_module_stale_source_and_export_failure_preserve_project_and_output(tmp_path):
    import shutil
    font = default_font()
    assert font
    local_font = tmp_path / "font.ttf"
    shutil.copyfile(font, local_font)
    session = DocumentSession()
    text = Element.text_element("AB", "font", FontSource(str(local_font), file_hash(local_font)))
    session.create(text)
    image = _image()
    session.create(image)
    snapshot = render_snapshot(session.document)
    files = render_files(snapshot)
    destination = tmp_path / "out"
    destination.mkdir()
    old = destination / next(iter(files))
    old.write_bytes(b"OLD OUTPUT")
    project = tmp_path / "work.fontproj"
    save_project(session.document, project)
    baseline = project.read_bytes()
    before = session.document
    session.commit(lambda d: setattr(d, "name", "new revision"))
    with pytest.raises(ValueError, match="stale"):
        export_snapshot(snapshot, destination, current_document=session.document)
    assert old.read_bytes() == b"OLD OUTPUT" and project.read_bytes() == baseline
    assert session.undo() and session.document == before
    local_font.write_bytes(b"changed font")
    with pytest.raises(ValueError, match="source"):
        validate_snapshot(snapshot, session.document)
    with pytest.raises(ValueError):
        render_snapshot(session.document)
    assert session.document == before and old.read_bytes() == b"OLD OUTPUT"
    assert project.read_bytes() == baseline and load_project(project) == before
    # Embedded image retains its own authority even after its original external source changes.
    image_only = render_snapshot(load_project(project), element_ids=[image.id])
    assert len(image_only.records) == 1 and image_only.records[0].kind == "image"
