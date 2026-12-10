"""Copy-only glyph drags within one workspace."""
import json
from PySide6.QtCore import QMimeData, Qt
from PySide6.QtWidgets import QListWidget

GLYPH_MIME = 'application/x-fontstudio-glyph'


class GlyphList(QListWidget):
    def __init__(self, resource_getter):
        super().__init__()
        self.resource_getter = resource_getter
        self.setDragEnabled(True)
        self.setDragDropMode(QListWidget.DragDropMode.DragOnly)
        self.setDefaultDropAction(Qt.DropAction.CopyAction)
        self.setToolTip('高级字形编辑：单击选字；双击只进入该字形编辑。完整对象请从对象库拖到屏幕布局。')

    def mimeTypes(self):
        return [GLYPH_MIME]

    def mimeData(self, items):
        mime = QMimeData()
        resource = self.resource_getter()
        if items and resource:
            key = items[0].data(Qt.ItemDataRole.UserRole)
            mime.setData(GLYPH_MIME, json.dumps([resource.id, key], ensure_ascii=True).encode('ascii'))
        return mime

    def supportedDropActions(self):
        return Qt.DropAction.CopyAction

OBJECT_MIME = 'application/x-fontstudio-object'


class ObjectList(QListWidget):
    """Object-library drag source; one drag represents one complete object."""

    def __init__(self, resource_getter):
        super().__init__()
        self.resource_getter = resource_getter
        self.setDragEnabled(True)
        self.setDragDropMode(QListWidget.DragDropMode.DragOnly)
        self.setDefaultDropAction(Qt.DropAction.CopyAction)
        self.setToolTip('单击只选择对象；双击编辑对象；拖到屏幕布局并在释放时创建实例。')

    def mimeTypes(self):
        return [OBJECT_MIME]

    def mimeData(self, items):
        mime = QMimeData()
        if items:
            object_id = items[0].data(Qt.ItemDataRole.UserRole)
            if object_id:
                mime.setData(OBJECT_MIME, str(object_id).encode('utf-8'))
        return mime

    def supportedDropActions(self):
        return Qt.DropAction.CopyAction
