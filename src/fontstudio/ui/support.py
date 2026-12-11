"""Local-only voluntary support images; no upload, QR decoding or payment execution."""
from pathlib import Path
from PIL import Image
from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QDialog, QVBoxLayout, QLabel, QPushButton

SPONSOR_IMAGE_KEY = 'support/image_path'
AUTHOR_URL = 'https://github.com/shi-de'


def checked_image(path):
    source = Path(path).resolve(strict=True)
    if not source.is_file() or source.stat().st_size > 10*1024*1024:
        raise ValueError('赞助图片须为不超过10 MiB的本地PNG/JPEG图片。')
    with Image.open(source) as image:
        if image.format not in ('PNG','JPEG') or image.width*image.height > 16_000_000:
            raise ValueError('请使用PNG/JPEG图片，最多1600万像素。')
        image.verify()
    return str(source)


class SupportImageDialog(QDialog):
    def __init__(self, path, parent=None):
        super().__init__(parent)
        path = checked_image(path)
        self.setWindowTitle('自愿支持 · 诗的结尾')
        self.resize(500, 580)
        layout = QVBoxLayout(self)
        text = QLabel('自愿支持「诗的结尾」。请在支付平台自行核对收款方；软件只展示图片，不收款或解锁功能。')
        text.setWordWrap(True)
        layout.addWidget(text)
        self.image = QLabel()
        self.image.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.image.setMinimumSize(100,100)
        self.pixmap = QPixmap(path)
        self._update_pixmap()
        layout.addWidget(self.image, 1)
        close = QPushButton('关闭')
        close.clicked.connect(self.reject)
        layout.addWidget(close)

    def resizeEvent(self,event):
        super().resizeEvent(event)
        self._update_pixmap()

    def _update_pixmap(self):
        if hasattr(self, 'pixmap'):
            self.image.setPixmap(self.pixmap.scaled(max(100, self.width()-30), max(100, self.height()-130),
                                                    Qt.AspectRatioMode.KeepAspectRatio,
                                                    Qt.TransformationMode.SmoothTransformation))


def support_images():
    """User-provided artwork shipped byte-for-byte; never decode or regenerate a QR."""
    root = Path(__file__).with_name('assets') / 'support'
    return {'微信赞赏': root / 'wechat-appreciation.png',
            '支付宝': root / 'alipay-qr.png'}


def show_support_choice(parent=None):
    """Choose a platform before opening its local, optional support image."""
    choice = QDialog(parent)
    choice.setWindowTitle('支持开发 · 诗的结尾')
    choice.setMinimumWidth(330)
    layout = QVBoxLayout(choice)
    selected_path = []
    for label, path in support_images().items():
        button = QPushButton(label)
        button.setAccessibleName(label)
        def choose(selected):
            selected_path[:] = [selected]
            choice.accept()
        button.clicked.connect(lambda checked=False, selected=path: choose(selected))
        layout.addWidget(button)
    cancel = QPushButton('取消')
    cancel.clicked.connect(choice.reject)
    layout.addWidget(cancel)
    choice.exec()
    if selected_path:
        _show_support_image(selected_path[0], parent)


def _show_support_image(path, parent):
    popup = SupportImageDialog(path, parent)
    popup.setWindowTitle('自愿支持 · 诗的结尾')
    popup.exec()
