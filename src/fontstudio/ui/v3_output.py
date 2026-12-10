"""Formal v3 output workspace; preview, clipboard and files share one snapshot."""
from pathlib import Path
import hashlib
import os
import subprocess
import tempfile

from PySide6.QtCore import Qt, QTimer, QRectF
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QFileDialog, QHBoxLayout,
                               QLabel, QMessageBox, QPlainTextEdit, QProgressDialog, QPushButton,
                               QSpinBox, QVBoxLayout, QWidget)

from fontstudio.v3.output import (ByteInspector, export_snapshot, export_u8g2_snapshot,
                                  commit_files, render_files, render_snapshot, validate_snapshot)


class BytePixels(QWidget):
    def __init__(self):
        super().__init__()
        self.inspector = None
        self.setMinimumHeight(100)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor('#171c26'))
        if self.inspector is None:
            return
        view = self.inspector
        scale = min(self.width() / view.record.width, self.height() / view.record.height)
        ox = (self.width() - view.record.width * scale) / 2
        oy = (self.height() - view.record.height * scale) / 2
        painter.setPen(Qt.PenStyle.NoPen)
        for y, row in enumerate(view.pixels):
            for x, bit in enumerate(row):
                if bit:
                    painter.fillRect(QRectF(ox+x*scale, oy+y*scale, scale, scale), QColor('#dceee7'))
        if view.active and view.mode == 'locate':
            painter.setPen(QColor('#b59bff'))
            for x, y, _ in view.coordinates:
                painter.drawRect(QRectF(ox+x*scale, oy+y*scale, scale, scale))


class OutputPanel(QWidget):
    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self.snapshot = None
        self.files = {}
        self.binding = None
        self.accepted = False
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.step)
        root = QVBoxLayout(self)
        row = QHBoxLayout()
        self.target = QComboBox()
        for label, value in (('独立逐字 / 图片数组', 'independent'), ('页面整页', 'page'),
                             ('页面分部件 + 坐标', 'parts'), ('自有静态资源包', 'bundle'), ('u8g2 字体', 'u8g2')):
            self.target.addItem(label, value)
        row.addWidget(self.target)
        self.all_elements = QCheckBox('全部库元素')
        row.addWidget(self.all_elements)
        self.check_button = QPushButton('检查正式结果')
        row.addWidget(self.check_button)
        root.addLayout(row)
        self.note = QLabel('选择库元素即可独立取模；页面输出需要可见放置。')
        self.note.setWordWrap(True)
        root.addWidget(self.note)
        self.record = QComboBox()
        root.addWidget(self.record)
        self.pixels = BytePixels()
        root.addWidget(self.pixels)
        self.hex = QPlainTextEdit()
        self.hex.setReadOnly(True)
        self.hex.setMaximumHeight(75)
        root.addWidget(self.hex)
        scan = QHBoxLayout()
        self.mode = QComboBox()
        self.mode.addItem('按真实字节定位', 'locate')
        self.mode.addItem('逐字节写入', 'write')
        scan.addWidget(self.mode)
        self.play = QPushButton('开始 / 暂停 / 继续')
        self.single = QPushButton('单步')
        self.stop = QPushButton('关闭扫描')
        for control in (self.play, self.single, self.stop):
            scan.addWidget(control)
        self.rate = QSpinBox()
        self.rate.setRange(10, 1000)
        self.rate.setValue(100)
        self.rate.setSuffix(' ms/字节')
        scan.addWidget(self.rate)
        root.addLayout(scan)
        self.location = QLabel('存储顺序可视化，不模拟 MCU 时序。')
        self.location.setWordWrap(True)
        root.addWidget(self.location)
        self.file_picker = QComboBox()
        root.addWidget(self.file_picker)
        self.code = QPlainTextEdit()
        self.code.setReadOnly(True)
        root.addWidget(self.code, 1)
        actions = QHBoxLayout()
        self.copy = QPushButton('复制当前代码')
        self.export = QPushButton('导出文件…')
        self.cancel = QPushButton('取消本次检查')
        for button in (self.copy, self.export, self.cancel):
            actions.addWidget(button)
        root.addLayout(actions)
        self.check_button.clicked.connect(self.check)
        self.target.currentIndexChanged.connect(self.invalidate)
        self.all_elements.toggled.connect(self.invalidate)
        self.record.currentIndexChanged.connect(self.change_record)
        self.file_picker.currentIndexChanged.connect(self.show_file)
        self.copy.clicked.connect(self.copy_code)
        self.export.clicked.connect(self.export_files)
        self.cancel.clicked.connect(self.invalidate)
        self.play.clicked.connect(self.toggle_scan)
        self.single.clicked.connect(self.step)
        self.stop.clicked.connect(self.stop_scan)
        self.mode.currentIndexChanged.connect(self.stop_scan)
        self.rate.valueChanged.connect(self.timer.setInterval)
        self.invalidate()

    def invalidate(self, *_):
        self.stop_scan()
        self.snapshot, self.files, self.binding, self.accepted = None, {}, None, False
        self.converter = None
        self.copy.setEnabled(False)
        self.export.setEnabled(False)
        self.note.setText('待检查正式结果；草稿、旧结果不能复制或导出。')
        self.code.clear()
        self.file_picker.clear()
        # Keep the full last matrix visible, explicitly stale; no partial write remains.

    def stop_scan(self, *_):
        self.timer.stop()
        if self.pixels.inspector:
            self.pixels.inspector.stop()
        self.pixels.update()
        self.location.setText('存储顺序可视化，不模拟 MCU 时序。')

    def _current(self):
        if self.snapshot is None or self.binding != (self.owner.session.session_id, self.owner.session.revision,
                                                     self.owner.session.selection):
            raise ValueError('输出检查已过期，请重新检查')
        if (self.owner.session.draft is not None or self.owner._creating or self.owner._image_element is not None
                or self.owner.advanced.changed):
            raise ValueError('存在未应用草稿，请处理后重新检查')
        validate_snapshot(self.snapshot, self.owner.session.document)
        if self.converter and hashlib.sha256(Path(self.converter[0]).read_bytes()).hexdigest() != self.converter[1]:
            raise ValueError('转换器已变化，请重新检查')
        return self.owner.session.document

    def check(self):
        if not self.owner._resolve_draft():
            return
        self.invalidate()
        try:
            target = self.target.currentData()
            ids = None
            if target in ('independent', 'bundle', 'u8g2') and not self.all_elements.isChecked():
                element = self.owner._selected_element()
                if element is None:
                    raise ValueError('请先选择一个库元素，或明确勾选全部库元素')
                ids = [element.id]
            self.snapshot = render_snapshot(self.owner.session.document,
                                            'independent' if target == 'u8g2' else target, ids)
            if target == 'u8g2' and (self.snapshot.element_kinds != ('text',) or self.snapshot.options['encoding'] != 'unicode'):
                raise ValueError('u8g2 需要单个文本元素和 Unicode 编码')
            self.binding = (self.owner.session.session_id, self.owner.session.revision, self.owner.session.selection)
            self.files = render_files(self.snapshot) if target != 'u8g2' else {}
            if target == 'u8g2':
                converter, _ = QFileDialog.getOpenFileName(self, '明确选择本地 bdfconv 转换器')
                if not converter:
                    self.invalidate()
                    return
                self._current()
                self.converter = (converter, hashlib.sha256(Path(converter).read_bytes()).hexdigest())
                snapshot, binding = self.snapshot, self.binding
                progress = QProgressDialog('正在转换正式字模…', '取消转换', 0, 0, self)
                progress.setWindowModality(Qt.WindowModality.WindowModal)
                progress.setMinimumDuration(0)
                progress.show()
                def cancelled():
                    QApplication.processEvents()
                    return progress.wasCanceled() or self.snapshot is None or self.binding != binding
                try:
                    with tempfile.TemporaryDirectory(prefix='v3-u8g2-preview-', dir=os.environ.get('PI_SCRATCH_DIR')) as work:
                        staged = Path(work) / (snapshot.symbol + '.c')
                        export_u8g2_snapshot(snapshot, staged, converter, current_document=self._current,
                                              cancel=cancelled, allow_warnings=True)
                        self.files = {staged.name: staged.read_bytes()}
                finally:
                    progress.close()
                    progress.deleteLater()
            self.record.blockSignals(True)
            self.record.clear()
            for index, record in enumerate(self.snapshot.records):
                self.record.addItem(f'{index}: {record.name} {record.key!r} {record.width}×{record.height} · {len(record.data)} bytes')
            self.record.blockSignals(False)
            self.change_record()
            names = [name for name in self.files if name.endswith(('.c', '.h', '.txt', '.asm', '.json'))]
            names.sort(key=lambda name: (not name.endswith('.c'), name))
            self.file_picker.addItems(names)
            c_index = next((i for i, name in enumerate(names) if name.endswith('.c')), -1)
            if c_index >= 0:
                self.file_picker.setCurrentIndex(c_index)
            self.note.setText('正式结果已检查。' + ('；'.join(self.snapshot.warnings) if self.snapshot.warnings else '无警告。') +
                              ('u8g2 代码为明确本地转换器的实际结果；扫描视图显示原始点阵字节。' if target == 'u8g2' else ''))
            self.copy.setEnabled(bool(self.files))
            self.export.setEnabled(True)
        except (ValueError, OSError, RuntimeError, subprocess.SubprocessError) as exc:
            self.invalidate()
            self.note.setText(str(exc))

    def change_record(self, *_):
        self.stop_scan()
        if self.snapshot is None:
            return
        index = self.record.currentIndex()
        if index < 0:
            return
        record = self.snapshot.records[index]
        self.pixels.inspector = ByteInspector(record, self.snapshot.layout)
        self.hex.setPlainText('\n'.join(f'{n:06X}: ' + ' '.join(f'{v:02X}' for v in record.data[n:n+16]) for n in range(0, len(record.data), 16)))
        self.pixels.update()

    def show_file(self, *_):
        data = self.files.get(self.file_picker.currentText(), b'')
        self.code.setPlainText(data.decode('utf-8'))

    def _confirm(self):
        self._current()
        if self.snapshot.warnings and not self.accepted:
            if QMessageBox.question(self, '确认本次输出警告', '\n'.join(self.snapshot.warnings),
                                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                    QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
                return False
            self._current()
            self.accepted = True
        return True

    def copy_code(self):
        try:
            if self._confirm():
                QApplication.clipboard().setText(self.files[self.file_picker.currentText()].decode('utf-8'))
        except (ValueError, OSError) as exc:
            self.invalidate()
            self.note.setText(str(exc))

    def export_files(self):
        try:
            if not self._confirm():
                return
            if self.target.currentData() == 'u8g2':
                output, _ = QFileDialog.getSaveFileName(self, '导出 u8g2 字体', self.snapshot.symbol + '.c', 'C (*.c)')
                if not output:
                    return
                if self.owner.project_path and Path(output).resolve() == Path(self.owner.project_path).resolve():
                    raise ValueError('导出不能覆盖项目源文件')
                self._current()
                protected = [self.converter[0]] + [s.path for s in self.snapshot.sources if hasattr(s, 'path')]
                payload = next(iter(self.files.values()))
                paths = commit_files({Path(output).name: payload}, Path(output).parent, check=self._current, protected=protected)
                paths = [Path(output)]
            else:
                directory = QFileDialog.getExistingDirectory(self, '导出目录')
                if not directory:
                    return
                if self.owner.project_path and any((Path(directory) / name).resolve() == Path(self.owner.project_path).resolve() for name in self.files):
                    raise ValueError('导出不能覆盖项目源文件')
                self._current()
                paths = export_snapshot(self.snapshot, directory, current_document=self._current, allow_warnings=True)
            self.owner.output.setText('\n'.join(str(p) for p in paths))
            self.note.setText('输出成功；项目未保存状态保持。')
        except (ValueError, OSError, RuntimeError, subprocess.SubprocessError) as exc:
            self.note.setText(str(exc))

    def toggle_scan(self):
        try:
            self._current()
        except (ValueError, OSError) as exc:
            self.invalidate()
            self.note.setText(str(exc))
            return
        if self.timer.isActive():
            self.timer.stop()
            return
        view = self.pixels.inspector
        if not view.active or view.position == len(view.record.data):
            view.start(self.mode.currentData())
        self.timer.start(self.rate.value())
        self.update_scan()

    def step(self):
        try:
            self._current()
        except (ValueError, OSError):
            self.invalidate()
            return
        view = self.pixels.inspector
        if not view.active:
            view.start(self.mode.currentData())
        if not view.step():
            self.timer.stop()
        self.update_scan()

    def update_scan(self):
        view = self.pixels.inspector
        value = f'0x{view.record.data[view.position]:02X}' if view.position < len(view.record.data) else '完成'
        self.location.setText(f'字节 {view.position}/{len(view.record.data)} = {value}；(x,y,存储位) {view.coordinates}')
        self.pixels.update()
