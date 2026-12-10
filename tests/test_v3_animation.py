import json

import pytest

from fontstudio.v3.animation import (Animation, RefreshConfig, animation_state,
                                     frame_pixels, refresh_steps)
from fontstudio.v3.model import Instance, Presentation, Rect, validate_document
from fontstudio.v3 import output, storage


def test_animation_time_boundaries_and_negative_slide():
    reveal = Animation('reveal', delay_ms=5, duration_ms=4, repeat=2)
    assert animation_state(reveal, 4, (2, 3))[2:] == (False, 0, 0, 1)
    assert animation_state(reveal, 5, (2, 3))[3] == 16383
    assert animation_state(reveal, 8, (2, 3))[3] == 65535
    assert animation_state(reveal, 13, (2, 3))[2:4] == (True, 65535)
    assert animation_state(Animation('blink', duration_ms=4), 2, (0, 0))[2] is False
    assert animation_state(Animation('slide', duration_ms=4, dx=-3), 0, (4, 0))[0] == 1
    assert animation_state(Animation('slide', duration_ms=4, dx=-3), 3, (4, 0))[0] == 4

def test_refresh_full_pages_tiles_and_rejections():
    pixels = tuple(tuple(x % 2 for x in range(9)) for _ in range(9))
    full = refresh_steps(pixels, RefreshConfig())
    assert [s['kind'] for s in full] == ['draw_full_buffer', 'commit_full_buffer']
    page = refresh_steps(pixels, RefreshConfig(buffer_mode='page'))
    assert [s['kind'] for s in page] == ['draw_page', 'commit_page'] * 2
    assert page[-2]['region'] == (0, 8, 9, 1)
    tile = refresh_steps(pixels, RefreshConfig(api='u8x8', controller='ssd1306', tile_area=(0, 0, 1, 1)))
    assert tile[0]['kind'] == 'draw_tile_area'
    assert tile[0]['region'] == (0, 0, 8, 8)
    assert len(tile[0]['pixels']) == 8 and len(tile[0]['pixels'][0]) == 8
    with pytest.raises(ValueError, match='tile area requires'):
        refresh_steps(pixels, RefreshConfig(buffer_mode='page', api='u8x8', controller='ssd1306', tile_area=(0, 0, 1, 1)))


def test_animation_instance_and_refresh_storage_round_trip(tmp_path):
    from fontstudio.v3.model import ProjectDocument, Element, ImageSource, ImageParameters
    doc = ProjectDocument()
    screen = doc.screens[doc.active_screen_id]
    element = Element.image_element('x', ImageSource.from_bytes(_png()), ImageParameters(base_width=1, base_height=1))
    doc.elements[element.id] = element
    inst = Instance('animation-1', element.id, Rect(0, 0, 1, 1), Presentation(), animation=Animation('blink', duration_ms=20))
    screen.instances[inst.id] = inst
    screen.refresh = RefreshConfig('page', 'u8g2')
    validate_document(doc)
    path = tmp_path / 'animation.fontproj'
    storage.save_project(doc, path)
    loaded = storage.load_project(path)
    instance = loaded.screens[loaded.active_screen_id].instances[inst.id]
    assert instance.animation == inst.animation
    assert loaded.screens[loaded.active_screen_id].refresh == screen.refresh
    assert json.loads(path.read_text())['screens'][0]['instances'][0]['animation']['type'] == 'blink'


def _png():
    from PIL import Image
    import io
    stream = io.BytesIO()
    Image.new('RGBA', (1, 1), (255, 255, 255, 255)).save(stream, format='PNG')
    return stream.getvalue()


def test_static_output_never_contains_callbacks_and_requested_callback_is_scoped(tmp_path):
    from pathlib import Path
    import hashlib
    from dataclasses import replace
    from fontstudio.v3.model import FontSource, Element, TextParameters, Rect, Presentation, Instance
    from fontstudio.v3.text import generate_text
    font = Path(r'C:\Windows\Fonts\msyh.ttc')
    if not font.exists():
        pytest.skip('system font unavailable')
    document = storage.ProjectDocument()
    element = Element.text_element('A', 'A', FontSource(str(font), hashlib.sha256(font.read_bytes()).hexdigest()))
    element.text_parameters = replace(element.text_parameters, width=16, height=20)
    document.elements[element.id] = element
    screen = document.screens[document.active_screen_id]
    screen.width, screen.height = 40, 30
    instance = Instance('placement', element.id, Rect(1, 1, 20, 20), Presentation(wrap='none'))
    screen.instances[instance.id] = instance
    static = output.render_snapshot(document, 'bundle')
    files = output.render_files(static)
    assert not any('animation' in name for name in files)
    instance.animation = Animation('slide', delay_ms=3, duration_ms=100, dx=5)
    with pytest.raises(ValueError, match='only for v3 bundle'):
        output.render_snapshot(document, 'parts', animation_callbacks=True)
    snap = output.render_snapshot(document, 'bundle', animation_callbacks=True)
    assert snap.animation_events
    files = output.render_files(snap)
    assert 'fontstudio_assets_animation.c' in files
    assert b'software time callback' in files['fontstudio_assets_animation.h'].lower()
    frame = frame_pixels(snap, tuple((index, snap.records[index].origin, event[1]) for index, event in enumerate(snap.animation_events)), 3)
    assert len(frame) == snap.screen_size[1]

def _image_document():
    from fontstudio.v3.model import ProjectDocument, Element, ImageSource, ImageParameters
    doc = ProjectDocument()
    element = Element.image_element('pixel', ImageSource.from_bytes(_png()), ImageParameters(base_width=1, base_height=1))
    doc.elements[element.id] = element
    screen = doc.screens[doc.active_screen_id]
    screen.width, screen.height = 16, 16
    for key, x, effect in [('a', 1, Animation('reveal', delay_ms=5, duration_ms=4, repeat=2)),
                           ('b', 2, Animation('blink', duration_ms=4)),
                           ('c', 3, Animation('slide', duration_ms=4, dx=-3))]:
        screen.instances[key] = Instance(key, element.id, Rect(x, 1, 1, 1), Presentation(), animation=effect)
    return doc


def test_callback_compiles_and_matches_software_time_boundaries(tmp_path):
    import ctypes
    import shutil
    import subprocess
    gcc = shutil.which('gcc')
    if not gcc:
        pytest.skip('GCC unavailable; target compiler not verified')
    doc = _image_document()
    snap = output.render_snapshot(doc, 'bundle', animation_callbacks=True)
    files = output.render_files(snap)
    assert files['fontstudio_assets_animation.h'].count(b'\\n') == 0  # actual line breaks
    assert json.loads(files['fontstudio_assets.json'])['animation_callbacks'] == 'software-event-table-v1'
    for filename, payload in files.items():
        (tmp_path / filename).write_bytes(payload)
    class Frame(ctypes.Structure):
        _fields_ = [('record', ctypes.c_uint32), ('x', ctypes.c_long), ('y', ctypes.c_long),
                    ('visible', ctypes.c_ubyte), ('reveal_q16', ctypes.c_uint32)]
    # Windows GCC long is 32-bit; this also checks the host ABI before reading the frame.
    if ctypes.sizeof(ctypes.c_long) != 4:
        pytest.skip('host long ABI differs from Windows GCC')
    dll = tmp_path / 'animation.dll'
    subprocess.run([gcc, '-std=c99', '-Wall', '-Werror', '-shared', '-o', str(dll),
                    str(tmp_path / 'fontstudio_assets_animation.c')], check=True, capture_output=True)
    callback = ctypes.CDLL(str(dll)).fontstudio_assets_animation_at
    callback.argtypes = [ctypes.c_uint32, ctypes.c_uint32, ctypes.c_long, ctypes.c_long, ctypes.POINTER(Frame)]
    callback.restype = ctypes.c_int
    for event_index, (record_index, effect) in enumerate(snap.animation_events):
        origin = snap.records[record_index].origin
        for moment in (0, 2, 3, 5, 6, 8, 9, 12, 13):
            actual = Frame()
            assert callback(event_index, moment, *origin, ctypes.byref(actual)) == 1
            expected = animation_state(effect, moment, origin)
            assert (actual.record, actual.x, actual.y, actual.visible, actual.reveal_q16) == (
                record_index, expected[0], expected[1], expected[2], expected[3])
    assert callback(999, 0, 0, 0, ctypes.byref(Frame())) == 0
    assert callback(0, 0, 0, 0, None) == 0
    assert output.render_files(output.render_snapshot(doc, 'bundle'))['fontstudio_assets.json'].find(b'animation') == -1
    doc.screens[doc.active_screen_id].instances['a'].animation = Animation()
    with pytest.raises(ValueError, match='stale'):
        output.validate_snapshot(snap, doc)


def test_c51_callback_host_compatibility_syntax(tmp_path):
    import shutil
    import subprocess
    gcc = shutil.which('gcc')
    if not gcc:
        pytest.skip('GCC unavailable')
    doc = _image_document()
    doc.export_settings['output'] = {'template': 'c51', 'symbol': 'fontstudio_assets'}
    files = output.render_files(output.render_snapshot(doc, 'bundle', animation_callbacks=True))
    for name, payload in files.items():
        (tmp_path / name).write_bytes(payload)
    subprocess.run([gcc, '-std=c99', '-Wall', '-Werror', '-fsyntax-only',
                    str(tmp_path / 'fontstudio_assets_animation.c')], check=True, capture_output=True)


def test_migration_distinct_animation_refresh_and_raw_round_trip(tmp_path):
    from fontstudio.core.engine import default_font, file_hash
    from fontstudio.core.model import LayoutInstance, ObjectDefinition, Project
    from fontstudio.project.storage import save_project as save_legacy
    from fontstudio.v3.migration import preview_migration
    font = default_font()
    resource = ObjectDefinition(id='text', kind='text', text='AB', font_path=font,
                                font_hash=file_hash(font), width=16, height=16, pixel_size=14, baseline=14)
    first = LayoutInstance('a', 'text', 1, 1, glyph_key='A')
    second = LayoutInstance('b', 'text', 30, 1, glyph_key='B')
    first.display['animation'] = {'type': 'reveal', 'delay_ms': 5, 'duration_ms': 4, 'repeat': 2}
    second.display['animation'] = {'type': 'slide', 'duration_ms': 4, 'dx': -3}
    legacy = Project(objects=[resource], layout_instances=[first, second], screen_width=128, screen_height=64,
                     screen_layout_enabled=True, oled_refresh={'buffer_mode': 'page', 'api': 'u8g2'})
    path = tmp_path / 'old.fontproj'
    save_legacy(legacy, path)
    raw = json.loads(path.read_text(encoding='utf-8'))
    candidate = preview_migration(path)
    doc = candidate.document
    instances = doc.screens[doc.active_screen_id].instances
    assert [instances[key].animation.type for key in ('a', 'b')] == ['reveal', 'slide']
    assert doc.screens[doc.active_screen_id].refresh.buffer_mode == 'page'
    assert doc.retained_legacy['raw'] == raw
    assert doc.retained_legacy['availability']['refresh'].startswith('software-steps')
    assert any('回调仅支持兼容资源包' in w for w in candidate.warnings)
    destination = tmp_path / 'migrated.fontproj'
    storage.save_project(doc, destination)
    reopened = storage.load_project(destination)
    assert reopened == doc and reopened.retained_legacy['raw'] == raw


def test_cli_rejects_bad_callback_target_without_writing(tmp_path, capsys):
    from fontstudio.cli import main
    doc = _image_document()
    project = tmp_path / 'v3.fontproj'
    storage.save_project(doc, project)
    folder = tmp_path / 'out'
    assert main(['build', str(project), '--target', 'page', '--animation-callbacks', '--output', str(folder)]) == 2
    assert not folder.exists()
    assert main(['build', str(project), '--target', 'bundle', '--animation-callbacks', '--output', str(folder)]) == 0
    assert (folder / 'fontstudio_assets_animation.c').exists()


def test_qt_preview_stops_stale_and_software_refresh():
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from fontstudio.ui.v3_animation_preview import AnimationPreview
    from types import SimpleNamespace
    class Owner:
        session = SimpleNamespace(document=_image_document())
    owner = Owner()
    widget = AnimationPreview(owner)
    widget.start()
    assert widget.timer.isActive() and widget.frame
    widget.show_refresh()
    assert '软件刷新步骤' in widget.status.text()
    owner.session.document.screens[owner.session.document.active_screen_id].instances['a'].animation = Animation()
    widget.tick()
    assert not widget.timer.isActive() and not widget.frame
    widget.stop()


def test_workbench_animation_and_refresh_controls_roundtrip(tmp_path):
    from PySide6.QtWidgets import QApplication
    from fontstudio.ui.v3_workbench import MemoryWorkbench
    from fontstudio.v3.model import Element, ImageSource, ImageParameters
    app = QApplication.instance() or QApplication([])
    window = MemoryWorkbench(config_dir=tmp_path / 'config')
    window.resize(1024, 700)
    window.show()
    app.processEvents()
    try:
        element = Element.image_element('test', ImageSource.from_bytes(_png()), ImageParameters(base_width=1, base_height=1))
        iid = window.session.create(element, Rect(3, 3, 1, 1))
        window.refresh()
        window.tabs.setCurrentIndex(3)
        panel = window.animation_preview
        assert panel.apply_effect.isEnabled() and panel.effect.currentData() == 'static'
        panel.effect.setCurrentIndex(panel.effect.findData('slide'))
        panel.delay.setText('10')
        panel.duration.setValue(40)
        panel.dx.setValue(-5)
        panel.apply_effect.click()
        doc = window.session.document
        assert doc.screens[doc.active_screen_id].instances[iid].animation == Animation('slide', 10, 40, 1, -5, 0)
        assert window.session.dirty and panel.timer.isActive()
        assert window.session.undo()
        window.refresh()
        assert window.session.document.screens[doc.active_screen_id].instances[iid].animation.type == 'static'
        assert window.session.redo()
        window._select('instance', iid)
        assert panel.apply_effect.isEnabled()
        window.refresh()
        assert panel.effect.currentData() == 'slide'
        panel.delay.setText('12000')
        panel.apply_effect.click()
        assert panel.timeline.maximum() >= 12040
        panel.time_input.setText('12000')
        panel.jump.click()
        assert panel.time_ms == 12000 and panel.frame and not panel.timer.isActive()
        panel.time_input.setText('4294967296')
        panel.jump.click()
        assert panel.time_ms == 12000 and '拒绝' in panel.status.text()
        previous = window.session.document
        panel.delay.setText('4294967296')
        panel.apply_effect.click()
        assert window.session.document == previous and '拒绝' in panel.status.text()
        panel.buffer_mode.setCurrentIndex(panel.buffer_mode.findData('page'))
        panel.api.setCurrentIndex(panel.api.findData('u8x8'))
        panel.controller.setCurrentIndex(panel.controller.findData('ssd1306'))
        panel.use_tiles.setChecked(True)
        panel.apply_refresh.click()
        assert window.session.document == previous and '拒绝' in panel.status.text()
        panel.buffer_mode.setCurrentIndex(panel.buffer_mode.findData('full'))
        panel.apply_refresh.click()
        assert window.session.document.screens[doc.active_screen_id].refresh.tile_area == (0, 0, 1, 1)
        path = tmp_path / 'animation.fontproj'
        storage.save_project(window.session.document, path)
        reopened = storage.load_project(path)
        assert reopened.screens[reopened.active_screen_id].instances[iid].animation.type == 'slide'
        assert reopened.screens[reopened.active_screen_id].instances[iid].animation.delay_ms == 12000
        assert reopened.screens[reopened.active_screen_id].refresh.tile_area == (0, 0, 1, 1)
    finally:
        window.session.mark_saved(window.session.document)
        window.close()
        app.processEvents()

def test_visual_refresh_commits_full_page_and_tile_in_steps(monkeypatch):
    import os
    os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
    from PySide6.QtWidgets import QApplication
    from fontstudio.ui.v3_animation_preview import AnimationPreview
    from fontstudio.v3.model import ProjectDocument

    monkeypatch.setattr('fontstudio.ui.v3_animation_preview.validate_snapshot', lambda *args: None)
    app = QApplication.instance() or QApplication([])
    doc = ProjectDocument()
    screen = doc.screens[doc.active_screen_id]
    owner = type('Owner', (), {})()
    owner.session = type('Session', (), {'document': doc})()
    panel = AnimationPreview(owner)
    target = tuple(tuple(1 for _ in range(16)) for _ in range(16))

    def reset(config):
        screen.refresh = config
        panel.snapshot = object()
        panel.frame = target
        panel.display_frame = tuple(tuple(0 for _ in row) for row in target)
        panel._refresh_target = ()
        panel._refresh_queue = []

    reset(RefreshConfig())
    panel._advance_refresh()  # draw into software buffer, not yet visible
    assert not any(map(any, panel.display_frame))
    assert panel.refresh_region == (0, 0, 16, 16)
    panel._advance_refresh()  # commit
    assert panel.display_frame == target

    reset(RefreshConfig(buffer_mode='page'))
    panel._advance_refresh()
    panel._advance_refresh()
    assert all(panel.display_frame[y] == target[y] for y in range(8))
    assert all(not any(panel.display_frame[y]) for y in range(8, 16))
    panel._advance_refresh()
    panel._advance_refresh()
    assert panel.display_frame == target

    reset(RefreshConfig(api='u8x8', controller='ssd1306', tile_area=(0, 0, 1, 1)))
    panel._advance_refresh()
    assert all(all(panel.display_frame[y][x] == (1 if x < 8 and y < 8 else 0)
                   for x in range(16)) for y in range(16))
    panel._show_seek_frame()
    assert panel.display_frame == target and not panel._refresh_queue
    panel.stop()
    assert not panel.frame and not panel.display_frame and not panel.refresh_timer.isActive()
    panel.deleteLater()
    app.processEvents()
