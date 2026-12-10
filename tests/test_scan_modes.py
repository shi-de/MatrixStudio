from copy import deepcopy

import pytest
from PySide6.QtWidgets import QApplication

from fontstudio.core.model import Layout
from fontstudio.ui.canvas import PixelCanvas
from fontstudio.ui.glyph_preview import ScanControls


@pytest.fixture(scope='module')
def app():
    return QApplication.instance() or QApplication([])


def test_modes_explain_byte_and_pixel_progress_and_restore_original(app):
    source = [[1 for _ in range(13)] for _ in range(9)]
    canvas = PixelCanvas(editable=False)
    canvas.set_pixels(source)
    controls = ScanControls(canvas, lambda: Layout(mode='page', align=True, bit_order='lsb'))
    try:
        assert controls.mode.count() == 3
        assert controls.speed.suffix() == ' ms/字节'

        controls.mode.setCurrentIndex(0)
        controls.toggle()
        assert controls.timer.isActive()
        assert '字节' in controls.info.text()
        assert len({controls.mapping[p][0] for p in controls.canvas.highlight}) == 1
        controls.toggle()
        assert not controls.timer.isActive()

        controls.mode.setCurrentIndex(1)
        controls.toggle()
        assert sum(sum(row) for row in canvas.pixels) < sum(map(sum, source))
        assert controls.index > 0
        controls.toggle()

        controls.mode.setCurrentIndex(2)
        assert controls.speed.suffix() == ' ms/像素'
        controls.toggle()
        assert len(controls.canvas.highlight) == 1
        assert controls.index == 1
        assert sum(sum(row) for row in canvas.pixels) == sum(map(sum, source)) - (len(source) * len(source[0]) - 1)
        assert '像素 1/' in controls.info.text()
        controls.toggle()
        assert not controls.timer.isActive()
    finally:
        controls.reset()
    assert canvas.pixels == source
    assert not controls.timer.isActive() and not controls.canvas.highlight
