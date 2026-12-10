import time

from PIL import Image
from PySide6.QtCore import QCoreApplication
from PySide6.QtGui import QImage

from test_ui import app, empty_window
from fontstudio.core.model import Resource


def _wait_preview(window, app):
    deadline = time.monotonic() + 5
    while window._image_preview_jobs and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.002)
    app.processEvents()
    assert not window._image_preview_jobs


def test_async_image_preview_success_and_decode_failure(empty_window, app, tmp_path):
    path = tmp_path / 'preview.png'
    Image.new('RGBA', (1600, 1200), (12, 34, 56, 255)).save(path)
    resource = Resource(id='preview', kind='image', image_path=str(path))
    empty_window.project.resources.append(resource)
    empty_window.current_resource_index = 1
    empty_window.refresh_resources()
    empty_window.load_fields()
    _wait_preview(empty_window, app)
    pixmap = empty_window.original.pixmap()
    assert pixmap and (pixmap.width(), pixmap.height()) == (640, 480)

    broken = tmp_path / 'broken.png'
    broken.write_bytes(b'not an image')
    empty_window.rfields['image_path'].setText(str(broken))
    empty_window.request_image_preview(str(broken), resource.id, force=True)
    _wait_preview(empty_window, app)
    assert empty_window.original.pixmap().isNull()
    assert '预览失败' in empty_window.original.text()


def test_async_image_preview_latest_selection_and_resource_switch(empty_window, app, tmp_path):
    first, second = tmp_path / 'first.png', tmp_path / 'second.png'
    Image.new('RGB', (32, 24), (255, 0, 0)).save(first)
    Image.new('RGB', (32, 24), (0, 255, 0)).save(second)
    resource = Resource(id='switch-image', kind='image', image_path=str(first))
    empty_window.project.resources.append(resource)
    empty_window.current_resource_index = 1
    empty_window.refresh_resources()
    empty_window.load_fields()
    empty_window.rfields['image_path'].setText(str(second))
    empty_window.request_image_preview(str(second), resource.id, force=True)
    _wait_preview(empty_window, app)
    color = empty_window.original.pixmap().toImage().pixelColor(10, 10)
    assert color.green() > color.red()

    empty_window.request_image_preview(str(first), resource.id, force=True)
    stale_token = (empty_window._image_preview_request, empty_window._project_generation,
                   resource.id, str(first))
    empty_window.resources.setCurrentRow(0)
    assert not empty_window._image_preview_token_current(stale_token)
    _wait_preview(empty_window, app)
    assert empty_window.original.text() == '当前为字体资源'


def test_async_image_preview_project_generation_rejects_late_delivery(empty_window, app, tmp_path):
    path = tmp_path / 'project-image.png'
    Image.new('RGB', (48, 48), (255, 0, 0)).save(path)
    resource = Resource(id='old-project-image', kind='image', image_path=str(path))
    empty_window.project.resources.append(resource)
    empty_window.current_resource_index = 1
    empty_window.refresh_resources()
    empty_window.load_fields()
    token = (empty_window._image_preview_request, empty_window._project_generation,
             resource.id, str(path))
    empty_window.project = type(empty_window.project)(resources=[empty_window.project.resources[0]])
    empty_window._project_generation += 1
    empty_window._invalidate_image_previews()
    assert not empty_window._image_preview_token_current(token)
    empty_window.load_fields()
    _wait_preview(empty_window, app)
    assert empty_window.original.pixmap().isNull()
    assert empty_window.original.text() == '当前为字体资源'


def test_image_preview_worker_never_returns_gui_objects(tmp_path):
    from fontstudio.ui.image_preview import ImagePreviewJob

    path = tmp_path / 'raw.png'
    Image.new('RGBA', (2, 2), (1, 2, 3, 255)).save(path)
    job = ImagePreviewJob(path)
    result = []
    job.succeeded.connect(result.append)
    job.start()
    assert job.wait(5000)
    QCoreApplication.processEvents()
    assert result and isinstance(result[0], tuple)
    assert not isinstance(result[0], QImage)
    assert len(result[0][2]) == result[0][0] * result[0][1] * 4
