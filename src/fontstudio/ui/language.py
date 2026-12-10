"""Chinese desktop strings, including Qt standard controls without external QM files."""
from PySide6.QtCore import QTranslator
from PySide6.QtWidgets import QApplication

_QT = {
    'OK': '确定', 'Open': '打开', 'Save': '保存', 'Save All': '全部保存',
    'Cancel': '取消', 'Close': '关闭', 'Discard': '不保存', 'Apply': '应用',
    'Reset': '重置', 'Restore Defaults': '恢复默认', 'Help': '帮助',
    'Yes': '是', 'No': '否', 'Yes to All': '全部确认', 'No to All': '全部拒绝',
    'Abort': '终止', 'Retry': '重试', 'Ignore': '忽略',
    'Undo': '撤销', 'Redo': '重做', 'Cut': '剪切', 'Copy': '复制',
    'Paste': '粘贴', 'Delete': '删除', 'Select All': '全选',
    'File name:': '文件名：', 'Files of type:': '文件类型：', 'Look in:': '查找位置：',
    'Save in:': '保存位置：', 'All Files (*)': '所有文件 (*)', 'All Files': '所有文件',
    'Show hidden files': '显示隐藏文件', 'New Folder': '新建文件夹',
    'Back': '后退', 'Forward': '前进', 'Parent Directory': '上级目录',
    'List View': '列表视图', 'Detail View': '详细视图', 'Name': '名称',
    'Size': '大小', 'Type': '类型', 'Date Modified': '修改日期',
}


class ChineseTranslator(QTranslator):
    def isEmpty(self):
        return False

    def translate(self, context, source, disambiguation=None, n=-1):
        # Qt uses accelerators in several different contexts/platform themes.
        plain = source.replace('&', '')
        return _QT.get(plain, '')


def install_chinese():
    app = QApplication.instance()
    if app is not None and not hasattr(app, '_fontstudio_chinese'):
        translator = ChineseTranslator(app)
        app.installTranslator(translator)
        app._fontstudio_chinese = translator


_ISSUES = {
    'complex_text': '组合字符、连写和表情序列将按独立码点取模，请核对结果。',
    'clipped_glyph': '字形超出点阵边界，部分像素被裁切；请调整字号、尺寸或偏移。',
    'stale_override': '手工修改与当前参数不匹配，请恢复原始字形或确认重新生成。',
    'orphan_override': '手工修改对应的字符已不在当前资源中，请清除失效修改。',
    'override_dimensions': '手工修改的尺寸与当前字形不一致。',
    'source_hash_missing': '尚未选择源文件或记录文件校验值，请重新选择字体或图片。',
    'source_hash_mismatch': '源文件内容已改变，请重新选择文件以确认使用新版。',
    'empty_charset': '没有可取模的字符，请先输入文字。',
    'unrepresentable_character': '当前编码无法表示该字符，请改用 Unicode 或调整字符集。',
    'missing_glyph': '所选字体不包含该字符，请更换字体。',
    'empty_project': '项目没有资源，请添加文字或图片。',
}


def diagnostic(issue):
    severity = {'error': '错误', 'warning': '警告', 'info': '提示'}.get(issue.severity, '提示')
    location = ' · '.join(part for part in (issue.resource_id, repr(issue.key) if issue.key else '') if part)
    message = _ISSUES.get(issue.code)
    if message is None:
        prefix = '源文件读取或处理失败' if issue.code == 'source_error' else '项目参数无效'
        # Raw exception stays available as diagnostic detail, not an English-only action prompt.
        message = f'{prefix}。请核对文件、尺寸及处理参数。\n技术详情：{issue.message}'
    return f'[{severity}] {location}\n{message}'
