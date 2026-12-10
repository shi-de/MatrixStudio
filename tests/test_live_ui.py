from copy import deepcopy
from dataclasses import replace
from pathlib import Path
import time
import pytest
from PIL import Image
from PySide6.QtCore import QPoint,Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QMessageBox,QApplication
from test_ui import app,empty_window,window,settle
from fontstudio.core.engine import build_project,file_hash
from fontstudio.core.font_preview import FontPreview
from fontstudio.core.model import Layout
from fontstudio.ui.glyph_adjust import GlyphAdjustDialog
from fontstudio.ui.glyph_preview import ScanDialog
from fontstudio.exporters.raw import render_bundle


def test_cached_preview_matches_full_build_and_no_source_rereads(window,monkeypatch):
    resource=deepcopy(window.active_resource()); resource.overrides={}
    renderer=FontPreview(resource)
    for weight in (-20,0,20):
        trial=replace(resource,text=window.active_glyph().key,extra_text='',weight=weight,smoothing=.1,offset_x=1)
        full=build_project(replace(window.project,resources=[trial]))
        assert renderer.render(trial,trial.text).resources[0].glyphs==full.resources[0].glyphs
    monkeypatch.setattr(Path,'read_bytes',lambda self: (_ for _ in ()).throw(AssertionError('preview reread source')))
    assert not renderer.render(resource,window.active_glyph().key).errors
    assert renderer.render(replace(resource,font_hash='ab'*32),window.active_glyph().key).errors


def test_slider_refreshes_during_continuous_changes(window,app):
    d=GlyphAdjustDialog(window.project,0,window.active_glyph(),window)
    d.show(); initial=d.render_count
    try:
        for value in range(1,31):
            d.sliders['weight'].setValue(value)
            QTest.qWait(10)
        assert d.render_count>=initial+3
        assert d.fields['weight'].value()==30
        QTest.qWait(60)
        assert d.valid and not d.timer.isActive()
        assert not window.active_resource().glyph_settings
    finally:d.reject()
    assert not d.timer.isActive() and not d.scan.timer.isActive()


def test_drag_positions_only_and_scan_resets_on_parameter_change(window,app):
    d=GlyphAdjustDialog(window.project,0,window.active_glyph(),window)
    d.show(); app.processEvents(); original=deepcopy(window.project)
    try:
        c=d.after; _,_,z,left,top=c.geometry_values()
        a=QPoint(round(left+4.5*z),round(top+4.5*z)); b=QPoint(round(left+6.5*z),round(top+5.5*z))
        QTest.mousePress(c,Qt.MouseButton.LeftButton,pos=a); QTest.mouseMove(c,b); QTest.mouseRelease(c,Qt.MouseButton.LeftButton,pos=b)
        QTest.qWait(50)
        assert d.fields['offset_x'].value()==2 and d.fields['offset_y'].value()==1
        assert window.project==original
        d.scan.mode.setCurrentIndex(1); d.scan.toggle(); assert d.scan.timer.isActive()
        d.fields['weight'].setValue(5)
        assert not d.scan.timer.isActive() and d.scan.original is None
    finally:d.reject()


@pytest.mark.parametrize('mode',['row','column','page'])
@pytest.mark.parametrize('align',[False,True])
@pytest.mark.parametrize('bit_order',['lsb','msb'])
def test_scan_byte_boundaries_pause_close_never_changes_source(app,mode,align,bit_order):
    pixels=[[int((x+y)%3==0) for x in range(13)] for y in range(17)]
    original=deepcopy(pixels)
    d=ScanDialog(pixels,Layout(mode=mode,align=align,bit_order=bit_order,reverse_x=True))
    d.controls.mode.setCurrentIndex(1); d.controls.toggle(); d.controls.timer.stop()
    seen=set()
    for _ in range(len(d.controls.order)):
        current=d.canvas.highlight
        assert len({d.controls.mapping[p][0] for p in current})==1
        seen.update(current)
        if d.controls.index==len(d.controls.order):break
        d.controls.step()
    assert len(seen)==13*17
    assert d.canvas.pixels==pixels
    d.controls.toggle(); assert d.controls.timer.isActive()
    d.controls.toggle(); assert not d.controls.timer.isActive()
    d.reject()
    assert not d.controls.timer.isActive() and d.canvas.pixels==pixels==original


def test_live_global_trial_does_not_mutate_exportable_result(window,app):
    original=deepcopy(window.result); source=deepcopy(window.project)
    window.effects_sliders['weight'].setSliderDown(True)
    window.effects_sliders['weight'].setValue(30)
    QTest.qWait(100)
    assert '试算' in window.notice.text()
    assert window.result==original and window.project==source
    assert window.stale and not window.canvas.isEnabled()
    window.copy_code(); assert '先生成' in window.test_messages[-1]
    window.effects_sliders['weight'].setSliderDown(False)
    window.generate(); settle(app,window)
    assert not window.stale and window.active_resource().weight==30
    assert window.canvas.pixels==window.active_glyph().pixels


@pytest.mark.parametrize('keep',[False,True])
def test_error_recovery_then_layout_and_save(window,app,tmp_path,monkeypatch,keep):
    window.transform('invert'); hand=deepcopy(window.active_glyph().pixels)
    key=window.active_glyph().key
    window.add_layout_glyph()
    monkeypatch.setattr(QMessageBox,'question',lambda *a,**k: QMessageBox.StandardButton.No)
    window.rfields['weight'].setValue(10); window.generate(); settle(app,window)
    assert any(i.code=='stale_override' for i in window.result.errors)
    assert window.recovery_button.isVisible() and not window.layout_controls.isEnabled()
    assert window.resolve_overrides(keep)
    settle(app,window)
    assert not window.result.errors and window.layout_controls.isEnabled()
    assert (key in window.active_resource().overrides)==keep
    if keep:assert window.active_glyph().pixels==hand
    window.layout_x.setValue(10); window.undo_layout(); window.redo_layout()
    window.project_path=tmp_path/'recovered.fontproj'; assert window.save()
    expected=render_bundle(window.project,window.result,per_glyph=True)
    window.open_project(str(window.project_path)); settle(app,window)
    assert render_bundle(window.project,window.result,per_glyph=True)==expected
    assert not window.recovery_button.isVisible()


def test_recovery_dimensions_refuses_without_mutation(window,app,monkeypatch):
    window.transform('invert')
    monkeypatch.setattr(QMessageBox,'question',lambda *a,**k: QMessageBox.StandardButton.No)
    window.rfields['width'].setValue(17); window.generate(); settle(app,window)
    original=deepcopy(window.project)
    assert not window.resolve_overrides(True)
    assert window.project==original and '尺寸' in window.test_messages[-1]
    assert window.resolve_overrides(False); settle(app,window)
    assert not window.result.errors


def test_accept_revalidates_source_after_cached_trial(window,app,tmp_path):
    source=tmp_path/'font.ttc'; source.write_bytes(Path(window.active_resource().font_path).read_bytes())
    project=deepcopy(window.project); project.resources[0].font_path=str(source)
    d=GlyphAdjustDialog(project,0,window.active_glyph(),window)
    try:
        assert d.valid
        source.write_bytes(b'changed source')
        d.fields['weight'].setValue(7); d.refresh_preview(); assert d.valid
        d.accept(); assert not d.valid and d.values is None
    finally:d.reject()


def test_repeated_mixed_operations_leave_no_active_jobs_or_timers(window,app,tmp_path):
    for cycle in range(12):
        window.canvas_tabs.setCurrentIndex(0); window.glyphs.setCurrentRow(cycle % window.glyphs.count())
        d=GlyphAdjustDialog(window.project,0,window.active_glyph(),window)
        d.sliders['weight'].setValue(cycle+4); d.scan.toggle(); d.reject()
        assert not d.scan.timer.isActive() and not d.timer.isActive()
        window.transform('mirror_x'); window.undo(); window.redo()
        window.add_layout_glyph(); window.layout_x.setValue(cycle*18)
        window.duplicate_layout_node(); window.delete_layout_node(); window.undo_layout(); window.redo_layout()
        window.preview_target.setCurrentIndex(0); window.preview_target.setCurrentIndex(2)
        window.generate(); settle(app,window)
        assert not window.result.errors and window.body.isEnabled() and window.job is None
    window.project_path=tmp_path/'mixed.fontproj'; assert window.save()
    items=deepcopy(window.project.screen_items)
    window.open_project(str(window.project_path)); settle(app,window)
    assert window.project.screen_items==items and not window.result.errors
    assert not window.live_timer.isActive() and not window.preview_timer.isActive()


@pytest.mark.parametrize('ending', ['failure', 'cancel', 'close'])
def test_background_exit_then_regenerate_edit_and_reopen(window, app, tmp_path, ending):
    import threading
    started = threading.Event()
    def work(cancel):
        started.set()
        if ending == 'failure':
            raise ValueError('模拟任务失败')
        while not cancel():
            time.sleep(.002)
        raise InterruptedError()
    for _ in range(4):
        window.run_job(work, lambda result: pytest.fail('失败或取消的任务不应提交结果'), '测试后台恢复')
        assert started.wait(2)
        if ending == 'close':
            window.close()
            assert window.isVisible()
        elif ending == 'cancel':
            window.cancel_job()
        settle(app, window)
        assert window.body.isEnabled() and all(action.isEnabled() for action in window.actions)
        assert window.job is None and not window.cancel_button.isVisible()
        window.generate(); settle(app, window)
        assert not window.stale and not window.result.errors
        window.transform('mirror_x'); window.undo(); window.redo()
    window.project_path = tmp_path / (ending + '.fontproj')
    assert window.save()
    expected = render_bundle(window.project, window.result, per_glyph=True)
    window.open_project(str(window.project_path)); settle(app, window)
    assert render_bundle(window.project, window.result, per_glyph=True) == expected


def test_resource_switch_during_pending_trial_and_new_project(window, app, tmp_path, monkeypatch):
    window.transform('invert')
    original_pixels = deepcopy(window.active_glyph().pixels)
    window.add_resource('font')
    window.rfields['text'].setPlainText('布局测试')
    window.generate(); settle(app, window)
    for cycle in range(5):
        window.effects_sliders['weight'].setValue(8 + cycle)
        assert window.live_timer.isActive()
        window.resources.setCurrentRow(0)
        window.generate(); settle(app, window)
        assert window.active_glyph().pixels == original_pixels
        assert not window.live_timer.isActive() and not window.result.errors
        window.resources.setCurrentRow(1)
        window.add_layout_glyph()
        window.layout_grid.setChecked(True)
        window.layout_snap.setCurrentIndex(2)
        d = GlyphAdjustDialog(window.project, 1, window.active_glyph(), window)
        d.show(); app.processEvents()
        d.sliders['weight'].setValue(14)
        d.scan.toggle(); d.close()
        assert not d.scan.timer.isActive() and not d.timer.isActive()
    window.project_path = tmp_path/'switch.fontproj'
    assert window.save()
    expected = render_bundle(window.project, window.result, per_glyph=True)
    saved_path = str(window.project_path)
    monkeypatch.setattr(QMessageBox, 'question', lambda *a, **k: QMessageBox.StandardButton.Discard)
    window.new_project(); settle(app, window)
    assert not window.project.screen_items and not window.active_resource().text
    assert not window._layout_undo and not window.history and window._live_renderer is None
    window.open_project(saved_path); settle(app, window)
    assert render_bundle(window.project, window.result, per_glyph=True) == expected
