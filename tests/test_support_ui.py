from pathlib import Path
from PIL import Image
import pytest
from test_about import app,settings
from fontstudio.ui import about
from fontstudio.ui.support import checked_image,SPONSOR_IMAGE_KEY,AUTHOR_URL


def test_author_homepage_is_separate_from_update_source(settings,app,monkeypatch):
    opened=[]
    monkeypatch.setattr(about.QDesktopServices,'openUrl',lambda url: opened.append(url.toString()))
    d=about.AboutDialog()
    try:
        d.author_button.click()
        assert opened==[AUTHOR_URL] and not d.check_button.isEnabled()
        d.repository_edit.setText(AUTHOR_URL); d._save_config()
        assert not d.check_button.isEnabled() and not d.config.repository
    finally:d.close()


def test_local_image_import_open_clear_no_external_calls(settings,app,tmp_path,monkeypatch):
    path=tmp_path/'support.png'; Image.new('RGB',(64,96),'white').save(path)
    monkeypatch.setattr(about.QDesktopServices,'openUrl',lambda url: pytest.fail('image must remain offline'))
    monkeypatch.setattr(about.QFileDialog,'getOpenFileName',lambda *a,**k:(str(path),''))
    d=about.AboutDialog()
    try:
        d._choose_support_image()
        assert settings.value(SPONSOR_IMAGE_KEY)==str(path.resolve())
        assert d.sponsor_button.isEnabled() and not d.check_button.isEnabled()
        assert '本地赞助图片已配置' in d.config_notice.text()
        d._open_sponsor(); app.processEvents()
        assert d._support_popup.isVisible() and not d._support_popup.pixmap.isNull()
        d._support_popup.close()
        path.unlink(); d._open_sponsor()
        assert '重新导入' in d.status_label.text()
        d._clear_support_image()
        assert not d.sponsor_button.isEnabled() and not settings.contains(SPONSOR_IMAGE_KEY)
    finally:d.close()


@pytest.mark.parametrize('extension',['gif','bmp'])
def test_support_rejects_unsupported_format(tmp_path,extension):
    path=tmp_path/('support.'+extension); Image.new('RGB',(4,4)).save(path)
    with pytest.raises(ValueError):checked_image(path)


def test_invalid_import_preserves_existing_setting(settings,app,tmp_path,monkeypatch):
    settings.setValue(SPONSOR_IMAGE_KEY,'existing-image')
    path=tmp_path/'bad.png'; path.write_bytes(b'not a picture')
    monkeypatch.setattr(about.QFileDialog,'getOpenFileName',lambda *a,**k:(str(path),''))
    d=about.AboutDialog()
    try:
        d._choose_support_image()
        assert settings.value(SPONSOR_IMAGE_KEY)=='existing-image'
        assert '图片无效' in d.status_label.text()
    finally:d.close()
