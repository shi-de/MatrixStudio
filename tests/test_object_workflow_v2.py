from copy import deepcopy
from dataclasses import asdict
import json

from PIL import Image
from PySide6.QtCore import Qt, QPointF
from PySide6.QtGui import QDragEnterEvent, QDropEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QMessageBox

from test_ui import app, empty_window, settle, window
from fontstudio.core.engine import build_project, default_font, file_hash
from fontstudio.core.model import ObjectDefinition, Project
from fontstudio.exporters.page_arrays import render_page_arrays
from fontstudio.project.storage import load_project, save_project
from fontstudio.ui.glyph_list import OBJECT_MIME


class LocalDrop(QDropEvent):
    def source(self):
        return self.local_source


class LocalEnter(QDragEnterEvent):
    def source(self):
        return self.local_source


def test_creator_draft_is_independent_and_single_click_only_selects(window, app):
    original = deepcopy(window.active_resource())
    instance_count = len(window.project.layout_instances)
    tab = window.canvas_tabs.currentIndex()
    mode = window.tool_mode

    window.creator_text.setPlainText('矿山安全')
    window.creator_fields['width'].setValue(24)
    window.creator_fields['threshold'].setValue(91)
    app.processEvents()
    assert window.active_resource() == original
    assert not window.has_unapplied_properties

    window.add_text_object()
    created = window.active_resource()
    assert isinstance(created, ObjectDefinition)
    assert created.text == '矿山安全'
    assert (created.width, created.threshold) == (24, 91)
    assert window.creator_text.toPlainText() == ''
    assert window.resources.count() == 2

    first = window.resources.item(0)
    QTest.mouseClick(window.resources.viewport(), Qt.MouseButton.LeftButton,
                     pos=window.resources.visualItemRect(first).center())
    app.processEvents()
    assert window.selected_object_id == original.id
    assert len(window.project.layout_instances) == instance_count
    assert window.canvas_tabs.currentIndex() == tab
    assert window.tool_mode == mode == 'select'


def test_image_creator_clears_pending_file_and_uses_own_settings(empty_window, app, tmp_path):
    source = tmp_path / 'creator.png'
    Image.new('L', (9, 7), 0).save(source)
    before = deepcopy(empty_window.active_resource())
    empty_window.creator_image_path.setText(str(source))
    empty_window.creator_fields['width'].setValue(11)
    empty_window.creator_fields['height'].setValue(13)
    empty_window.creator_fields['invert'].setChecked(True)
    assert empty_window.active_resource() == before

    empty_window.add_image_object()
    created = empty_window.active_resource()
    assert created.kind == 'image'
    assert created.image_path == str(source)
    assert (created.width, created.height, created.invert) == (11, 13, True)
    assert empty_window.creator_image_path.text() == ''
    assert empty_window.resources.count() == 2


def test_object_properties_and_layout_instances_are_isolated(window, app):
    window.creator_text.setPlainText('对象B')
    window.add_text_object()
    settle(app, window)
    object_b = window.active_resource()
    object_a = window.project.objects[0]
    original_b = deepcopy(object_b)

    window.resources.setCurrentRow(0)
    before_load = deepcopy(window.project.objects)
    window.load_fields()
    assert window.project.objects == before_load
    window.rfields['threshold'].setValue(77)
    assert window.sync_fields()
    assert window.project.objects[0].threshold == 77
    assert window.project.objects[1] == original_b

    window.generate()
    settle(app, window)
    source_before = deepcopy(window.active_resource())
    window.add_layout_glyph()
    window.add_layout_glyph()
    assert len(window.project.layout_instances) == 2
    assert len({item.id for item in window.project.layout_instances}) == 2
    assert {item.object_id for item in window.project.layout_instances} == {source_before.id}
    window.layout_x.setValue(19)
    window.layout_y.setValue(-3)
    assert window.active_resource() == source_before

    window.duplicate_layout_node()
    duplicated = deepcopy(window.project.layout_instances[-1])
    assert duplicated.object_id == source_before.id
    assert duplicated.id not in {item.id for item in window.project.layout_instances[:-1]}
    window.delete_layout_node()
    assert duplicated not in window.project.layout_instances
    window.undo_layout()
    assert duplicated in window.project.layout_instances
    window.redo_layout()
    assert duplicated not in window.project.layout_instances


def test_referenced_object_delete_requires_confirmation(window, app, monkeypatch):
    window.add_layout_glyph()
    object_id = window.active_resource().id
    instance_id = window.project.layout_instances[0].id
    prompts = []

    def cancel(*args, **kwargs):
        prompts.append(args[2])
        return QMessageBox.StandardButton.Cancel

    monkeypatch.setattr(QMessageBox, 'question', cancel)
    window.delete_resource()
    assert object_id in {item.id for item in window.project.objects}
    assert instance_id in {item.id for item in window.project.layout_instances}
    assert '1 个布局实例引用' in prompts[-1]

    monkeypatch.setattr(QMessageBox, 'question', lambda *a, **k: QMessageBox.StandardButton.Yes)
    window.delete_resource()
    assert object_id not in {item.id for item in window.project.objects}
    assert instance_id not in {item.id for item in window.project.layout_instances}


def test_object_drag_creates_exactly_once_on_drop_and_escape_cancels_drag(window, app):
    window.preview_target.setCurrentIndex(2)
    canvas = window.layout_canvas
    app.processEvents()
    mime = window.resources.mimeData([window.resources.currentItem()])
    assert mime.hasFormat(OBJECT_MIME)
    _, _, zoom, left, top = canvas.geometry_values()
    point = QPointF(left + 5 * zoom, top + 7 * zoom)
    enter = LocalEnter(point.toPoint(), Qt.DropAction.CopyAction, mime,
                       Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    enter.local_source = window.resources
    before = len(window.project.layout_instances)
    canvas.dragEnterEvent(enter)
    assert enter.isAccepted()
    assert len(window.project.layout_instances) == before

    event = LocalDrop(point, Qt.DropAction.CopyAction, mime,
                      Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    event.local_source = window.resources
    canvas.dropEvent(event)
    assert event.isAccepted()
    assert len(window.project.layout_instances) == before + 1
    item = window.project.layout_instances[-1]
    authored = (item.x, item.y)

    canvas._drag = (item.id, 0, 0, item.x, item.y, 0)
    window.move_layout_node(item.id, item.x + 9, item.y + 4)
    QTest.keyClick(canvas, Qt.Key.Key_Escape)
    assert (item.x, item.y) == authored
    assert canvas._drag is None
    assert window.tool_mode == 'select'


def _add_small_image_object(window, app, tmp_path):
    source = tmp_path / 'profile.png'
    Image.new('L', (8, 8), 0).save(source)
    window.creator_image_path.setText(str(source))
    window.creator_fields['width'].setValue(8)
    window.creator_fields['height'].setValue(8)
    window.add_image_object()
    window.generate()
    settle(app, window)
    window.insert_layout_object(window.active_resource().id, (125, 30))
    return window.project.layout_instances[-1]


def test_screen_profile_switch_cancel_keep_and_move_inside(window, app, tmp_path, monkeypatch):
    item = _add_small_image_object(window, app, tmp_path)
    original = (item.x, item.y)

    monkeypatch.setattr(QMessageBox, 'question', lambda *a, **k: QMessageBox.StandardButton.Cancel)
    assert not window.switch_screen_profile(128, 32)
    assert (window.project.screen_width, window.project.screen_height) == (128, 64)
    assert (item.x, item.y) == original

    monkeypatch.setattr(QMessageBox, 'question', lambda *a, **k: QMessageBox.StandardButton.Yes)
    assert window.switch_screen_profile(128, 32)
    assert window.project.screen_profile.profile_id == 'oled-mono-128x32'
    assert (item.x, item.y) == original

    assert window.switch_screen_profile(128, 64)
    item.x, item.y = original
    monkeypatch.setattr(QMessageBox, 'question', lambda *a, **k: QMessageBox.StandardButton.No)
    assert window.switch_screen_profile(128, 32)
    assert (item.x, item.y) == (120, 24)
    assert window.project.screen_profile.profile_id == 'oled-mono-128x32'


def test_source_status_distinguishes_changed_and_missing(tmp_path):
    source = tmp_path / 'source.png'
    Image.new('L', (2, 2), 0).save(source)
    resource = ObjectDefinition(id='image', kind='image', image_path=str(source),
                                image_hash=file_hash(source), width=2, height=2)
    path = tmp_path / 'status.fontproj'
    save_project(Project(objects=[resource]), path)
    Image.new('L', (2, 2), 255).save(source)
    assert load_project(path).objects[0].source_status == 'changed'
    source.unlink()
    assert load_project(path).objects[0].source_status == 'missing'


def test_v1_migration_preserves_pixels_coordinates_and_page_export(tmp_path):
    font = default_font()
    resource = ObjectDefinition(id='legacy', kind='text', text='A', font_path=font,
                                font_hash=file_hash(font), width=8, height=8,
                                pixel_size=7, baseline=7)
    pixels = [[int(x == y or x + y == 7) for x in range(8)] for y in range(8)]
    resource.overrides['A'] = {'signature': resource.signature('A'), 'pixels': pixels}
    legacy_resource = asdict(resource)
    legacy_resource.pop('generated_pixels')
    legacy_resource.pop('source_status')
    legacy_resource['kind'] = 'font'
    legacy = {
        'version': 1,
        'name': 'legacy',
        'resources': [legacy_resource],
        'screen_items': [{'id': 'old-node', 'resource_id': 'legacy', 'key': 'A',
                          'x': 3, 'y': 4, 'z_order': 0, 'visible': True}],
        'screen_width': 16,
        'screen_height': 16,
        'screen_layout_enabled': True,
        'symbol': 'legacy_assets',
    }
    path = tmp_path / 'legacy.fontproj'
    path.write_text(json.dumps(legacy), encoding='utf-8')

    migrated = load_project(path)
    result = build_project(migrated)
    assert migrated.version == 1
    assert isinstance(migrated.objects[0], ObjectDefinition)
    assert result.resources[0].glyphs[0].pixels == pixels
    assert (migrated.layout_instances[0].x, migrated.layout_instances[0].y) == (3, 4)
    before = render_page_arrays(migrated, result, 'page')

    save_project(migrated, path)
    reopened = load_project(path)
    reopened_result = build_project(reopened)
    assert reopened.version == 2
    assert reopened_result.resources[0].glyphs[0].pixels == pixels
    assert (reopened.layout_instances[0].x, reopened.layout_instances[0].y) == (3, 4)
    assert render_page_arrays(reopened, reopened_result, 'page') == before
