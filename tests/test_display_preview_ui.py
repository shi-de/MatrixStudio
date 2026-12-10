from PySide6.QtWidgets import QDialog, QDialogButtonBox
import pytest

from test_ui import app
from fontstudio.ui.display_preview import OledRefreshDialog


def test_oled_refresh_dialog_switches_modes_and_closes(app):
    pixels = [[0] * 16 for _ in range(16)]
    dialog = OledRefreshDialog(pixels)
    try:
        dialog.show()
        app.processEvents()
        assert dialog.isVisible()
        assert dialog.steps.count() == 2

        dialog.mode.setCurrentIndex(dialog.mode.findData('page'))
        app.processEvents()
        assert dialog.steps.count() == 4
        assert dialog.config()['buffer_mode'] == 'page'

        dialog.mode.setCurrentIndex(dialog.mode.findData('full'))
        dialog.api.setCurrentIndex(dialog.api.findData('u8x8'))
        dialog.controller.setCurrentIndex(dialog.controller.findData('ssd1306'))
        dialog.area_toggle.setChecked(True)
        dialog.tile[2].setValue(1)
        dialog.tile[3].setValue(1)
        assert dialog.steps.count() == 1
        assert dialog.steps.item(0).text().startswith('1. draw_tile_area')
        assert dialog.config()['tile_area'] == (0, 0, 1, 1)
    finally:
        dialog.close()
        app.processEvents()




def test_oled_invalid_area_cannot_be_accepted(app):
    dialog = OledRefreshDialog([[0] * 16 for _ in range(16)], {
        'buffer_mode': 'full', 'api': 'u8x8', 'controller': 'ssd1306',
        'tile_area': (1, 0, 2, 1),
    })
    try:
        dialog.show()
        app.processEvents()
        button = dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok)
        assert not button.isEnabled()
        dialog.accept()
        assert dialog.result() != QDialog.DialogCode.Accepted
        assert dialog.isVisible()
    finally:
        dialog.close()


def test_oled_opening_without_tile_area_preserves_optional_config(app):
    values = {'buffer_mode': 'full', 'api': 'u8x8', 'controller': 'ssd1306', 'tile_area': None}
    dialog = OledRefreshDialog([[0] * 16 for _ in range(16)], values)
    try:
        assert dialog.config() == values
        assert dialog.steps.count() == 2
    finally:
        dialog.close()
