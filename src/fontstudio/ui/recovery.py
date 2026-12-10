"""Explicit recovery for stale/orphan manual pixel layers."""
from copy import deepcopy
from PySide6.QtWidgets import QMessageBox
from fontstudio.core.engine import build_project


class RecoveryMixin:
    def can_edit_glyph(self):
        glyph, resource = self.active_glyph(), self.active_resource()
        if self.stale or glyph is None or resource is None:
            return False
        override = resource.overrides.get(glyph.key)
        if override and (override['signature'] != resource.signature(glyph.key)
                         or len(override['pixels']) != glyph.height
                         or len(override['pixels'][0]) != glyph.width):
            return False
        return not any(i.resource_id == resource.id and i.key == glyph.key
                       and i.code in ('stale_override', 'orphan_override', 'override_dimensions')
                       for i in self.result.errors)

    def conflicting_overrides(self):
        return [(r, key) for r in self.project.resources for key, value in r.overrides.items()
                if value['signature'] != r.signature(key)
                or (self.result and any(i.code in ('orphan_override','override_dimensions') and i.resource_id==r.id and i.key==key for i in self.result.errors))]

    def recover_overrides(self):
        if self.job:
            return
        if not self.sync_fields():
            return
        conflicts = self.conflicting_overrides()
        if not conflicts:
            self.statusBar().showMessage('没有失效的手工像素修改。')
            return
        box = QMessageBox(self)
        box.setWindowTitle('处理手工修改冲突')
        names = '、'.join(f'{r.name}：{key}' for r,key in conflicts[:20])
        box.setText(f'以下 {len(conflicts)} 个字的手工像素与当前参数不匹配：\n{names}\n\n保留像素：确认现有手工点阵作为新参数的输出。\n重新取模：只丢弃这些冲突字的手工像素，其他字不变。')
        keep = box.addButton('保留像素并确认', QMessageBox.ButtonRole.AcceptRole)
        rebuild = box.addButton('仅冲突字重新取模', QMessageBox.ButtonRole.DestructiveRole)
        cancel = box.addButton('取消', QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(cancel)
        box.exec()
        if box.clickedButton() == keep:
            self.resolve_overrides(True)
        elif box.clickedButton() == rebuild:
            self.resolve_overrides(False)

    def resolve_overrides(self, keep_pixels):
        if self.job or self.stale:
            self.error('请先按 F5 生成并确认当前参数，再处理检查结果中的冲突。')
            return False
        conflicts = self.conflicting_overrides()
        if not conflicts:
            return True
        if keep_pixels:
            trial = deepcopy(self.project)
            for resource in trial.resources:
                resource.overrides.clear()
            built = build_project(trial)
            glyphs = {(b.resource.id,g.key):g for b in built.resources for g in b.glyphs}
            if built.errors:
                self.error('源字模尚有错误，请先修复源文件或字符问题；手工像素保持不变。')
                return False
            for resource,key in conflicts:
                glyph = glyphs.get((resource.id,key))
                pixels = resource.overrides[key]['pixels']
                if glyph is None or len(pixels)!=glyph.height or len(pixels[0])!=glyph.width:
                    self.error(f'“{key}”的点阵尺寸不匹配或字符已移除，不能直接保留。请撤销尺寸更改，或选择仅冲突字重新取模。')
                    return False
        for resource,key in conflicts:
            if keep_pixels:
                resource.overrides[key]['signature'] = resource.signature(key)
            else:
                del resource.overrides[key]
        self.dirty = True
        self.generate()
        return True
