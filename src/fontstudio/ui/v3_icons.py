"""Small consistent vector icon set for the V3 desktop workbench."""
from PySide6.QtCore import QByteArray, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

_PATHS = {
    "matrix": '<rect x="3" y="3" width="18" height="18" rx="4"/><path d="M8 3v18M13 3v18M18 3v18M3 8h18M3 13h18M3 18h18"/>',
    "layout": '<rect x="3" y="4" width="18" height="16" rx="3"/><path d="M3 9h18M9 9v11"/>',
    "export": '<path d="M12 3v12m-5-5 5 5 5-5"/><path d="M5 15v5h14v-5"/>',
    "play": '<path d="m8 5 12 7-12 7z"/>',
    "settings": '<circle cx="12" cy="12" r="3"/><path d="m19 13 2 1-2 4-2-1a8 8 0 0 1-2 1l-.3 2h-5L9 18a8 8 0 0 1-2-1l-2 1-2-4 2-1v-2l-2-1 2-4 2 1 2-1 .3-2h5L15 6a8 8 0 0 1 2 1l2-1 2 4-2 1z"/>',
    "info": '<circle cx="12" cy="12" r="9"/><path d="M12 11v6m0-10h.01"/>',
    "collapse-left": '<path d="m14 5-7 7 7 7M21 4v16"/>',
    "collapse-right": '<path d="m10 5 7 7-7 7M3 4v16"/>',
    "open": '<path d="M3 7a2 2 0 0 1 2-2h5l2 2h7a2 2 0 0 1 2 2v10H3z"/><path d="M3 10h18"/>',
    "save": '<path d="M4 3h14l3 3v15H3V4z"/><path d="M7 3v6h10V3M7 21v-8h10v8"/>',
    "new": '<path d="M12 5v14M5 12h14"/>',
    "undo": '<path d="M9 8 4 12l5 4"/><path d="M5 12h8a6 6 0 0 1 6 6"/>',
    "redo": '<path d="m15 8 5 4-5 4"/><path d="M19 12h-8a6 6 0 0 0-6 6"/>',
    "chevron-up": '<path d="m6 15 6-6 6 6"/>',
    "chevron-down": '<path d="m6 9 6 6 6-6"/>',
}


def icon(name: str, *, color="#53477b", size=24) -> QIcon:
    path = _PATHS.get(name)
    if path is None:
        return QIcon()
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24">'
           f'<g fill="none" stroke="{color}" stroke-width="1.8" stroke-linecap="round" '
           f'stroke-linejoin="round">{path}</g></svg>')
    renderer = QSvgRenderer(QByteArray(svg.encode("utf-8")))
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    renderer.render(painter)
    painter.end()
    return QIcon(pixmap)


def app_icon() -> QIcon:
    from pathlib import Path
    return QIcon(str(Path(__file__).with_name("assets") / "matrixstudio.svg"))
