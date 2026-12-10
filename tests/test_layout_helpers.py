"""Offscreen coverage for compact OLED placement helpers."""
from copy import deepcopy

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from test_ui import app, empty_window, window, settle
from fontstudio.core.screen_layout import automatic_items
from fontstudio.ui.layout_canvas import snap_coordinate


@pytest.mark.parametrize('value,step,expected', [
    (3, 0, 3), (3, 2, 4), (-3, 2, -2), (5, 4, 4), (7, 8, 8),
    (32767, 8, 32760), (-32768, 8, -32768), (99999, 0, 32767),
])
def test_snap_coordinate_bounds(value, step, expected):
    assert snap_coordinate(value, step) == expected


@pytest.mark.parametrize('operation', ['left', 'hcenter', 'right', 'top', 'vcenter', 'bottom', 'inside'])
def test_alignment_uses_glyph_box_and_one_undo(window, operation):
    assert window.insert_layout_glyph(window.active_resource().id, window.active_glyph().key)
    window.layout_x.setValue(-7)
    window.layout_y.setValue(59)
    before = deepcopy(window.project.screen_items)
    glyph = window.active_glyph()
    width, height = window.screen_w.value(), window.screen_h.value()
    expected = {
        'left': (0, 59), 'hcenter': ((width - glyph.width) // 2, 59),
        'right': (width - glyph.width, 59), 'top': (-7, 0),
        'vcenter': (-7, (height - glyph.height) // 2),
        'bottom': (-7, height - glyph.height), 'inside': (0, height - glyph.height),
    }[operation]
    count = len(window._layout_undo)
    window.align_layout_node(operation)
    node = window.project.screen_items[0]
    assert (node['x'], node['y']) == expected
    assert len(window._layout_undo) == count + 1
    assert f'{glyph.width}×{glyph.height}' in window.layout_selection_info.text()
    window.undo_layout()
    assert window.project.screen_items == before
    window.redo_layout()
    assert (window.project.screen_items[0]['x'], window.project.screen_items[0]['y']) == expected
    count = len(window._layout_undo)
    window.align_layout_node(operation)
    assert len(window._layout_undo) == count  # No-op alignment has no history entry.


def test_align_guards_missing_stale_and_no_selection(window):
    window.add_layout_glyph()
    window.select_layout_node('')
    before = deepcopy(window.project.screen_items)
    count = len(window._layout_undo)
    window.align_layout_node('right')
    assert window.project.screen_items == before
    assert not any(action.isEnabled() for action in window.layout_align_actions)
    window.select_layout_node(before[0]['id'])
    window.stale = True
    window.align_layout_node('right')
    assert '先生成' in window.test_messages[-1]
    assert window.project.screen_items == before
    window.stale = False
    window.project.screen_items[0]['key'] = '不存在的引用'
    window.refresh_outputs()
    missing = deepcopy(window.project.screen_items)
    assert '缺失' in window.layout_selection_info.text()
    assert not any(action.isEnabled() for action in window.layout_align_actions)
    window.align_layout_node('right')
    assert '引用缺失' in window.test_messages[-1]
    assert window.project.screen_items == missing
    assert len(window._layout_undo) == count


def test_bring_inside_rejects_oversize(window, monkeypatch):
    window.add_layout_glyph()
    window.layout_x.setValue(-3)
    before = deepcopy(window.project.screen_items)
    count = len(window._layout_undo)
    monkeypatch.setattr(window.screen_w, 'value', lambda: 1)
    window.align_layout_node('inside')
    assert window.project.screen_items == before
    assert len(window._layout_undo) == count
    assert '无法完全移入' in window.statusBar().currentMessage()


@pytest.mark.parametrize('canvas_name', ['layout_canvas', 'screen'])
def test_snap_drag_no_toggle_or_click_jump_and_exact_input(window, app, canvas_name):
    window.add_layout_glyph()
    window.layout_x.setValue(3)
    window.layout_y.setValue(5)
    before = deepcopy(window.project)
    window.dirty = False
    count = len(window._layout_undo)
    window.layout_grid.setChecked(True)
    window.layout_snap.setCurrentIndex(2)  # 4 pixels
    assert window.project == before and not window.dirty
    assert len(window._layout_undo) == count
    assert all(c.layout_grid and c.snap_step == 4 for c in (window.screen, window.layout_canvas))
    c = getattr(window, canvas_name)
    c.fit_to_view = False
    c.zoom = 2
    app.processEvents()
    _, _, zoom, left, top = c.geometry_values()
    start = QPoint(round(left + 6.5 * zoom), round(top + 8.5 * zoom))
    end = start + QPoint(round(6 * zoom), round(2 * zoom))
    QTest.mouseClick(c, Qt.MouseButton.LeftButton, pos=start)
    assert window.project == before
    assert len(window._layout_undo) == count
    QTest.mousePress(c, Qt.MouseButton.LeftButton, pos=start)
    QTest.mouseMove(c, end)
    QTest.mouseRelease(c, Qt.MouseButton.LeftButton, pos=end)
    node = window.project.screen_items[0]
    assert (node['x'], node['y']) == (8, 8)
    assert len(window._layout_undo) == count + 1
    window.undo_layout()
    assert window.project.screen_items == before.screen_items
    window.layout_x.setValue(7)
    window.layout_y.setValue(-3)
    assert (node := window.project.screen_items[0])['x'] == 7 and node['y'] == -3
    QTest.keyClick(c, Qt.Key.Key_Right)
    assert window.project.screen_items[0]['x'] == 8


@pytest.mark.parametrize('canvas_name', ['layout_canvas', 'screen'])
def test_grid_draws_only_at_readable_spacing(window, app, canvas_name):
    window.add_layout_glyph()
    c = getattr(window, canvas_name)
    c.fit_to_view = False
    c.zoom = 4
    window.layout_snap.setCurrentIndex(1)  # 2 pixel spacing
    app.processEvents()
    without_grid = c.grab().toImage()
    window.layout_grid.setChecked(True)
    assert c.grab().toImage() != without_grid
    c.zoom = 1
    window.layout_grid.setChecked(False)
    without_grid = c.grab().toImage()
    window.layout_grid.setChecked(True)
    assert c.grab().toImage() == without_grid


def test_batch_current_font_wrap_single_undo_no_generation(window, monkeypatch):
    window.add_layout_glyph()
    original = deepcopy(window.project.screen_items)
    built = window.active_built()
    text = '安全头盔' * 8
    placements = automatic_items(built, text, window.screen_w.value(), window.preview_align.currentIndex())
    assert any(y > 0 for _, _, y in placements)
    monkeypatch.setattr(window, 'generate', lambda: pytest.fail('Batch insertion must use existing glyphs'))
    window.layout_batch_text.setText(text)
    count = len(window._layout_undo)
    window.add_layout_text()
    added = window.project.screen_items[len(original):]
    assert [(n['key'], n['x'], n['y']) for n in added] == placements
    assert all(n['resource_id'] == built.resource.id for n in added)
    assert len({n['id'] for n in window.project.screen_items}) == len(added) + len(original)
    assert len(window._layout_undo) == count + 1
    assert window.project.screen_layout_enabled and window.preview_target.currentIndex() == 2
    assert window._layout_selected == added[-1]['id']
    assert window.screen.pixels == window.layout_canvas.pixels
    window.layout_nodes.setFocus()
    assert window.layout_history_focused()
    window.undo()
    assert window.project.screen_items == original
    window.redo()
    assert window.project.screen_items[len(original):] == added


def test_batch_missing_is_atomic_and_checks_only_current_font(window, monkeypatch):
    # Another font contains 安, but the current font has only 全.
    other = deepcopy(window.active_built())
    other.resource.id = 'current-only'
    other.glyphs = [g for g in other.glyphs if g.key == '全']
    window.project.resources.append(other.resource)
    window.result.resources.append(other)
    window.current_resource_index = len(window.project.resources) - 1
    window.layout_batch_text.setText('全安全')
    before = deepcopy(window.project)
    undo, redo = deepcopy(window._layout_undo), deepcopy(window._layout_redo)
    selected, dirty = window._layout_selected, window.dirty
    monkeypatch.setattr(window, 'generate', lambda: pytest.fail('Missing glyphs must not regenerate'))
    window.add_layout_text()
    assert '缺少字形' in window.test_messages[-1] and '安' in window.test_messages[-1]
    assert window.project == before
    assert (window._layout_undo, window._layout_redo) == (undo, redo)
    assert (window._layout_selected, window.dirty) == (selected, dirty)
    window.layout_batch_text.setText('全全')
    window.add_layout_text()
    assert len(window.project.screen_items) == 2
    assert all(n['resource_id'] == 'current-only' for n in window.project.screen_items)


@pytest.mark.parametrize('failure', ['empty', 'stale', 'image', 'count', 'coordinates'])
def test_batch_rejection_leaves_project_and_history(window, monkeypatch, failure):
    window.add_layout_glyph()
    window.undo_layout()  # Preserve redo history on all rejected insertions.
    window.layout_batch_text.setText('安全')
    if failure == 'empty':
        window.layout_batch_text.clear()
    elif failure == 'stale':
        window.stale = True
    elif failure == 'image':
        window.active_built().resource.kind = 'image'
    elif failure == 'count':
        window.layout_batch_text.setText('安' * 4097)
    else:
        monkeypatch.setattr('fontstudio.ui.screen_layout.automatic_items',
                            lambda *args: [('安', 0, 32768)])
    before = deepcopy(window.project)
    undo, redo = deepcopy(window._layout_undo), deepcopy(window._layout_redo)
    window.add_layout_text()
    assert window.project == before
    assert (window._layout_undo, window._layout_redo) == (undo, redo)
    assert window.test_messages


def test_compact_controls_at_1024_by_700(window, app):
    window.resize(1024, 700)
    window.preview_target.setCurrentIndex(2)
    app.processEvents()
    assert window.size().width() == 1024 and window.size().height() == 700
    assert '暂无实例' in window.layout_nodes.placeholderText()
    assert '未选择' in window.layout_selection_info.text()
    assert not window.layout_x.isEnabled()
    assert not window.layout_batch_button.isVisible()
    assert window.layout_x.toolTip() and window.layout_batch_button.toolTip()
    for widget in (window.layout_controls_scroll, window.export_button):
        origin = widget.mapTo(window, QPoint(0, 0))
        assert widget.isVisible()
        assert origin.x() >= 0 and origin.y() >= 0
        assert origin.x() + widget.width() <= window.width()
        assert origin.y() + widget.height() <= window.height()
    assert 150 <= window.layout_controls_scroll.height() <= 190
    assert window.layout_controls.height() > window.layout_controls_scroll.viewport().height()
    window.add_layout_glyph()
    app.processEvents()
    assert all(action.isEnabled() for action in window.layout_align_actions)
    assert window.layout_nodes.currentData() == window.project.screen_items[0]['id']
