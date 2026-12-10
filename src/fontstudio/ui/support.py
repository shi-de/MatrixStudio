"""Local-only optional support image; no upload, QR decoding or payment execution."""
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
        self.setWindowTitle('支持作者 · 赞助说明')
        self.resize(500, 580)
        layout = QVBoxLayout(self)
        text = QLabel('自愿支持。请在支付平台内核对店铺/收款方与金额；软件仅显示您配置的图片，不发起支付。')
        text.setWordWrap(True)
        layout.addWidget(text)
        self.image = QLabel()
        self.image.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.image.setMinimumSize(100,100)
        self.pixmap = QPixmap(path)
        layout.addWidget(self.image, 1)
        close = QPushButton('关闭')
        close.clicked.connect(self.reject)
        layout.addWidget(close)

    def resizeEvent(self,event):
        super().resizeEvent(event)
        if hasattr(self,'pixmap'):
            self.image.setPixmap(self.pixmap.scaled(max(100,self.width()-30), max(100,self.height()-130), Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
