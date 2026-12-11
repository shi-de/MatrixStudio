import io
import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image
import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

from fontstudio.v3 import DocumentSession, ImageParameters
from fontstudio.ui.v3_workbench import MemoryWorkbench


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def png():
    image = Image.new("RGBA", (3, 2), (0, 0, 0, 255))
    stream = io.BytesIO()
    image.save(stream, "PNG")
    return stream.getvalue()


def test_image_workbench_create_place_render_and_edit(tmp_path, app, monkeypatch):
    path = tmp_path / "icon.png"
    original = png()
    path.write_bytes(original)
    window = MemoryWorkbench(DocumentSession(), config_dir=tmp_path / "settings")
    window.show()
    app.processEvents()
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args, **kwargs: (str(path), ""))
    window.choose_image()
    assert window._image_element.source.original_bytes == original
    assert window._image_element.image_parameters.base_width == 3
    window.commit_image(library_only=False)
    doc = window.session.document
    assert len(doc.elements) == 1 and len(doc.screens[doc.active_screen_id].instances) == 1
    assert window.canvas.image_layouts
    element = next(iter(doc.elements.values()))
    window.session.select("library", element.id)
    window.refresh()
    assert window.image_pixels_button.isVisible()
    window.session.mark_saved(window.session.document)
    window.close()
    app.processEvents()



def test_import_draft_can_resize_before_commit_and_keep_aspect_ratio(tmp_path, app, monkeypatch):
    path = tmp_path / "icon.png"
    original = png()
    path.write_bytes(original)
    window = MemoryWorkbench(DocumentSession(), config_dir=tmp_path / "settings")
    window.show()
    app.processEvents()
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args, **kwargs: (str(path), ""))
    window.choose_image()
    assert window.image_size_controls.isVisible()
    assert window.image_base_width.value == 3 and window.image_base_height.value == 2
    window.image_base_width.setText("6")
    window.image_base_width.confirm()
    assert (window._image_element.image_parameters.base_width,
            window._image_element.image_parameters.base_height) == (6, 4)
    assert "基础点阵 6 × 4" in window.preview_note.text()
    window.image_keep_ratio.setChecked(False)
    window.image_base_width.setText("5")
    window.image_base_width.confirm()
    window.image_base_height.setText("3")
    window.image_base_height.confirm()
    assert (window._image_element.image_parameters.base_width,
            window._image_element.image_parameters.base_height) == (5, 3)
    assert "基础点阵 5 × 3" in window.preview_note.text()
    window.commit_image(library_only=True)
    element = next(iter(window.session.document.elements.values()))
    assert (element.image_parameters.base_width, element.image_parameters.base_height) == (5, 3)

    assert not window.image_size_controls.isVisible()
    window.session.mark_saved(window.session.document)
    window.close()
    app.processEvents()
def test_import_failure_keeps_existing_library_and_draft(tmp_path, app, monkeypatch):
    good = tmp_path / "good.png"
    bad = tmp_path / "bad.png"
    good.write_bytes(png())
    bad.write_bytes(b"broken")
    window = MemoryWorkbench(DocumentSession(), config_dir=tmp_path / "settings")
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args, **kwargs: (str(good), ""))
    window.choose_image()
    window.commit_image(library_only=True)
    before = window.session.document
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args, **kwargs: (str(bad), ""))
    window.choose_image()
    assert window.session.document == before
    assert window._image_element is None
    window.session.mark_saved(window.session.document)
    window.close()
    app.processEvents()

def test_processing_dialog_edits_base_grid_on_candidate_only(app):
    from fontstudio.v3 import Element, ImageSource, Rect
    from fontstudio.v3.image import generate_image
    from fontstudio.ui.v3_image import ImageProcessingDialog
    image = Image.new("RGBA", (2, 1), (0, 0, 0, 255))
    stream = io.BytesIO()
    image.save(stream, "PNG")
    element = Element.image_element("dialog", ImageSource.from_bytes(stream.getvalue()),
                                    ImageParameters(base_width=2, base_height=1))
    session = DocumentSession()
    session.create(element, Rect(0, 0, 2, 1))
    dialog = ImageProcessingDialog(session, element.id)
    dialog.base_width.setText("3")
    dialog.base_height.setText("2")
    dialog._accept_candidate()
    assert dialog.result() == dialog.DialogCode.Accepted
    assert session.document.elements[element.id].image_parameters.base_width == 2
    dialog.edit.apply(dialog.decision)
    updated = session.document.elements[element.id]
    assert updated.image_parameters.base_width == 3
    assert generate_image(updated).width == 3


def test_import_processing_candidate_live_preview_ratio_cancel_and_apply(app):
    from fontstudio.v3 import Element, ImageSource
    from fontstudio.ui.v3_image import ImageDraftProcessingDialog
    source = ImageSource.from_bytes(png())
    element = Element.image_element("draft", source, ImageParameters(base_width=3, base_height=2))
    original = element.image_parameters
    dialog = ImageDraftProcessingDialog(element)
    before = dialog.preview.pixels
    dialog.fields["threshold"].setValue(0)
    assert dialog.preview.pixels != before
    dialog.fields["base_width"].setValue(6)
    assert dialog.fields["base_height"].value() == 4
    dialog.crop.setText("bad")
    assert not dialog._valid
    dialog._apply()
    assert dialog.result() != dialog.DialogCode.Accepted
    assert element.image_parameters == original
    dialog.reject()
    assert element.image_parameters == original

    accepted = ImageDraftProcessingDialog(element)
    accepted.fields["threshold"].setValue(100)
    accepted.fields["base_width"].setValue(6)
    accepted._apply()
    assert accepted.result() == accepted.DialogCode.Accepted
    candidate = accepted.result_element()
    assert (candidate.image_parameters.base_width, candidate.image_parameters.base_height) == (6, 4)
    assert candidate.image_parameters.threshold == 100
    assert element.image_parameters == original

def test_processing_sliders_sync_with_precise_values_without_committing(app):
    from fontstudio.v3 import Element, ImageSource
    from fontstudio.ui.v3_image import ImageDraftProcessingDialog, ImageProcessingDialog, ImagePixelDialog
    from fontstudio.v3.image import ImagePixelDraft
    element = Element.image_element("slider", ImageSource.from_bytes(png()),
                                    ImageParameters(base_width=3, base_height=2))
    session = DocumentSession()
    session.create(element)
    shared = ImageProcessingDialog(session, element.id)
    shared.threshold_slider.setValue(80)
    shared.extra_sliders["smoothing"].setValue(7)
    assert shared.threshold.value() == 80
    assert shared.extra["smoothing"].value() == .35
    shared.extra["weight"].setValue(-12)
    assert shared.extra_sliders["weight"].value() == -12
    assert session.document.elements[element.id].image_parameters == element.image_parameters
    shared.reject()
    draft = ImageDraftProcessingDialog(element)
    draft.sliders["threshold"].setValue(55)
    draft.sliders["smoothing"].setValue(9)
    assert draft.fields["threshold"].value() == 55
    assert draft.fields["smoothing"].value() == .45
    draft.fields["weight"].setValue(-12)
    assert draft.sliders["weight"].value() == -12
    assert draft._valid
    assert element.image_parameters.threshold != 55
    draft.reject()
    pixels = ImagePixelDialog(ImagePixelDraft(session, element.id))
    assert pixels.width() >= 480 and pixels.height() >= 380
    pixels.reject()


def test_image_pixel_editor_has_shared_icon_tools_and_stroke_history(app):
    from PySide6.QtCore import QPoint
    from fontstudio.v3 import Element, ImageSource
    from fontstudio.v3.image import ImagePixelDraft
    from fontstudio.ui.v3_image import ImagePixelDialog, ImageProcessingDialog
    session = DocumentSession()
    element = Element.image_element("tools", ImageSource.from_bytes(png()),
                                    ImageParameters(base_width=3, base_height=2))
    session.create(element)
    dialog = ImagePixelDialog(ImagePixelDraft(session, element.id))
    dialog.show()
    app.processEvents()
    assert {"brush", "eraser", "select", "pan", "line", "rectangle", "fill"} <= set(dialog.tool_panel.buttons)
    assert all(not button.icon().isNull() and button.toolTip() for button in dialog.tool_panel.buttons.values())
    assert dialog.editor_body.sidebar.tabText(0) == "像素工具"
    dialog.canvas.resize(520, 420)
    app.processEvents()
    QTest.mouseClick(dialog.tool_panel.buttons["line"], Qt.MouseButton.LeftButton)
    assert dialog.tool_panel.buttons["line"].isChecked()
    _, _, zoom, left, top = dialog.canvas.geometry_values()
    start = QPoint(round(left + .5 * zoom), round(top + .5 * zoom))
    end = QPoint(round(left + 2.5 * zoom), round(top + 1.5 * zoom))
    QTest.mousePress(dialog.canvas, Qt.MouseButton.RightButton, pos=start)
    QTest.mouseMove(dialog.canvas, end)
    QTest.mouseRelease(dialog.canvas, Qt.MouseButton.RightButton, pos=end)
    assert dialog.pixel_draft.changed and dialog.pixel_draft.can_undo
    dialog.pixel_history(False)
    assert not dialog.pixel_draft.changed
    dialog.reject()
    shared = ImageProcessingDialog(session, element.id)
    assert shared.editor_body.sidebar.tabText(0) == "参数调节"
    assert shared.editor_body.sidebar.tabText(1) == "像素工具"
    assert shared.editor_body.sidebar.isTabEnabled(1)
    shared.reject()


def test_shared_image_editor_pixel_apply_cancel_and_parameter_guard(app):
    from fontstudio.v3 import Element, ImageSource
    from fontstudio.ui.v3_image import ImageProcessingDialog
    element = Element.image_element("shared", ImageSource.from_bytes(png()),
                                    ImageParameters(base_width=3, base_height=2))
    session = DocumentSession()
    session.create(element)
    original = session.document
    dialog = ImageProcessingDialog(session, element.id)
    assert dialog.canvas.allowed
    dialog.mode.setCurrentIndex(1)
    dialog.canvas.set_pixels([[0] * 3 for _ in range(2)])
    dialog._pixels_changed(dialog.canvas.pixels)
    assert dialog.pixel_draft.changed and session.document == original
    dialog.threshold_slider.setValue(70)
    assert dialog._valid and dialog.pixel_draft.changed and dialog.canvas.allowed
    dialog._accept_candidate()
    assert dialog.result() == dialog.DialogCode.Accepted
    assert session.document == original
    dialog.apply_changes()
    assert session.document.elements[element.id].image_override is not None
    assert session.revision == 2  # Element creation plus one pixel command.

    current = session.document
    cancelled = ImageProcessingDialog(session, element.id)
    cancelled.threshold_slider.setValue(25)
    assert cancelled.canvas.allowed
    cancelled.reject()
    assert session.document == current
    params = ImageProcessingDialog(session, element.id)
    params.threshold_slider.setValue(25)
    assert params.canvas.allowed
    params.reject()
    assert session.document == current


def test_editor_shell_keeps_tools_and_preview_in_distinct_columns(app):
    from fontstudio.v3 import Element, ImageSource
    from fontstudio.ui.v3_image import ImageProcessingDialog
    session = DocumentSession()
    element = Element.image_element("geometry", ImageSource.from_bytes(png()),
                                    ImageParameters(base_width=3, base_height=2))
    session.create(element)
    dialog = ImageProcessingDialog(session, element.id)
    dialog.resize(850, 560)
    dialog.show(); app.processEvents()
    body = dialog.editor_body
    assert body.sidebar.isVisible() and body.preview.isVisible()
    assert body.sidebar.geometry().right() < body.preview.geometry().left()
    assert body.preview.width() >= 250
    body.sidebar.setCurrentIndex(1)
    app.processEvents()
    assert dialog.tool_panel.buttons["brush"].isVisible()
    assert dialog.canvas.isVisible()
    dialog.reject()


def test_reopen_image_override_keeps_existing_pixels_when_editing_one_cell(app):
    from fontstudio.v3 import Element, ImageSource
    from fontstudio.ui.v3_image import ImageProcessingDialog
    session = DocumentSession()
    element = Element.image_element("override", ImageSource.from_bytes(png()),
                                    ImageParameters(base_width=3, base_height=2))
    session.create(element)
    first = ImageProcessingDialog(session, element.id)
    first.canvas.set_pixels([[0] * 3 for _ in range(2)])
    first._pixels_changed(first.canvas.pixels)
    first._accept_candidate()
    first.apply_changes()
    reopened = ImageProcessingDialog(session, element.id)
    assert reopened.canvas.pixels == [[0] * 3 for _ in range(2)]
    reopened.commit_on_accept = True
    reopened.canvas.set_pixels([[1, 0, 0], [0, 0, 0]])
    reopened._pixels_changed(reopened.canvas.pixels)
    reopened._accept_candidate()
    assert reopened.result() == reopened.DialogCode.Accepted
    assert session.document.elements[element.id].image_override.pixels == ((1, 0, 0), (0, 0, 0))


def test_image_commit_failure_keeps_window_and_candidate_for_retry(app, monkeypatch):
    from fontstudio.v3 import Element, ImageSource
    from fontstudio.ui.v3_image import ImageProcessingDialog
    session = DocumentSession()
    element = Element.image_element("retry", ImageSource.from_bytes(png()),
                                    ImageParameters(base_width=3, base_height=2))
    session.create(element)
    dialog = ImageProcessingDialog(session, element.id)
    dialog.commit_on_accept = True
    dialog.threshold_slider.setValue(70)
    before = session.document
    real_apply = dialog.apply_changes
    monkeypatch.setattr(dialog, "apply_changes", lambda: (_ for _ in ()).throw(ValueError("simulate stale session")))
    dialog._accept_candidate()
    assert dialog.result() != dialog.DialogCode.Accepted
    assert "simulate stale session" in dialog.note.text()
    assert session.document == before and not dialog.edit.closed
    monkeypatch.setattr(dialog, "apply_changes", real_apply)
    dialog._accept_candidate()
    assert dialog.result() == dialog.DialogCode.Accepted
    assert session.document.elements[element.id].image_parameters.threshold == 70


def test_image_undo_cancels_only_unfinished_stroke(app):
    from fontstudio.v3 import Element, ImageSource
    from fontstudio.ui.v3_image import ImagePixelDialog
    from fontstudio.v3.image import ImagePixelDraft
    session = DocumentSession()
    element = Element.image_element("history", ImageSource.from_bytes(png()),
                                    ImageParameters(base_width=3, base_height=2))
    session.create(element)
    dialog = ImagePixelDialog(ImagePixelDraft(session, element.id))
    first = [[0, 1, 1], [1, 1, 1]]
    dialog.canvas.set_pixels(first)
    dialog._pixels_changed(first)
    assert dialog.pixel_draft.can_undo
    dialog.canvas._before = [list(row) for row in first]
    dialog.canvas.pixels[0][1] = 0
    dialog.canvas._drawing = True
    dialog.pixel_history(False)
    assert dialog.pixel_draft.can_undo and dialog.pixel_draft.pixels == tuple(tuple(row) for row in first)
    assert dialog.canvas.pixels == first
    dialog.reject()

def test_image_threshold_and_pixels_both_orders_roundtrip_single_undo(app, tmp_path):
    from fontstudio.v3 import Element, ImageSource
    from fontstudio.ui.v3_image import ImageProcessingDialog
    from fontstudio.v3.image import generate_image
    from fontstudio.v3.storage import save_project, load_project
    image = Image.new("RGB", (3, 1))
    for x, gray in enumerate((60, 140, 220)):
        image.putpixel((x, 0), (gray,) * 3)
    stream = io.BytesIO(); image.save(stream, "PNG")
    element = Element.image_element("gray", ImageSource.from_bytes(stream.getvalue()), ImageParameters(base_width=3, base_height=1))
    session = DocumentSession(); session.create(element)
    before = session.document
    dialog = ImageProcessingDialog(session, element.id)
    dialog.threshold_slider.setValue(180)
    assert dialog.canvas.allowed and dialog.canvas.pixels == [[1, 1, 0]]
    dialog.canvas.set_pixels([[0, 1, 0]]); dialog._pixels_changed(dialog.canvas.pixels)
    dialog.threshold_slider.setValue(250)
    assert dialog.canvas.pixels == [[0, 1, 1]]
    dialog.threshold_slider.setValue(180)
    assert dialog.canvas.pixels == [[0, 1, 0]]
    dialog.commit_on_accept = True; dialog._accept_candidate()
    assert session.revision == 2
    assert generate_image(session.document.elements[element.id]).pixels == ((0, 1, 0),)
    path = tmp_path / "pixels.fontproj"; save_project(session.document, path)
    assert load_project(path) == session.document
    session.undo(); assert session.document == before


def test_restore_opening_image_parameters_retains_manual_pixels_and_cancel(app):
    from fontstudio.v3 import Element, ImageSource
    from fontstudio.ui.v3_image import ImageProcessingDialog
    element = Element.image_element("restore", ImageSource.from_bytes(png()),
                                    ImageParameters(base_width=3, base_height=2, threshold=170))
    session = DocumentSession(); session.create(element)
    before = session.document
    dialog = ImageProcessingDialog(session, element.id)
    assert dialog.restore_parameters.text() == "恢复打开时参数"
    assert not hasattr(dialog, "paint_selector")
    assert all(not c.inherit.isVisible() for c in dialog.parameter_controls.values())
    dialog.threshold.setValue(0)
    dialog.canvas.set_pixels([[1, 0, 0], [0, 0, 0]])
    dialog._pixels_changed(dialog.canvas.pixels)
    dialog.crop.setText("invalid")
    assert not dialog._valid and not dialog.canvas.allowed
    dialog.restore_parameters.click()
    assert dialog._valid and dialog.canvas.allowed
    assert dialog.edit.candidate.image_parameters == element.image_parameters
    assert dialog.threshold_slider.value() == 170
    assert dialog.canvas.pixels == [[1, 1, 1], [1, 1, 1]]
    assert dialog.pixel_draft.can_undo  # The explicitly set point still has history.
    assert session.document == before
    dialog.reject(); assert session.document == before


def test_restore_import_parameters_is_atomic_and_uses_opening_not_defaults(app):
    from fontstudio.v3 import Element, ImageSource
    from fontstudio.ui.v3_image import ImageDraftProcessingDialog
    element = Element.image_element("restore draft", ImageSource.from_bytes(png()),
                                    ImageParameters(base_width=3, base_height=2, threshold=170, smoothing=.55))
    dialog = ImageDraftProcessingDialog(element)
    dialog.fields["threshold"].setValue(12)
    dialog.fields["base_width"].setValue(6)
    dialog.flags["invert"].setChecked(True)
    dialog.crop.setText("bad")
    assert not dialog._valid
    dialog.restore_parameters.click()
    assert dialog._valid and dialog.candidate.image_parameters == element.image_parameters
    assert dialog.sliders["threshold"].value() == 170
    assert dialog.sliders["smoothing"].value() == 11
    dialog._apply()
    assert dialog.result_element() == element


def test_restoring_open_size_requires_resolution_of_resized_pixel_draft(app):
    from fontstudio.v3 import Element, ImageSource
    from fontstudio.ui.v3_image import ImageProcessingDialog
    element = Element.image_element("resize", ImageSource.from_bytes(png()),
                                    ImageParameters(base_width=3, base_height=2))
    session = DocumentSession(); session.create(element)
    before = session.document
    dialog = ImageProcessingDialog(session, element.id)
    matrix = [[0, 1, 1], [1, 1, 1]]
    dialog.canvas.set_pixels(matrix); dialog._pixels_changed(matrix)
    dialog.base_width.setText("4")
    assert not dialog._valid and not dialog.canvas.allowed
    assert dialog.canvas.pixels == matrix
    dialog.restore_parameters.click()
    assert dialog._valid and dialog.canvas.allowed and dialog.canvas.pixels == matrix
    dialog.commit_on_accept = True; dialog._accept_candidate()
    assert session.document.elements[element.id].image_override.pixels == tuple(map(tuple, matrix))
    session.undo(); assert session.document == before


def test_legacy_image_override_survives_open_restore_edit_and_apply(app):
    from dataclasses import replace
    from fontstudio.v3 import Element, ImageSource
    from fontstudio.v3.image import ImagePixelDraft
    from fontstudio.ui.v3_image import ImageProcessingDialog
    element = Element.image_element("legacy", ImageSource.from_bytes(png()),
                                    ImageParameters(base_width=3, base_height=2))
    session = DocumentSession(); session.create(element)
    draft = ImagePixelDraft(session, element.id)
    matrix = [[0, 0, 0], [0, 1, 0]]
    draft.set_pixels(matrix); draft.apply()
    def legacy(doc):
        old = doc.elements[element.id].image_override
        doc.elements[element.id].image_override = replace(old, base_pixels=None)
    session.commit(legacy)
    dialog = ImageProcessingDialog(session, element.id)
    assert dialog.canvas.pixels == matrix
    matrix[0][0] = 1
    dialog.canvas.set_pixels(matrix); dialog._pixels_changed(matrix)
    dialog.restore_parameters.click()
    assert dialog.canvas.pixels == matrix
    dialog.commit_on_accept = True; dialog._accept_candidate()
    assert session.document.elements[element.id].image_override.pixels == tuple(map(tuple, matrix))
