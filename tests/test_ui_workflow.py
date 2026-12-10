from copy import deepcopy
from pathlib import Path
import time

import pytest
from PIL import Image
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMessageBox

from test_ui import app, empty_window, window, settle
from fontstudio.core.engine import file_hash
from fontstudio.core.model import Resource, Issue


def _glyph_row(window, key):
    return next(row for row in range(window.glyphs.count())
                if window.glyphs.item(row).data(Qt.ItemDataRole.UserRole) == key)


def test_selecting_layout_node_does_not_change_object_glyph_or_tab(window, app):
    second = deepcopy(window.active_resource())
    second.id = 'second-font'
    second.name = '第二字体'
    window.project.resources.append(second)
    second_built = deepcopy(window.active_built())
    second_built.resource = deepcopy(second)
    window.result.resources.append(second_built)
    key = window.active_glyph().key
    first_node = window._new_layout_node(window.project.resources[0].id, key, 0, 0)
    second_node = window._new_layout_node(second.id, key, 20, 0)
    window.project.screen_items = [first_node, second_node]
    window.project.screen_layout_enabled = True
    window.refresh_resources()
    window.refresh_outputs()
    history = deepcopy(window._layout_undo)
    window.canvas_tabs.setCurrentIndex(2)
    object_id = window.active_resource().id
    glyph_key = window.active_glyph().key
    window.select_layout_node(second_node.id)
    app.processEvents()
    assert window.active_resource().id == object_id
    assert window.active_glyph().key == glyph_key
    assert window.canvas_tabs.currentIndex() == 2
    assert window.selected_layout_instance_id == second_node.id
    assert window.project.screen_items == [first_node, second_node]
    assert window._layout_undo == history


def test_selecting_image_layout_node_only_selects_instance(window, app, tmp_path):
    image_path = tmp_path / 'icon.png'
    image = Image.new('L', (16, 16), 255)
    for y in range(4, 12):
        for x in range(4, 12):
            image.putpixel((x, y), 0)
    image.save(image_path)
    image_resource = Resource(id='image-icon', name='图标', kind='image',
                              image_path=str(image_path), image_hash=file_hash(image_path),
                              width=16, height=16, threshold=128)
    window.project.resources.append(image_resource)
    window.install_project()
    settle(app, window)
    node = window._new_layout_node(image_resource.id, image_resource.id, 5, 7)
    window.project.screen_items = [node]
    window.project.screen_layout_enabled = True
    window.refresh_outputs()
    window.canvas_tabs.setCurrentIndex(2)
    object_id = window.active_resource().id
    window.select_layout_node(node.id)
    app.processEvents()
    assert window.active_resource().id == object_id
    assert window.canvas_tabs.currentIndex() == 2
    assert window.selected_layout_instance_id == node.id
    assert window.project.screen_items == [node]


def test_task_finishing_with_build_errors_restores_safe_controls(window, app):
    failed_result = deepcopy(window.result)
    failed_result.issues.append(Issue('error', 'synthetic_build_error', 'simulated build issue'))
    window.run_job(lambda cancel: failed_result, window.generated, '模拟生成并带检查问题')
    settle(app, window)
    assert window.job is None and window.body.isEnabled()
    assert window.resources.isEnabled() and window.generate_button.isEnabled()
    assert window.rfields['text'].isEnabled()
    # A non-manual conflict does not disable a valid pixel editor.
    assert window.canvas.isEnabled() and window.edit_controls.isEnabled()
    assert window.transform_controls.isEnabled()
    assert not window.screen.drop_enabled and not window.layout_canvas.drop_enabled

def test_task_failure_from_stale_state_keeps_correction_and_regeneration_available(window, app):
    window.rfields['pixel_size'].setValue(13)
    assert window.stale
    def fail(cancel):
        raise RuntimeError('simulated failure')
    window.run_job(fail, window.generated, '模拟任务失败')
    settle(app, window)
    assert window.job is None and window.body.isEnabled()
    assert window.resources.isEnabled() and window.generate_button.isEnabled()
    assert window.rfields['text'].isEnabled() and window.rfields['pixel_size'].isEnabled()
    assert not window.canvas.isEnabled()
    assert window.stale
    assert not window.screen.drop_enabled and not window.layout_canvas.drop_enabled


def test_image_resource_is_created_inside_current_project_and_uses_visible_effect_settings(window, app, tmp_path, monkeypatch):
    image_path = tmp_path / 'same-project.png'
    Image.new('RGB', (12, 10), (0, 0, 0)).save(image_path)
    monkeypatch.setattr(type(window), 'choose_image', lambda self: None)
    existing_ids = {resource.id for resource in window.project.resources}
    window.add_resource('image')
    image_resource = window.active_resource()
    image_resource.image_path = str(image_path)
    image_resource.image_hash = file_hash(image_path)
    window.load_fields()
    window.mark_changed()
    window.generate()
    settle(app, window)
    assert {resource.id for resource in window.project.resources} > existing_ids
    assert len(window.project.resources) == 2
    assert window.active_built().resource.kind == 'image'
    assert window.image_group.isVisible() and window.image_details.isVisible()
    assert not window.font_group.isVisible() and not window.font_details.isVisible()
    assert window.rfields['threshold'].isVisible() and window.rfields['weight'].isVisible()
    assert window.active_glyph().pixels
    window.resources.setCurrentRow(0)
    app.processEvents()
    assert window.active_resource().kind == 'text'
    assert window.font_details.isVisible() and not window.image_details.isVisible()
    assert window.rfields['baseline'].isVisible()


def test_image_layout_insert_uses_one_mode_refresh_and_valid_reference(window, app, tmp_path, monkeypatch):
    from fontstudio.core import screen_layout

    window.switch_screen_profile(512, 512)
    image_path = tmp_path / 'layout-icon.png'
    Image.new('L', (512, 512), 0).save(image_path)
    image_resource = Resource(id='layout-image', name='布局图片', kind='image',
                              image_path=str(image_path), image_hash=file_hash(image_path),
                              width=512, height=512)
    window.project.resources.append(image_resource)
    window.install_project()
    settle(app, window)
    window.resources.setCurrentRow(1)

    calls = []
    screen_compose = screen_layout.compose_layout
    original_refresh = window.refresh_outputs

    def refresh_once():
        calls.append('outputs')
        original_refresh()

    monkeypatch.setattr(screen_layout, 'compose_layout', lambda *a, **k: (calls.append('scene'), screen_compose(*a, **k))[1])
    monkeypatch.setattr(window, 'refresh_outputs', refresh_once)
    assert window.add_layout_glyph() is None
    assert len(window.project.screen_items) == 1
    assert window.project.screen_items[0]['resource_id'] == image_resource.id
    assert window.project.screen_items[0]['key'] == image_resource.id
    assert window.project.screen_layout_enabled and window.preview_target.currentIndex() == 2
    assert calls.count('scene') == 1 and calls.count('outputs') == 1


def test_project_switch_invalidates_and_cancels_old_task_callback(window, app):
    import threading

    started = threading.Event()
    stale_errors = []

    def slow_task(cancel):
        started.set()
        while not cancel():
            time.sleep(0.002)
        raise InterruptedError('old project task cancelled')

    window.run_job(slow_task, lambda result: pytest.fail('stale success callback applied'),
                   'old project task')
    deadline = time.monotonic() + 5
    while not started.is_set() and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.002)
    assert started.is_set()
    original_error = window.error
    window.error = lambda message: stale_errors.append(message)
    project = deepcopy(window.project)
    project.name = '新项目'
    project.resources[0].id = 'new-project-resource'
    window.project = project
    window.install_project()
    settle(app, window)
    assert window.project.name == '新项目'
    assert window.active_resource().id == 'new-project-resource'
    assert window.result is not None and window.job is None
    assert not stale_errors
    window.error = original_error


def test_image_creator_in_default_project_builds_and_exports(empty_window, app, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QFileDialog
    image_path = tmp_path / 'first-image.png'
    Image.new('RGB', (32, 24), 'black').save(image_path)
    empty_window.creator_image_path.setText(str(image_path))
    empty_window.add_image_object()
    empty_window.generate()
    settle(app, empty_window)
    assert not empty_window.result.errors
    assert not empty_window.result.resources[0].glyphs
    assert empty_window.active_built().glyphs
    output = tmp_path / 'output'
    monkeypatch.setattr(QFileDialog, 'getExistingDirectory', lambda *a, **kw: str(output))
    empty_window.export()
    settle(app, empty_window)
    assert not empty_window.test_messages
    assert (output / (empty_window.project.symbol + '.bin')).is_file(), empty_window.notice.text()
