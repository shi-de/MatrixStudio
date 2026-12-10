import time

from PIL import Image
from PySide6.QtCore import QThread, Signal

from test_ui import app, empty_window
from fontstudio.core.model import Resource


class _HeldPreviewJob(QThread):
    succeeded = Signal(object)
    failed = Signal(str)

    def __init__(self, path):
        super().__init__()
        self.cancelled = False

    def cancel(self):
        self.cancelled = True

    def run(self):
        for _ in range(100):
            if self.cancelled:
                return
            time.sleep(0.002)
        self.succeeded.emit((1, 1, bytes((255, 0, 0, 255))))


def test_preview_cancel_and_close_wait_do_not_deliver_late_result(empty_window, app, tmp_path, monkeypatch):
    import fontstudio.ui.window as window_module

    path = tmp_path / 'held.png'
    Image.new('RGB', (4, 4), 'red').save(path)
    resource = Resource(id='held', kind='image', image_path=str(path))
    empty_window.project.resources.append(resource)
    empty_window.current_resource_index = 1
    empty_window.refresh_resources()
    empty_window.load_fields()
    previous_job = empty_window._image_preview_job
    empty_window._invalidate_image_previews()
    previous_job.wait(5000)
    app.processEvents()
    monkeypatch.setattr(window_module, 'ImagePreviewJob', _HeldPreviewJob)

    empty_window.request_image_preview(str(path), resource.id, force=True)
    job = empty_window._image_preview_job
    deadline = time.monotonic() + 2
    while not job.isRunning() and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.002)
    job.cancel()
    job.wait(5000)
    app.processEvents()
    assert empty_window.original.pixmap().isNull()

    empty_window.request_image_preview(str(path), resource.id, force=True)
    closing_job = empty_window._image_preview_job

    class Event:
        ignored = False
        def ignore(self): self.ignored = True
        def accept(self): pass

    event = Event()
    empty_window.closeEvent(event)
    assert event.ignored and closing_job.cancelled
    deadline = time.monotonic() + 5
    while empty_window._image_preview_jobs and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.002)
    app.processEvents()
    assert not empty_window._image_preview_jobs
    assert empty_window.original.pixmap().isNull()
