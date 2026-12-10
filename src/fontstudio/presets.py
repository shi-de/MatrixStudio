"""Versioned export presets: names describe a byte contract, not a controller."""
from dataclasses import asdict
import json
from pathlib import Path
from fontstudio.core.model import Layout

PRESETS = {
    '纵向8点分页 · 列递增 · 首点在低位': Layout('page', 'lsb'),
    '逐行补齐 · 左到右 · 首点在高位': Layout('row', 'msb'),
    '逐列补齐 · 上到下 · 首点在高位': Layout('column', 'msb'),
    'XBM位图 · 逐行补齐 · 首点在低位': Layout('row', 'lsb'),
}


def save_preset(path, layout):
    Path(path).write_text(json.dumps({'version': 1, 'layout': asdict(layout)}, indent=2), encoding='utf-8')


def load_preset(path):
    data = json.loads(Path(path).read_text(encoding='utf-8'))
    if data.get('version') != 1 or set(data) != {'version', 'layout'}:
        raise ValueError('不支持的预设版本或字段')
    values = data['layout']
    if set(values) != set(asdict(Layout())):
        raise ValueError('预设布局字段不完整')
    if values['mode'] not in ('row', 'column', 'page') or values['bit_order'] not in ('lsb', 'msb'):
        raise ValueError('无效的扫描模式或位序')
    if any(type(values[key]) is not bool for key in ('reverse_x', 'reverse_y', 'active_low', 'align')):
        raise ValueError('布局开关必须为布尔值')
    if type(values['pad_bit']) is not int or values['pad_bit'] not in (0, 1):
        raise ValueError('补位只允许0或1')
    return Layout(**values)
