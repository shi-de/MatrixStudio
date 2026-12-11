"""Style geometry and clickable subcontrols; no simulated DPI acceptance."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QPixmap
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (QApplication, QComboBox, QDoubleSpinBox, QSpinBox,
                               QVBoxLayout, QWidget)
from fontstudio.ui.v3_style import style_sheet
from fontstudio.ui.v3_theme import theme_tokens
from fontstudio.ui.v3_controls import control_layout_report


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.mark.parametrize("appearance", ["light", "dark"])
@pytest.mark.parametrize("height", [34, 46, 60])
def test_spin_and_combo_subcontrols_fill_height_and_are_clickable(app, appearance, height):
    root = QWidget()
    root.setStyleSheet(style_sheet(theme_tokens(appearance, "#65529A")))
    layout = QVBoxLayout(root)
    integer, decimal, combo = QSpinBox(), QDoubleSpinBox(), QComboBox()
    integer.setRange(-32768, 32767)
    decimal.setRange(-3, 3); decimal.setDecimals(2); decimal.setSingleStep(.05)
    combo.addItems(["适应", "32×"])
    for control in (integer, decimal, combo):
        layout.addWidget(control)
        control.setFixedHeight(height)
        control.setMinimumWidth(110)
    root.show(); app.processEvents()
    reports = control_layout_report(root)
    assert len(reports) == 3 and all(r["passed"] for r in reports), reports
    for control, report in zip((integer, decimal), reports):
        for index, expected in ((0, control.singleStep()), (1, 0)):
            x, y, w, h = report["rects"][index]
            QTest.mouseClick(control, Qt.MouseButton.LeftButton, pos=QPoint(x+w//2, y+h//2))
            assert control.value() == pytest.approx(expected)
        control.setEnabled(False); app.processEvents()
        assert all(r["passed"] for r in control_layout_report(root))
        control.setEnabled(True)
    x, y, w, h = reports[2]["rects"][0]
    QTest.mouseClick(combo, Qt.MouseButton.LeftButton, pos=QPoint(x+w//2, y+h//2))
    assert combo.view().isVisible()
    combo.hidePopup()
    root.close()


def test_arrow_assets_load_and_zoom_is_content_sized(app):
    from pathlib import Path
    from fontstudio.ui import v3_style
    from fontstudio.ui.v3_pixel_tools import PixelEditorCanvas, view_controls
    for direction in ("up", "down"):
        asset = Path(v3_style.__file__).with_name("assets") / f"control-{direction}.svg"
        assert not QPixmap(str(asset)).isNull()
    root = QWidget(); root.setStyleSheet(style_sheet())
    layout = QVBoxLayout(root)
    canvas = PixelEditorCanvas()
    row, zoom, _, _ = view_controls(canvas)
    layout.addLayout(row); layout.addWidget(canvas)
    root.resize(1000, 400); root.show(); app.processEvents()
    assert zoom.width() < 160
    assert all(r["passed"] for r in control_layout_report(root))
    root.close()


def test_windows_build_reads_smoke_json_as_utf8(tmp_path):
    import json
    import subprocess
    from pathlib import Path
    import sys
    script = Path(__file__).resolve().parents[1] / "build-v3-preview.ps1"
    assert "Get-Content -LiteralPath $report -Raw -Encoding UTF8 | ConvertFrom-Json" in script.read_text(encoding="utf-8")
    if sys.platform != "win32":
        return
    report = tmp_path / "smoke.json"
    report.write_text(json.dumps({"passed": True, "name": "整像素粗细"}, ensure_ascii=False), encoding="utf-8")
    result = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                             f"if(-not (Get-Content -LiteralPath '{report}' -Raw -Encoding UTF8 | ConvertFrom-Json).passed){{exit 1}}"],
                            capture_output=True, timeout=20)
    assert result.returncode == 0, result.stderr
