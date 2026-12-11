"""Generate the Windows multi-resolution icon from the V3 SVG source."""
from pathlib import Path
import io
from PIL import Image
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtSvg import QSvgRenderer


def main():
    assets = Path(__file__).resolve().parents[1] / 'src/fontstudio/ui/assets'
    renderer = QSvgRenderer(str(assets / 'matrixstudio.svg'))
    if not renderer.isValid():
        raise ValueError('Invalid MatrixStudio SVG')
    image = QImage(1024, 1024, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    renderer.render(painter)
    painter.end()
    from PySide6.QtCore import QBuffer, QIODevice
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, 'PNG')
    raster = Image.open(io.BytesIO(bytes(buffer.data())))
    raster.save(assets / 'matrixstudio.ico', sizes=[(n, n) for n in (16, 20, 24, 32, 40, 48, 64, 128, 256)])
    print('Generated MatrixStudio ICO: 16, 20, 24, 32, 40, 48, 64, 128, 256')


if __name__ == '__main__':
    main()
