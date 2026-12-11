"""New import sizing must never become an ongoing resource constraint."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import io
from PIL import Image
import pytest
from PySide6.QtWidgets import QApplication, QFileDialog
from fontstudio.ui.v3_workbench import MemoryWorkbench
from fontstudio.v3.image import import_base_size, generate_image
from fontstudio.v3.storage import save_project, load_project


@pytest.mark.parametrize('original,oled,expected', [
    ((1536,1536),(128,64),(64,64)), ((256,128),(128,64),(128,64)),
    ((32,16),(128,64),(32,16)), ((1000,1),(128,64),(128,1)),
    ((1,1000),(128,64),(1,64)), ((7,3),(3,2),(3,1)),
    ((1536,1536),(96,32),(32,32)),
])
def test_contain_integer_size(original, oled, expected):
    assert import_base_size(*original, *oled) == expected


def test_import_original_manual_size_and_roundtrip(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    path = tmp_path / 'source.png'
    Image.new('RGB', (1536,1536), 'black').save(path)
    w = MemoryWorkbench(config_dir=tmp_path / 'config')
    monkeypatch.setattr(QFileDialog, 'getOpenFileName', lambda *a, **k: (str(path), ''))
    try:
        w.choose_image()
        e = w._image_element
        assert e is not None
        assert (e.image_parameters.base_width, e.image_parameters.base_height) == (64,64)
        assert e.source.original_bytes == path.read_bytes()
        assert Image.open(io.BytesIO(e.source.original_bytes)).size == (1536,1536)
        assert w.edit_heading.text() == '导入图片'
        assert '新建文本' not in w.edit_scope.text()
        w._image_size_changed('width', 256)
        assert e.image_parameters.base_width == 256
        assert e.image_parameters.base_height == 256
        w.commit_image(library_only=True)
        w.navigate(1)
        w.navigate(0)
        assert w.session.document.elements[e.id].image_parameters.base_width == 256
        # OLED changes must not resample an existing element.
        def smaller(doc):
            screen = doc.screens[doc.active_screen_id]
            screen.width, screen.height = 32,16
        w.session.commit(smaller)
        w.refresh()
        target = tmp_path / 'saved.json'
        save_project(w.session.document, target)
        restored = load_project(target)
        assert restored.elements[e.id].image_parameters == e.image_parameters
        assert generate_image(restored.elements[e.id]).source_size == (1536,1536)
        w.choose_image()
        assert (w._image_element.image_parameters.base_width, w._image_element.image_parameters.base_height) == (16,16)
    finally:
        w.cancel_draft()
        w.session.mark_saved(w.session.document)
        w.close()
        app.processEvents()

def test_wide_source_is_scaled_before_base_validation(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    path = tmp_path / 'wide.png'
    Image.new('1', (4097, 1)).save(path)
    window = MemoryWorkbench(config_dir=tmp_path / 'wide-config')
    monkeypatch.setattr(QFileDialog, 'getOpenFileName', lambda *a, **k: (str(path), ''))
    try:
        window.choose_image()
        assert window._image_element is not None, window.issue.text()
        element = window._image_element
        assert (element.image_parameters.base_width, element.image_parameters.base_height) == (128, 1)
        assert Image.open(io.BytesIO(element.source.original_bytes)).size == (4097, 1)
    finally:
        window.cancel_draft()
        window.close()
        app.processEvents()


def test_oversize_source_rejected_before_decode(tmp_path, monkeypatch):
    from fontstudio.v3.image import import_image
    path = tmp_path / 'oversize.png'
    Image.new('1', (4096, 1025)).save(path)
    def must_not_decode(self):
        raise AssertionError('decoded image before size check')
    monkeypatch.setattr(Image.Image, 'load', must_not_decode)
    with pytest.raises(ValueError, match='4,194,304-pixel'):
        import_image(path, oled_size=(128, 64))
