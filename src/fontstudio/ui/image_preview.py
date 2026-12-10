"""Cancellable, GUI-free image preview decoding for the desktop UI."""

from pathlib import Path

from PIL import Image, ImageOps
from PySide6.QtCore import QThread, Signal


class ImagePreviewJob(QThread):
    """Decode and downsample an image without constructing Qt GUI objects."""

    succeeded = Signal(object)
    failed = Signal(str)

    def __init__(self, path, maximum=(650, 480)):
        super().__init__()
        self.path = str(path)
        self.maximum = tuple(maximum)
        self.cancel_requested = False

    def cancel(self):
        self.cancel_requested = True

    def _cancelled(self):
        return self.cancel_requested

    def run(self):
        try:
            if self._cancelled():
                raise InterruptedError()
            with Image.open(Path(self.path)) as opened:
                opened.load()
                if self._cancelled():
                    raise InterruptedError()
                image = ImageOps.exif_transpose(opened).convert("RGBA")
                image.thumbnail(self.maximum, Image.Resampling.LANCZOS)
                if self._cancelled():
                    raise InterruptedError()
                self.succeeded.emit((image.width, image.height, bytes(image.tobytes())))
        except InterruptedError:
            return
        except Exception as error:
            self.failed.emit(f"{type(error).__name__}: {error}")
