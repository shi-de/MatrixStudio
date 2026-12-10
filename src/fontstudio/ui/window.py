from __future__ import annotations
from copy import deepcopy
from dataclasses import asdict, replace
from pathlib import Path
import json
import threading
import uuid

from PySide6.QtCore import Qt, QThread, Signal, QTimer, QSignalBlocker
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (
    QMainWindow, QListWidgetItem, QPlainTextEdit, QLineEdit, QSpinBox,
    QCheckBox, QDoubleSpinBox, QDialog, QFileDialog, QMessageBox, QInputDialog,
)
from fontstudio.core.model import Project, Resource, ObjectDefinition, Layout, BuildResult, BuiltResource, is_text_kind, screen_profile_for
from fontstudio.core.engine import build_project, default_font, file_hash
from fontstudio.core.packing import pack, unpack, pixel_map
from fontstudio.core.screen_layout import object_bitmap
from fontstudio.project.storage import save_project, load_project, migration_report
from fontstudio.exporters.raw import render_bundle, export_bundle
from fontstudio.presets import PRESETS, save_preset, load_preset

from fontstudio.ui.workspace import WorkspaceMixin, STYLE
from fontstudio.ui.language import install_chinese, diagnostic
from fontstudio.ui.recovery import RecoveryMixin
from fontstudio.ui.image_preview import ImagePreviewJob


class Job(QThread):
    succeeded = Signal(object)
    failed = Signal(str)

    def __init__(self, function):
        super().__init__()
        self.function = function
        self.cancel_event = threading.Event()

    def run(self):
        try:
            self.succeeded.emit(self.function(self.cancel_event.is_set))
        except InterruptedError:
            self.failed.emit('任务已取消；已有导出文件保持不变。')
        except Exception as error:
            self.failed.emit(f'{type(error).__name__}: {error}')


class MainWindow(RecoveryMixin, WorkspaceMixin, QMainWindow):
    def __init__(self):
        super().__init__()
        install_chinese()
        self.setWindowTitle('字模工坊 · 离线嵌入式资源工作台')
        self.resize(1366, 850)
        self.setMinimumSize(1024, 700)
        self.setStyleSheet(STYLE)
        font = default_font()
        resource = ObjectDefinition(font_path=font, font_hash=file_hash(font) if font else '')
        self.project = Project(objects=[resource], preview_text=resource.text)
        self.project_path = None
        self.result = None
        self.dirty = False
        self.stale = True
        self.loading = False
        self._reselected_sources = set()
        self.current_resource_index = 0
        self.selected_object_id = resource.id
        self.selected_layout_instance_id = ''
        self.glyph_edit_target = None
        self.tool_mode = 'select'
        self.has_unapplied_properties = False
        self.generated_result_stale = True
        self.history = {}
        self.job = None
        self._image_preview_jobs = set()
        self._image_preview_job = None
        self._image_preview_request = 0
        self._image_preview_target = None
        self._image_preview_closing = False
        self._project_generation = 0
        self._job_generation = 0
        self._job_project_generation = None
        self.scan_timer = QTimer(self)
        self.scan_timer.setInterval(90)
        self.scan_timer.timeout.connect(self.scan_step)
        self.preview_timer = QTimer(self)
        self.preview_timer.setSingleShot(True)
        self.preview_timer.setInterval(550)
        self.preview_timer.timeout.connect(self.auto_generate)
        self.live_timer = QTimer(self)
        self.live_timer.setSingleShot(True)
        self.live_timer.setInterval(40)
        self.live_timer.timeout.connect(self.live_preview)
        self._live_renderer = None
        self._following_preview = False
        self._last_export_directory = ''
        self._make_toolbar()
        self._make_body()
        self.refresh_resources()
        self.load_fields()
        QTimer.singleShot(50, self.generate)


    @staticmethod
    def value(widget):
        if isinstance(widget, QPlainTextEdit):
            return widget.toPlainText()
        if isinstance(widget, QLineEdit):
            return widget.text()
        if isinstance(widget, QCheckBox):
            return widget.isChecked()
        if isinstance(widget, (QSpinBox, QDoubleSpinBox)):
            return widget.value()
        return widget.currentData()

    @staticmethod
    def set_value(widget, value):
        if isinstance(widget, QPlainTextEdit):
            widget.setPlainText(value)
        elif isinstance(widget, QLineEdit):
            widget.setText(value)
        elif isinstance(widget, QCheckBox):
            widget.setChecked(value)
        elif isinstance(widget, (QSpinBox, QDoubleSpinBox)):
            widget.setValue(value)
        else:
            widget.setCurrentIndex(widget.findData(value))

    def active_resource(self):
        if 0 <= self.current_resource_index < len(self.project.resources):
            return self.project.resources[self.current_resource_index]
        return None

    def active_built(self):
        resource = self.active_resource()
        return next((item for item in self.result.resources if item.resource.id == resource.id), None) if self.result and resource else None

    def active_glyph(self):
        built = self.active_built()
        index = self.glyphs.currentRow()
        return built.glyphs[index] if built and 0 <= index < len(built.glyphs) else None

    def mark_changed(self, *args):
        if self.loading:
            return
        self.dirty = True
        self.stale = True
        self.has_unapplied_properties = True
        self.generated_result_stale = True
        self.canvas.setEnabled(False)
        self.edit_controls.setEnabled(False)
        self.transform_controls.setEnabled(False)
        self.scan_timer.stop()
        self.state_label.setText('待更新')
        self.notice.setText('参数已变化，正在等待自动更新…' if self.auto_preview.isChecked() else '参数已变化，请点击左下方“生成 / 检查”。')
        self.export_info.setText('当前显示旧结果；更新并检查后可导出。')
        self.statusBar().showMessage(self.notice.text())
        self.update_screen()
        if self.auto_preview.isChecked() and not self.live_timer.isActive():
            self.live_timer.start()
        if self.auto_preview.isChecked():
            self.preview_timer.start()
        self.update_title()

    def live_preview(self):
        if not self.stale or self.job or not self.auto_preview.isChecked():
            return
        glyph, resource = self.active_glyph(), self.active_resource()
        if glyph is None or resource is None or not is_text_kind(resource.kind):
            return
        candidate = replace(resource, overrides={})
        for key, widget in self.rfields.items():
            setattr(candidate, key, self.value(widget))
        if (candidate.font_path != resource.font_path or candidate.font_index != resource.font_index
                or self._reselected_sources or candidate.text != resource.text):
            return
        if any(candidate.signature(key) != resource.signature(key) for key in resource.overrides):
            return
        try:
            from fontstudio.core.font_preview import FontPreview
            identity = (candidate.font_path, candidate.font_hash.lower(), candidate.font_index)
            if self._live_renderer is None or self._live_renderer.identity != identity:
                self._live_renderer = FontPreview(candidate)
            # Trial resources own their mappings; validated project data remain read-only.
            trial = self._live_renderer.render(candidate, glyph.key, self.project.encoding)
            if trial.errors:
                return
            preview = trial.resources[0].glyphs[0]
            if glyph.key in resource.overrides:
                preview.pixels = deepcopy(glyph.pixels)
            self.canvas.set_pixels(preview.pixels, preview.baseline)
            previous = self.result
            transient = replace(previous, resources=[
                replace(b, glyphs=[preview if g.key == glyph.key else g for g in b.glyphs])
                if b.resource.id == resource.id else b for b in previous.resources
            ])
            try:
                self.result = transient
                self.update_screen()
            finally:
                self.result = previous
            self.notice.setText('当前字实时试算 · 其他字等待整批生成；检查完成后才可编辑、复制和导出。')
        except (ValueError, OSError):
            return

    def update_title(self):
        self.setWindowTitle(f'{"● " if self.dirty else ""}{self.project.name} — 字模工坊')


    def _image_preview_token_current(self, token):
        request, project_generation, resource_id, path = token
        resource = self.active_resource()
        return (request == self._image_preview_request
                and project_generation == self._project_generation
                and resource is not None and resource.id == resource_id
                and resource.kind == 'image'
                and self.rfields['image_path'].text() == path)

    def _clear_image_preview(self, message):
        self.original.setPixmap(QPixmap())
        self.original.setText(message)

    def _invalidate_image_previews(self):
        self._image_preview_request += 1
        self._image_preview_target = None
        for job in tuple(self._image_preview_jobs):
            job.cancel()

    def request_image_preview(self, path, resource_id=None, *, force=False):
        path = str(path or '')
        target = (self._project_generation, resource_id or '', path)
        if not force and self._image_preview_target == target and self._image_preview_job is not None:
            return
        self._image_preview_request += 1
        request = self._image_preview_request
        token = (request, self._project_generation, resource_id or '', path)
        self._image_preview_target = target
        for pending in tuple(self._image_preview_jobs):
            pending.cancel()
        if not path:
            self._clear_image_preview('请选择图片' if resource_id else '当前为字体资源')
            return
        job = ImagePreviewJob(path)
        self._image_preview_jobs.add(job)
        self._image_preview_job = job

        def deliver_preview(data):
            if not self._image_preview_token_current(token):
                return
            width, height, raw = data
            image = QImage(raw, width, height, width * 4, QImage.Format.Format_RGBA8888).copy()
            self.original.setText('')
            self.original.setPixmap(QPixmap.fromImage(image))

        def deliver_error(message):
            if self._image_preview_token_current(token):
                self._clear_image_preview('图片预览失败，请重新选择图片')
                self.statusBar().showMessage(f'图片预览失败：{message}')

        def finished():
            self._image_preview_jobs.discard(job)
            if self._image_preview_job is job:
                self._image_preview_job = None
            job.deleteLater()
            if (self._image_preview_closing and not self._image_preview_jobs
                    and self.job is None):
                self._image_preview_closing = False
                QTimer.singleShot(0, self.close)

        job.succeeded.connect(deliver_preview)
        job.failed.connect(deliver_error)
        job.finished.connect(finished)
        job.start()

    def load_fields(self):
        self.loading = True
        resource = self.active_resource()
        widgets = list(self.rfields.values()) + list(self.lfields.values()) + list(self.effects_sliders.values()) + [
            self.crop, self.project_name, self.symbol, self.encoding, self.template,
            self.custom_template, self.screen_w, self.screen_h, self.preview_text,
            self.preview_follow, self.preview_target, self.size_preset,
        ]
        blockers = [QSignalBlocker(widget) for widget in widgets]
        try:
            if resource:
                for key, widget in self.rfields.items():
                    self.set_value(widget, getattr(resource, key))
                self.crop.setText(','.join(map(str, resource.crop)) if resource.crop else '')
                self.font_group.setVisible(is_text_kind(resource.kind))
                self.font_import_button.setVisible(is_text_kind(resource.kind))
                self.image_group.setVisible(resource.kind == 'image')
                self.image_import_button.setVisible(resource.kind == 'image')
                self.font_details.setVisible(is_text_kind(resource.kind))
                self.size_preset.setCurrentIndex(next((i for i in range(self.size_preset.count()) if self.size_preset.itemData(i) == (resource.width, resource.height)), 0))
                self.canvas_tabs.setTabVisible(1, resource.kind == 'image')
                self.image_details.setVisible(resource.kind == 'image')
                self.update_font_display()
                self.request_image_preview(resource.image_path if resource.kind == 'image' else '', resource.id if resource.kind == 'image' else None)
                for key, slider in self.effects_sliders.items():
                    value = getattr(resource, key)
                    slider.setValue(round(value * 20) if key == 'smoothing' else value)
            for key, widget in self.lfields.items():
                self.set_value(widget, getattr(self.project.layout, key))
            for widget, value in [(self.project_name, self.project.name), (self.symbol, self.project.symbol), (self.encoding, self.project.encoding), (self.template, self.project.template), (self.custom_template, self.project.custom_template), (self.screen_w, self.project.screen_width), (self.screen_h, self.project.screen_height), (self.preview_text, self.project.preview_text)]:
                self.set_value(widget, value)
            self.preview_follow.setChecked(bool(resource and self.project.preview_text == resource.text))
            self.preview_target.setCurrentIndex(2 if self.project.screen_layout_enabled else 0)
            self.custom_template.setVisible(self.template.currentData() == 'custom')
        finally:
            del blockers
            self.loading = False

    def sync_fields(self):
        resource = self.active_resource()
        if not resource:
            return True
        candidate = deepcopy(resource)
        try:
            for key, widget in self.rfields.items():
                setattr(candidate, key, self.value(widget))
            candidate.crop = [int(v.strip()) for v in self.crop.text().split(',')] if self.crop.text().strip() else None
            if candidate.crop is not None and len(candidate.crop) != 4:
                raise ValueError('裁剪框需要四个整数：左、上、右、下')
            source_changed = False
            for kind in ('font', 'image'):
                path_key, hash_key = f'{kind}_path', f'{kind}_hash'
                if getattr(candidate, path_key) != getattr(resource, path_key) or path_key in self._reselected_sources:
                    path = getattr(candidate, path_key)
                    setattr(candidate, hash_key, file_hash(path) if path else '')
                    source_changed = True
            if source_changed and hasattr(candidate, 'source_status'):
                candidate.source_status = 'valid'
            changed_overrides = [key for key in resource.overrides if candidate.signature(key) != resource.signature(key)]
            if changed_overrides:
                answer = QMessageBox.question(self, '参数与手工修改不匹配', '字体、尺寸或处理参数已改变。\n选择“是”：丢弃旧手工修改并重新取模。\n选择“否”：保留为失效覆盖层，检查时将阻止导出。\n选择“取消”：撤销本次参数更改。', QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No | QMessageBox.StandardButton.Cancel, QMessageBox.StandardButton.Cancel)
                if answer == QMessageBox.StandardButton.Cancel:
                    self.load_fields()
                    return False
                if answer == QMessageBox.StandardButton.Yes:
                    for key in changed_overrides:
                        candidate.overrides.pop(key, None)
            self.project.resources[self.current_resource_index] = candidate
            self.project.layout = Layout(**{key: self.value(widget) for key, widget in self.lfields.items()})
            self.project.name = self.project_name.text()
            self.project.symbol = self.symbol.text()
            self.project.encoding = self.encoding.currentData()
            self.project.template = self.template.currentData()
            self.project.custom_template = self.custom_template.toPlainText()
            self.project.preview_text = self.preview_text.toPlainText()
            self._reselected_sources.clear()
            self.update_font_display()
            self.has_unapplied_properties = False
            return True
        except Exception as error:
            self.error(str(error))
            return False

    def refresh_resources(self):
        self.loading = True
        self.resources.blockSignals(True)
        self.resources.clear()
        reference_counts = {resource.id: 0 for resource in self.project.resources}
        for instance in self.project.screen_items:
            reference_counts[instance.object_id] = reference_counts.get(instance.object_id, 0) + 1
        for resource in self.project.resources:
            kind = '文字' if is_text_kind(resource.kind) else '图片'
            summary = resource.text.replace('\n', ' ')[:18] if is_text_kind(resource.kind) else Path(resource.image_path).name
            built = next((entry for entry in self.result.resources if entry.resource.id == resource.id), None) if self.result else None
            bitmap = object_bitmap(built)
            dimensions = f'{bitmap.width}×{bitmap.height}' if bitmap else f'{resource.width}×{resource.height}'
            status_value = getattr(resource, 'source_status', 'unknown')
            status_labels = {'missing': '源文件缺失', 'changed': '源文件已变化'}
            status = f' · ⚠{status_labels[status_value]}' if status_value in status_labels else ''
            item = QListWidgetItem(f'{kind}  {resource.name} · {dimensions} · 引用 {reference_counts.get(resource.id, 0)}' + (f' · {summary}' if summary else '') + status)
            item.setData(Qt.ItemDataRole.UserRole, resource.id)
            item.setToolTip(f'{resource.name} · {kind} · {summary or "无摘要"} · 布局引用 {reference_counts.get(resource.id, 0)} 次')
            self.resources.addItem(item)
        self.resources.setCurrentRow(self.current_resource_index)
        self.resources.blockSignals(False)
        self.loading = False
        self.filter_objects()
    def filter_objects(self, *args):
        query = self.object_search.text().strip().lower()
        kind = self.object_kind_filter.currentData()
        for index, resource in enumerate(self.project.resources):
            haystack = ' '.join((resource.name, resource.text, resource.image_path)).lower()
            matches = (not query or query in haystack) and (kind == 'all' or (resource.kind if resource.kind != 'font' else 'text') == kind)
            item = self.resources.item(index)
            if item is not None:
                item.setHidden(not matches)

    def edit_selected_resource(self, item=None):
        if item is not None:
            row = self.resources.row(item)
            if row >= 0:
                self.select_resource(row)
        resource = self.active_resource()
        if resource is None:
            return
        target = self.rfields['text'] if is_text_kind(resource.kind) else self.rfields['image_path']
        self.property_scroll.ensureWidgetVisible(target)
        target.setFocus()
        self.statusBar().showMessage(f'正在编辑对象“{resource.name}”；修改后生成才会写回。')

    def duplicate_resource(self):
        resource = self.active_resource()
        if resource is None:
            return
        duplicate = deepcopy(resource)
        duplicate.id = 'o' + uuid.uuid4().hex[:16]
        duplicate.name = f'{resource.name} 副本'
        self.project.resources.insert(self.current_resource_index + 1, duplicate)
        self.current_resource_index += 1
        self.selected_object_id = duplicate.id
        self.refresh_resources()
        self.load_fields()
        self.mark_changed()
        self.populate_glyphs()

    def rename_resource(self):
        resource = self.active_resource()
        if resource is None:
            return
        name, accepted = QInputDialog.getText(self, '重命名对象', '对象名称：', text=resource.name)
        if accepted and name.strip() and name.strip() != resource.name:
            resource.name = name.strip()
            self.refresh_resources()
            self.mark_changed()

    def select_resource(self, index):
        """Selection is read-only: load inspector state without writing any object."""
        if self.loading or index < 0 or index >= len(self.project.resources):
            return
        if index != self.current_resource_index and getattr(self, '_animation_preview_active', False):
            self.stop_layout_animation_preview()
        self._invalidate_image_previews()
        self.current_resource_index = index
        self.selected_object_id = self.project.resources[index].id
        self.load_fields()
        self.populate_glyphs()

    def _new_object_from_controls(self, kind, *, text='', image_path=''):
        values = asdict(ObjectDefinition())
        values.update({key: self.value(widget) for key, widget in self.creator_fields.items()})
        values['id'] = 'o' + uuid.uuid4().hex[:16]
        values['kind'] = kind
        values['text'] = text if kind == 'text' else ''
        values['extra_text'] = ''
        values['overrides'] = {}
        values['glyph_settings'] = {}
        values['generated_pixels'] = {}
        values['source_status'] = 'valid'
        if kind == 'image':
            values['image_path'] = image_path
            values['image_hash'] = file_hash(image_path)
            values['font_path'] = values['font_hash'] = ''
            values['name'] = Path(image_path).stem or '图片对象'
        else:
            font_path = self.creator_font_path.text().strip()
            if not font_path or not Path(font_path).is_file():
                raise ValueError('请选择有效的字体文件。')
            values['font_path'] = font_path
            values['font_hash'] = file_hash(font_path)
            values['image_path'] = values['image_hash'] = ''
            values['name'] = (text.replace('\n', ' ')[:20] or '文字对象')
        return ObjectDefinition(**values)

    def add_text_object(self):
        text = self.creator_text.toPlainText()
        if not text:
            self.error('请输入要创建的完整文字内容。')
            return
        try:
            resource = self._new_object_from_controls('text', text=text)
        except (OSError, ValueError) as error:
            self.error(str(error))
            return
        self.project.resources.append(resource)
        self.current_resource_index = len(self.project.resources) - 1
        self.selected_object_id = resource.id
        self.creator_text.clear()
        self.refresh_resources()
        self.load_fields()
        self.mark_changed()
        self.populate_glyphs()

    def choose_creator_font(self):
        path, _ = QFileDialog.getOpenFileName(self, '选择新文字对象字体', 'C:/Windows/Fonts', '字体 (*.ttf *.otf *.ttc)')
        if path:
            self.creator_font_path.setText(path)

    def choose_creator_image(self):
        path, _ = QFileDialog.getOpenFileName(self, '选择待添加图片', '', '图片 (*.png *.bmp *.jpg *.jpeg)')
        if path:
            self.creator_image_path.setText(path)

    def add_image_object(self):
        path = self.creator_image_path.text().strip()
        if not path or not Path(path).is_file():
            self.error('请先选择有效的图片文件。')
            return
        resource = self._new_object_from_controls('image', image_path=path)
        self.project.resources.append(resource)
        self.current_resource_index = len(self.project.resources) - 1
        self.selected_object_id = resource.id
        self.creator_image_path.clear()
        self.refresh_resources()
        self.load_fields()
        self.mark_changed()
        self.populate_glyphs()

    def edit_selected_object(self, item=None):
        if item is not None:
            self.glyphs.setCurrentItem(item)
        glyph = self.active_glyph()
        self.glyph_edit_target = (self.active_resource().id, glyph.key) if glyph else None
        self.canvas_tabs.setCurrentIndex(0)

    def add_resource(self, kind):

        font = default_font()
        resource = ObjectDefinition(id='o'+uuid.uuid4().hex[:16], kind='text' if kind == 'font' else kind,
                                    name='新文字对象' if kind == 'font' else '新图片对象',
                                    font_path=font if kind == 'font' else '',
                                    font_hash=file_hash(font) if kind == 'font' and font else '')
        self.project.resources.append(resource)
        self.current_resource_index = len(self.project.resources)-1
        self.selected_object_id = resource.id
        self.refresh_resources()
        self.load_fields()
        self.mark_changed()
        self.populate_glyphs()

    def delete_resource(self):
        resource = self.active_resource()
        if resource is None:
            return
        references = [item for item in self.project.screen_items if item.object_id == resource.id]
        message = '删除当前对象及其手工修改？'
        if references:
            message = f'当前对象被 {len(references)} 个布局实例引用。继续将同时删除对象及其全部布局实例；不会保留失效引用。'
        if QMessageBox.question(self, '删除对象', message, QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel, QMessageBox.StandardButton.Cancel) != QMessageBox.StandardButton.Yes:
            return
        deleted_id = resource.id
        self._invalidate_image_previews()
        self.project.screen_items = [item for item in self.project.screen_items if item.object_id != deleted_id]
        self.project.resources.pop(self.current_resource_index)
        if self.result:
            self.result.resources = [built for built in self.result.resources if built.resource.id != deleted_id]
        self.current_resource_index = min(self.current_resource_index, len(self.project.resources) - 1)
        self.selected_object_id = self.project.resources[self.current_resource_index].id if self.project.resources else ''
        self.refresh_resources()
        self.load_fields()
        self.mark_changed()
        self.populate_glyphs()

    def choose_font(self):
        path, _ = QFileDialog.getOpenFileName(self, '选择字体文件', 'C:/Windows/Fonts', '字体 (*.ttf *.otf *.ttc)')
        if path:
            self.rfields['font_path'].setText(path)
            self._reselected_sources.add('font_path')
            self.update_font_display()
            self.mark_changed()

    def system_font_selected(self, index):
        path = self.system_fonts.itemData(index)
        if path:
            self.rfields['font_path'].setText(path)
            self._reselected_sources.add('font_path')
            self.update_font_display()
            self.mark_changed()

    def choose_image(self):
        path, _ = QFileDialog.getOpenFileName(self, '导入图片', '', '图片 (*.png *.bmp *.jpg *.jpeg)')
        if path:
            self.rfields['image_path'].setText(path)
            self._reselected_sources.add('image_path')
            self.request_image_preview(path, self.active_resource().id, force=True)
            self.mark_changed()

    def import_text(self):
        path, _ = QFileDialog.getOpenFileName(self, '导入 UTF-8 文本', '', '文本 (*.txt);;全部文件 (*)')
        if path:
            try:
                self.rfields['text'].setPlainText(Path(path).read_text(encoding='utf-8-sig'))
            except Exception as error:
                self.error(str(error))

    def apply_preset(self, index):
        layout = deepcopy(list(PRESETS.values())[index])
        self.loading = True
        for key, widget in self.lfields.items():
            self.set_value(widget, getattr(layout, key))
        self.loading = False
        self.mark_changed()

    def save_layout_preset(self):
        path, _ = QFileDialog.getSaveFileName(self, '保存布局预设', 'layout.json', 'JSON (*.json)')
        if path:
            try:
                save_preset(path, Layout(**{key: self.value(w) for key, w in self.lfields.items()}))
            except Exception as error:
                self.error(str(error))

    def open_layout_preset(self):
        path, _ = QFileDialog.getOpenFileName(self, '载入布局预设', '', 'JSON (*.json)')
        if path:
            try:
                layout = load_preset(path)
                self.loading = True
                for key, widget in self.lfields.items():
                    self.set_value(widget, getattr(layout, key))
                self.loading = False
                self.mark_changed()
            except Exception as error:
                self.loading = False
                self.error(str(error))

    def run_job(self, function, done, message):
        if self.job:
            return
        self.stop_layout_animation_preview()
        self.scan_timer.stop()
        self.canvas.highlight = set()
        self.canvas.update()
        self.live_timer.stop()
        self.preview_timer.stop()
        self.cancel_action.setVisible(True)
        self.cancel_button.show()
        self.state_label.setText('处理中…')
        self.screen.drop_enabled = self.layout_canvas.drop_enabled = False
        for action in self.actions:
            action.setEnabled(False)
        self.cancel_button.setEnabled(True)
        self.statusBar().showMessage(message)
        self.log.appendPlainText(message)
        self._job_generation += 1
        generation = self._job_generation
        project_generation = self._project_generation
        self._job_project_generation = project_generation
        self.job = Job(function)

        def deliver_result(value):
            if generation == self._job_generation and project_generation == self._project_generation:
                done(value)

        def deliver_error(error):
            if generation == self._job_generation and project_generation == self._project_generation:
                self.error(error)

        self.job.succeeded.connect(deliver_result)
        self.job.failed.connect(deliver_error)
        self.job.finished.connect(self.job_finished)
        self.job.start()

    def job_finished(self):
        # Clear the job first: every enabled state below must be computed as idle.
        job, self.job = self.job, None
        completed_project_generation = self._job_project_generation
        self._job_project_generation = None
        if job is not None:
            job.deleteLater()
        self.body.setEnabled(True)
        for action in self.actions:
            action.setEnabled(True)
        self.cancel_button.setEnabled(False)
        self.show_glyph()
        self.update_screen()
        self.cancel_action.setVisible(False)
        self.cancel_button.hide()
        if completed_project_generation != self._project_generation:
            # A project was installed while a cancellable task was winding down.
            QTimer.singleShot(0, self.generate)

    def cancel_job(self):
        if self.job:
            self.job.cancel_event.set()
            self.statusBar().showMessage('正在取消，请等待当前处理步骤结束…')

    def generate(self):
        self.preview_timer.stop()
        if self.job or not self.sync_fields():
            return
        if all(is_text_kind(r.kind) and not (r.text + r.extra_text) for r in self.project.resources):
            self.generated(BuildResult([BuiltResource(deepcopy(r)) for r in self.project.resources]))
            return
        snapshot = deepcopy(self.project)
        self.run_job(lambda cancel: build_project(snapshot, cancel=cancel), self.generated, '正在生成字形、检查缺字与数据布局…')

    def generated(self, result):
        self.result = result
        self.stale = False
        self.generated_result_stale = False
        self.history.clear()
        self.refresh_resources()
        self.populate_glyphs()
        self.refresh_outputs()
        if not result.errors and not any(built.glyphs for built in result.resources):
            self.state_label.setText('等待输入')
            self.notice.setText('输入需要取模的文字，或导入图片开始。不会自动添加任何字符。')
            self.statusBar().showMessage('就绪 · 空白项目 · 本地离线处理')
            return
        if result.errors:
            self.reveal_output(self.issues)
        warnings = sum(issue.severity == 'warning' for issue in result.issues)
        self.state_label.setText(f'{len(result.errors)} 个错误' if result.errors else (f'{warnings} 项警告' if warnings else '检查通过'))
        self.notice.setText('有错误，请查看检查结果后修复。' if result.errors else (f'有 {warnings} 项警告，导出前请核对。' if warnings else '预览已更新，可编辑当前字形或直接导出。'))
        if any(i.code in ('stale_override', 'orphan_override', 'override_dimensions') for i in result.errors):
            self.notice.setText('手工修改需要确认：点击数据面板“处理修改冲突…”，可保留像素或仅重新取模冲突字。')
        self.statusBar().showMessage(f'生成完成 · {len(result.errors)} 个错误 · {warnings} 项警告')

    def populate_glyphs(self):
        current = self.glyphs.currentItem()
        previous_key = current.data(Qt.ItemDataRole.UserRole) if current else None
        self.glyphs.blockSignals(True)
        self.glyphs.clear()
        built = self.active_built()
        selected = 0
        if built:
            for index, glyph in enumerate(built.glyphs):
                label = '空格' if glyph.key == ' ' else glyph.key
                item = QListWidgetItem(self.glyph_icon(glyph), label)
                item.setData(Qt.ItemDataRole.UserRole, glyph.key)
                item.setToolTip(f'{label} · U+{glyph.codepoint:04X} · {glyph.width}×{glyph.height} · 字距 {glyph.advance}')
                self.glyphs.addItem(item)
                if glyph.key == previous_key:
                    selected = index
        self.glyphs.blockSignals(False)
        self.glyphs.setCurrentRow(selected if self.glyphs.count() else -1)
        self.filter_glyphs()
        self.show_glyph()

    def show_glyph(self, *args):
        self.scan_timer.stop()
        self.live_timer.stop()
        self.scan_button.setText('扫描顺序')
        glyph = self.active_glyph()
        self.canvas.set_pixels(glyph.pixels if glyph else [[0]*16 for _ in range(16)], glyph.baseline if glyph else None)
        self.canvas.empty_message = '' if glyph else ('没有匹配的字形' if self.glyph_search.text() else '在左侧输入文字\n生成后在这里编辑像素')
        self.canvas.setEnabled(self.can_edit_glyph())
        self.edit_controls.setEnabled(self.can_edit_glyph())
        self.transform_controls.setEnabled(self.can_edit_glyph())
        self.editor_title.setText(f'正在编辑：{"空格" if glyph.key == " " else glyph.key}  ·  {glyph.width}×{glyph.height} px' if glyph else ('没有匹配的字形' if self.glyph_search.text() else '输入文字，开始取模'))
        self.glyph_adjust_button.setEnabled(glyph is not None and is_text_kind(self.active_resource().kind) and not self.stale)
        self.glyph_adjust_input_button.setEnabled(glyph is not None and is_text_kind(self.active_resource().kind) and not self.stale)
        if glyph and glyph.key in self.active_resource().glyph_settings:
            self.editor_title.setText(self.editor_title.text() + ' · 已独立调节')
        self.position_label.setText('左键画点 · 右键擦除 · 操作仅作用于当前字形 / 选区')
        self.update_bytes()
        self.update_screen()

    def update_bytes(self):
        self.byte_list.blockSignals(True)
        self.byte_list.clear()
        glyph = self.active_glyph()
        if glyph:
            data = pack(glyph.pixels, self.project.layout)
            for index, byte in enumerate(data):
                item = QListWidgetItem(f'{index:04X}\n{byte:02X}')
                item.setToolTip(f'字节 {index} = 0x{byte:02X} = {byte:08b}')
                self.byte_list.addItem(item)
        self.byte_list.blockSignals(False)

    def locate_pixel(self, x, y):
        glyph = self.active_glyph()
        if not glyph:
            return
        byte, bit = pixel_map(glyph.width, glyph.height, self.project.layout)[(x, y)]
        self.position_label.setText(f'像素 ({x}, {y})  →  字节 {byte} / 0x{byte:04X}  ·  位 {bit}  |  左键绘制，右键擦除')
        self.byte_list.blockSignals(True)
        self.byte_list.setCurrentRow(byte)
        self.byte_list.blockSignals(False)

    def locate_byte(self, index):
        glyph = self.active_glyph()
        if glyph and index >= 0:
            self.canvas.highlight = {point for point, (byte, bit) in pixel_map(glyph.width, glyph.height, self.project.layout).items() if byte == index}
            self.canvas.update()

    def toggle_scan(self):
        if self.scan_timer.isActive():
            self.scan_timer.stop()
            self.scan_button.setText('扫描顺序')
            self.canvas.highlight = set()
            self.canvas.update()
        elif self.active_glyph() and not self.stale:
            self._scan_index = 0
            self.scan_timer.start()
            self.scan_button.setText('停止扫描')

    def scan_step(self):
        glyph = self.active_glyph()
        if not glyph:
            return
        mapping = pixel_map(glyph.width, glyph.height, self.project.layout)
        order = sorted(mapping, key=lambda p: (mapping[p][0], mapping[p][1] if self.project.layout.bit_order == 'lsb' else -mapping[p][1]))
        point = order[self._scan_index % len(order)]
        self.canvas.highlight = {point}
        self.canvas.update()
        self.locate_pixel(*point)
        self._scan_index += 1

    def edit_pixels(self, pixels, record=True):
        glyph, resource = self.active_glyph(), self.active_resource()
        if not self.can_edit_glyph():
            return
        key = (resource.id, glyph.key)
        history = self.history.setdefault(key, {'undo': [], 'redo': []})
        if record:
            history['undo'].append(deepcopy(glyph.pixels))
            history['redo'].clear()
        glyph.pixels = deepcopy(pixels)
        resource.overrides[glyph.key] = {'signature': resource.signature(glyph.key), 'pixels': deepcopy(pixels)}
        self.active_built().resource = deepcopy(resource)
        if self.canvas.pixels != pixels:
            self.canvas.set_pixels(pixels, glyph.baseline)
        self.canvas._raster = None
        self.canvas.update()
        if self.glyphs.currentItem():
            self.glyphs.currentItem().setIcon(self.glyph_icon(glyph))
        self.dirty = True
        self.update_title()
        self.update_bytes()
        self.refresh_outputs()

    def clear_overrides(self):
        resource = self.active_resource()
        if resource and resource.overrides:
            if QMessageBox.question(self, '清除手工覆盖层', '清除当前资源的全部手工修改（包括失效和孤立覆盖层）并重新生成？') == QMessageBox.StandardButton.Yes:
                resource.overrides.clear()
                self.dirty = True
                self.mark_changed()
                self.generate()

    def transform(self, operation):
        if self.can_edit_glyph():
            self.canvas_tabs.setCurrentIndex(0)
            before = deepcopy(self.canvas.pixels)
            self.canvas.transform(operation)
            if before == self.canvas.pixels:
                self.statusBar().showMessage('操作已执行，像素没有变化：当前区域可能为空白或具有对称性。')
            else:
                self.statusBar().showMessage(f'已修改当前字形“{self.active_glyph().key}”，预览和代码已同步更新。')

    def layout_history_focused(self):
        focus = self.focusWidget()
        return (focus in (self.screen, self.layout_canvas)
                or (focus is not None and self.layout_controls.isAncestorOf(focus)))

    def undo(self):
        if self.layout_history_focused():
            self.undo_layout()
        else:
            self.history_step('undo', 'redo')

    def redo(self):
        if self.layout_history_focused():
            self.redo_layout()
        else:
            self.history_step('redo', 'undo')

    def history_step(self, source, target):
        glyph, resource = self.active_glyph(), self.active_resource()
        if not self.can_edit_glyph():
            return
        history = self.history.get((resource.id, glyph.key))
        if history and history[source]:
            history[target].append(deepcopy(glyph.pixels))
            self.edit_pixels(history[source].pop(), record=False)

    def reset_glyph(self):
        resource, glyph = self.active_resource(), self.active_glyph()
        if resource and glyph and glyph.key in resource.overrides:
            if QMessageBox.question(self, '恢复原始字形', '移除当前字形的手工覆盖层并重新生成？') == QMessageBox.StandardButton.Yes:
                del resource.overrides[glyph.key]
                self.dirty = True
                self.generate()

    def preview_changed(self):
        if not self.loading:
            if not self._following_preview:
                self.preview_follow.blockSignals(True)
                self.preview_follow.setChecked(False)
                self.preview_follow.blockSignals(False)
            self.project.preview_text = self.preview_text.toPlainText()
            self.dirty = True
            self.update_title()
            self.update_screen()

    def update_screen(self, *args):
        if not hasattr(self, 'screen'):
            return
        width, height = self.screen_w.value(), self.screen_h.value()
        built = self.active_built()
        missing = set()
        clipped = False
        glyph = self.active_glyph()
        layout_mode = self.preview_target.currentIndex() == 0
        for widget in (self.preview_align, self.preview_text, self.preview_follow):
            widget.setVisible(layout_mode)
            widget.setEnabled(layout_mode)
        for widget in (self.screen_w, self.screen_h):
            widget.setEnabled(self.preview_target.currentIndex() != 1)
        self.screen.layout_enabled = False
        self.update_layout_scene(width, height)
        if self.preview_target.currentIndex() == 2:
            return
        if self.preview_target.currentIndex() == 1:
            pixels = unpack(pack(glyph.pixels, self.project.layout), glyph.width, glyph.height, self.project.layout) if glyph else [[0]]
            self.screen.set_pixels(pixels)
            self.screen_info.setText((f'当前字形 · {glyph.width}×{glyph.height} px · 方形像素' if glyph else '没有选中字形') + (' · 旧结果待更新' if self.stale else ''))
            self.include_preview_button.hide()
            return
        pixels = [[0]*width for _ in range(height)]
        if built:
            glyphs = {item.key: item for item in built.glyphs}
            if built.resource.kind == 'image' and built.glyphs:
                lines = [[built.glyphs[0]]]
            else:
                lines = []
                for line in self.preview_text.toPlainText().splitlines():
                    row, row_width = [], 0
                    for char in line:
                        if char not in glyphs:
                            missing.add(char)
                            continue
                        item = glyphs[char]
                        if row and row_width+item.advance > width:
                            lines.append(row)
                            row, row_width = [], 0
                        row.append(item)
                        row_width += item.advance
                    lines.append(row)
            y = 0
            for row in lines:
                row_width = sum(item.advance for item in row)
                x = [0, (width-row_width)//2, width-row_width][self.preview_align.currentIndex()]
                for item in row:
                    decoded = unpack(pack(item.pixels, self.project.layout), item.width, item.height, self.project.layout)
                    for py, prow in enumerate(decoded):
                        for px, on in enumerate(prow):
                            if on:
                                if 0 <= x+px < width and 0 <= y+py < height:
                                    pixels[y+py][x+px] = 1
                                else:
                                    clipped = True
                    x += item.advance
                y += max((item.height for item in row), default=built.resource.height)+2
        self.screen.set_pixels(pixels)
        self.screen_info.setText(f'{width}×{height} px · 等比显示 · {(width*height+7)//8} B' + (' · 缺字：'+''.join(sorted(missing)) if missing else '') + (' · 超出屏幕' if clipped else '') + (' · 旧结果待更新' if self.stale else ''))
        self.include_preview_button.setVisible(bool(missing))

    def refresh_outputs(self):
        if not self.result:
            return
        self.recovery_button.setVisible(bool(self.conflicting_overrides()))
        self.issues.setPlainText('\n\n'.join(diagnostic(issue) for issue in self.result.issues) or '检查通过：未发现缺字、裁切或编码问题。')
        if not self.result.errors and not any(built.glyphs for built in self.result.resources):
            self.code.clear()
            self.code.setPlaceholderText('生成字模后，逐字 C 数组会显示在这里。')
            self.summary.setText('空白工作区  ·  尚未生成字形  ·  本地离线处理')
            self.export_info.setText('输入文字并生成后，可复制 C 数组或导出文件。')
            self.issues.clear()
            self.update_screen()
            return
        try:
            per_glyph = self.export_target.currentIndex() == 2
            snippet_project = deepcopy(self.project)
            snippet_project.screen_layout_enabled = False
            snippet_project.screen_items = []
            array_mode = {3: 'page', 4: 'parts'}.get(self.export_target.currentIndex())
            if array_mode:
                from fontstudio.exporters.page_arrays import render_page_arrays
                bundle = render_page_arrays(self.project, self.result, array_mode)
            else:
                bundle = render_bundle(snippet_project, self.result, per_glyph=True)
            source = next((data for name, data in bundle.items() if name.endswith('.c')), b'')
            snippet = source.decode('utf-8').replace(f'#include "{self.project.symbol}.h"', '' if self.project.template == 'c51' else '#include <stdint.h>')
            self.code.setPlainText(snippet)
            raw = sum(len(data) for name, data in bundle.items() if name.endswith('.bin'))
            count = sum(len(item.glyphs) for item in self.result.resources)
            self.summary.setText(f'{len(self.result.resources)} 个资源  ·  {count} 个字形 / 图标  ·  位图数据 {raw:,} B  ·  本地离线处理')
            self.export_info.setText(f'将生成 .h / .c / .bin / .json · 位图 {raw:,} B' + (f' · {count} 个独立数组' if per_glyph else '') + (' · 含 _layout.h 坐标表' if self.project.screen_layout_enabled else ''))
            if array_mode:
                self.summary.setText(f'{self.project.screen_width}×{self.project.screen_height} 页面 · {len(self.project.screen_items)} 个布局实例 · 静态 C 数组')
                self.export_info.setText('仅导出一个 .c 文件：' + ('整页单一数组，屏外像素已裁剪。' if array_mode == 'page' else '每个布局实例独立数组，注释像素坐标。'))
            if self.project.screen_layout_enabled:
                from fontstudio.core.screen_layout import compose_layout
                composition = compose_layout(self.project, self.result)
                if composition.missing:
                    self.export_info.setText('布局引用缺失，已阻止布局导出；字模 C 数组仍可复制。')
                elif composition.clipped:
                    self.export_info.setText(self.export_info.text() + ' · 部分元素超屏')
        except Exception as error:
            self.code.setPlainText(f'导出已阻止：{error}')
            self.export_info.setText(f'导出已阻止：{error}')
            self.summary.setText(f'检查发现 {len(self.result.errors)} 个错误，修复后再导出。')
        self.update_screen()

    @staticmethod
    def validate_export_sources(project, cancel):
        for resource in project.resources:
            if cancel():
                raise InterruptedError()
            if is_text_kind(resource.kind) and not (resource.text + resource.extra_text):
                continue
            path = resource.font_path if is_text_kind(resource.kind) else resource.image_path
            expected = resource.font_hash if is_text_kind(resource.kind) else resource.image_hash
            try:
                valid = bool(expected) and file_hash(path).lower() == expected.lower()
            except OSError as exc:
                raise ValueError(f'源文件无法读取，请重新选择并生成：{resource.name}') from exc
            if not valid:
                raise ValueError(f'源文件内容已改变，请重新选择并生成：{resource.name}')
        if cancel():
            raise InterruptedError()

    def export(self, per_glyph=False, array_mode=None):
        if self.stale or not self.result:
            self.error('请先生成并检查当前参数。')
            return
        if self.result.errors:
            self.error('存在错误，已阻止导出。请查看“检查结果”。')
            return
        if not any(built.glyphs for built in self.result.resources):
            self.error('请先输入文字或导入图片，再生成字模。')
            return
        if array_mode and (not self.project.screen_layout_enabled or not self.project.screen_items):
            self.error('请先在 OLED 自由布局中加入元素，再导出页面数组。')
            return
        if self.project.screen_layout_enabled:
            from fontstudio.core.screen_layout import compose_layout
            composition = compose_layout(self.project, self.result)
            if composition.missing:
                self.error('OLED 布局引用缺失，请删除或重新加入对应元素后再导出。')
                return
            clip_note = ('整页数组会裁剪屏幕外的像素。仍然继续？' if array_mode == 'page'
                         else '部分元素超出屏幕。数组保留原位图与坐标，显示时需要裁剪。仍然继续？')
            if composition.clipped and QMessageBox.question(self, '布局超出屏幕', clip_note, QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
                return
        warnings = [i for i in self.result.issues if i.severity == 'warning']
        if warnings and QMessageBox.question(self, '带警告导出', f'有 {len(warnings)} 项警告。请先查看检查结果。仍然继续导出？') != QMessageBox.StandardButton.Yes:
            return
        directory = QFileDialog.getExistingDirectory(self, '选择导出目录', self._last_export_directory)
        if not directory:
            return
        self._last_export_directory = directory
        existing = ([Path(directory) / f'{self.project.symbol}_{array_mode}.c'] if array_mode
                    else list(Path(directory).glob(self.project.symbol+'.*')) + list(Path(directory).glob(self.project.symbol+'_layout.h')))
        existing = [path for path in existing if path.exists()]
        if existing and QMessageBox.question(self, '覆盖已有资源', '导出目录存在同名资源，确认覆盖？') != QMessageBox.StandardButton.Yes:
            return
        project, result = deepcopy(self.project), deepcopy(self.result)
        def task(cancel):
            self.validate_export_sources(project, cancel)
            return export_bundle(project, result, directory, cancel=cancel, per_glyph=per_glyph, array_mode=array_mode)
        self.run_job(task, self.exported, '正在校验并导出数组…' if array_mode else '正在校验并导出 C、二进制和资源清单…')

    def exported(self, paths):
        self.log.appendPlainText('导出完成：\n'+'\n'.join(map(str, paths)))
        self.statusBar().showMessage(f'导出完成 · {len(paths)} 个文件')
        self.reveal_output(self.log)
        self.notice.setText(f'已导出 {len(paths)} 个文件：{paths[0].parent}' if paths else '导出完成')

    def export_u8g2(self):
        if self.project.screen_layout_enabled:
            self.error('u8g2 压缩字体不包含 OLED 自由布局坐标。请改用 C / BIN / JSON 或逐字 C 数组导出布局。')
            return
        if self.stale or not self.result or self.result.errors:
            self.error('请先生成没有错误的字体资源。')
            return
        built = self.active_built()
        if not built or not is_text_kind(built.resource.kind):
            self.error('请选择字体资源。')
            return
        if any(i.severity == 'warning' for i in self.result.issues):
            if QMessageBox.question(self, '带警告导出', '当前存在警告，仍导出 u8g2 字体？') != QMessageBox.StandardButton.Yes:
                return
        converter, _ = QFileDialog.getOpenFileName(self, '选择自己编译并信任的 bdfconv', '', 'bdfconv (*.exe);;全部文件 (*)')
        if not converter:
            return
        output, _ = QFileDialog.getSaveFileName(self, '保存 u8g2 字体', 'fontstudio_u8g2.c', 'C 文件 (*.c)')
        if not output:
            return
        from fontstudio.adapters.u8g2 import export_u8g2
        glyphs = deepcopy(built.glyphs)
        symbol = self.project.symbol+'_u8g2'
        project = deepcopy(self.project)
        def task(cancel):
            if cancel():
                raise InterruptedError()
            self.validate_export_sources(project, cancel)
            report = export_u8g2(glyphs, Path(output), symbol, Path(converter), cancel=cancel)
            return report
        self.run_job(task, lambda report: self.adapter_exported(report), '正在调用本地 bdfconv 生成 u8g2 字体…')

    def adapter_exported(self, report):
        self.log.appendPlainText(json.dumps(report, ensure_ascii=False, indent=2, default=str))
        self.statusBar().showMessage('u8g2 字体已导出；目标版本与硬件仍需匹配验证。')
        self.reveal_output(self.log)

    def save(self, force_path=False):
        if not self.sync_fields():
            return False
        path = self.project_path
        if force_path or not path:
            path, _ = QFileDialog.getSaveFileName(self, '保存资源项目', str(path or '我的字模.fontproj'), '字模项目 (*.fontproj)')
        if not path:
            return False
        try:
            save_project(self.project, path)
            self.project.version = 2
            self.project_path = Path(path)
            self.dirty = False
            self.update_title()
            self.statusBar().showMessage(f'项目已保存：{path}')
            return True
        except Exception as error:
            self.error(str(error))
            return False

    def confirm_leave(self):
        if not self.dirty:
            return True
        answer = QMessageBox.question(self, '尚未保存', '保存当前项目后再继续？', QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel)
        return self.save() if answer == QMessageBox.StandardButton.Save else answer == QMessageBox.StandardButton.Discard

    def new_project(self):
        if not self.confirm_leave():
            return
        font = default_font()
        resource = ObjectDefinition(font_path=font, font_hash=file_hash(font) if font else '')
        self.project = Project(objects=[resource], preview_text=resource.text)
        self.project_path = None
        self.install_project()

    def open_project(self, path=None):
        if not self.confirm_leave():
            return
        if not path:
            path, _ = QFileDialog.getOpenFileName(self, '打开资源项目', '', '字模项目 (*.fontproj)')
        if path:
            try:
                project = load_project(path)
                if not project.resources:
                    raise ValueError('桌面项目至少需要一个资源。')
                for item in project.resources:
                    for key, widget in self.rfields.items():
                        if isinstance(widget, (QSpinBox, QDoubleSpinBox)) and not widget.minimum() <= getattr(item, key) <= widget.maximum():
                            raise ValueError(f'资源 {item.name} 的参数超出桌面编辑范围；请使用命令行或调整项目。')
                    if item.rotation not in (0, 90, 180, 270):
                        raise ValueError('桌面编辑支持0/90/180/270度旋转。')
                if not (1 <= project.screen_width <= 512 and 1 <= project.screen_height <= 512):
                    raise ValueError('桌面预览最大支持512×512；更大项目请使用命令行。')
                migrated = project.version == 1
                self.project = project
                self.project_path = Path(path)
                self.install_project()
                if migrated:
                    report = migration_report(project)
                    message = (f'旧版项目已迁移到对象模型：{report["objects"]} 个对象，'
                               f'{report["layout_instances"]} 个布局实例；下次保存将写入 v2。')
                    self.log.appendPlainText(message)
                    self.notice.setText(message)
                    self.statusBar().showMessage(message, 12000)
            except Exception as error:
                self.error(str(error))

    def install_project(self):
        self._invalidate_image_previews()
        self._project_generation += 1
        if self.job:
            self._job_generation += 1
            self.cancel_job()
        self.live_timer.stop()
        self._live_renderer = None
        self.preview_timer.stop()
        self.stop_layout_animation_preview()
        self.reset_layout_history()
        self.glyph_search.clear()
        self._reselected_sources.clear()
        self.result = None
        self.current_resource_index = 0
        self.dirty = False
        self.stale = True
        self.history.clear()
        self.refresh_resources()
        self.load_fields()
        self.update_title()
        self.generate()


    def show_refresh_preview(self):
        from fontstudio.ui.display_preview import OledRefreshDialog
        pixels = self.screen.pixels
        dialog = OledRefreshDialog(pixels, self.project.oled_refresh, self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            values = dialog.config()
            if values != self.project.oled_refresh:
                self.project.oled_refresh = values
                self.dirty = True
                self.update_title()
        dialog.deleteLater()

    def error(self, message):
        self.statusBar().showMessage(message)
        self.log.appendPlainText(message)
        self.state_label.setText('需要处理')
        self.notice.setText(message)

    def closeEvent(self, event):
        preview_pending = self.preview_timer.isActive()
        live_pending = self.live_timer.isActive()
        self.preview_timer.stop()
        self.live_timer.stop()
        if self._image_preview_jobs:
            self._image_preview_closing = True
            self._invalidate_image_previews()
            event.ignore()
            return
        if self.job:
            self.cancel_job()
            self.statusBar().showMessage('正在安全结束任务，请在任务完成后关闭窗口。')
            event.ignore()
            return
        leave = self.confirm_leave()
        if self.job:
            self.cancel_job()
            event.ignore()
        elif leave:
            self.stop_layout_animation_preview()
            self.scan_timer.stop()
            event.accept()
        else:
            if preview_pending:
                self.preview_timer.start()
            if live_pending:
                self.live_timer.start()
            event.ignore()

    def adjust_current_glyph(self):
        if self.stale or self.job or not self.active_glyph() or not is_text_kind(self.active_resource().kind):
            self.error('请先生成字体并选中一个字，再进行逐字调节。')
            return
        if not self.sync_fields():
            return
        from fontstudio.ui.glyph_adjust import GlyphAdjustDialog
        key = self.active_glyph().key
        self.preview_timer.stop()
        dialog = GlyphAdjustDialog(self.project, self.current_resource_index, self.active_glyph(), self)
        try:
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return
            resource = self.active_resource()
            candidate = deepcopy(resource)
            if dialog.values:
                candidate.glyph_settings[key] = dialog.values
            else:
                candidate.glyph_settings.pop(key, None)
            if candidate == resource:
                return
            if key in resource.overrides and candidate.signature(key) != resource.signature(key):
                answer = QMessageBox.question(self, '当前字有手工修改', '应用独立参数需要重新取模当前字，是否丢弃这个字的手工像素修改？其他字不受影响。', QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
                if answer != QMessageBox.StandardButton.Yes:
                    return
                candidate.overrides.pop(key, None)
            self.project.resources[self.current_resource_index] = candidate
            self.mark_changed()
            self.generate()
        finally:
            dialog.deleteLater()

    def show_scan_preview(self):
        glyph = self.active_glyph()
        if glyph is None or self.stale or self.job:
            self.error('请先生成并选择字形，再打开扫描仿真。')
            return
        from fontstudio.ui.glyph_preview import ScanDialog
        dialog = ScanDialog(glyph.pixels, self.project.layout, glyph.key, self)
        try:
            dialog.exec()
        finally:
            dialog.controls.reset()
            dialog.deleteLater()
