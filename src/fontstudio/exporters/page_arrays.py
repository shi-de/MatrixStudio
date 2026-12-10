"""Standalone static page arrays, without display drivers or runtime functions."""
from copy import deepcopy
import json

from fontstudio.core.packing import pack
from fontstudio.core.screen_layout import compose_layout, instance_bitmap
from fontstudio.validation.schema import validate_project


def _comment(value):
    # JSON escapes controls/non-ASCII; neutralize C comments and trigraphs too.
    return json.dumps(value, ensure_ascii=True).replace('*/', '* /').replace('/*', '/ *').replace('?', r'\u003F')


def render_page_arrays(project, result, mode):
    from fontstudio.exporters.raw import render_bundle, _hex_lines

    validate_project(project)
    if mode not in ('page', 'parts'):
        raise ValueError('未知页面数组模式')
    if not project.screen_layout_enabled or not project.screen_items:
        raise ValueError('请先在 OLED 自由布局中加入元素，再导出页面数组。')
    # Use the existing strict stale-build, source identity and glyph validation.
    resources_only = deepcopy(project)
    resources_only.screen_layout_enabled = False
    resources_only.screen_items = []
    render_bundle(resources_only, result)
    composition = compose_layout(project, result)
    if composition.missing:
        raise ValueError('OLED 布局引用缺失，请重新加入对应元素。')

    layout = project.layout
    scan = {'page': '纵向8点分页', 'row': '逐行', 'column': '逐列'}[layout.mode]
    lines = [
        '/* 静态单色数组；不包含驱动、显示函数或动画播放代码。',
        f' * 屏幕 {project.screen_width}x{project.screen_height}；坐标原点为左上角，x 向右，y 向下，单位像素。',
        f' * 排列：{scan}；位序 {layout.bit_order}；reverse_x={int(layout.reverse_x)}；reverse_y={int(layout.reverse_y)}。',
        f' * active_low={int(layout.active_low)}；pad_bit={layout.pad_bit}；align={int(layout.align)}。',
        ' * 字形偏移已烘焙；重叠亮点按 OR 合成。动画使用设计的最终静态位置。',
        ' */',
    ]
    c51 = project.template == 'c51'
    if c51:
        lines.extend(['#if !defined(__C51__) && !defined(__CX51__)', '#ifndef code',
                      '#define code', '#endif', '#endif'])
    declaration = 'unsigned char code' if c51 else 'const unsigned char'

    def append_array(name, pixels, note):
        data = pack(pixels, layout)
        lines.extend(['', f'/* {note} | {len(pixels[0])}x{len(pixels)} | {len(data)} bytes */',
                      f'{declaration} {name}[{len(data)}] = {{', _hex_lines(data), '};'])

    if mode == 'page':
        append_array(project.symbol + '_page', composition.pixels,
                     '整页，x=0, y=0；屏幕外像素已裁剪')
    else:
        resources = {resource.id: resource for resource in project.resources}
        for index, item in enumerate(instance for instance in project.screen_items if instance.get('visible', True)):
            glyph = instance_bitmap(result, item)
            if glyph is None:
                raise ValueError(f'布局实例 {item["id"]} 引用缺失。')
            object_id = item.get('object_id', item['resource_id'])
            resource = resources[object_id]
            outside = (item['x'] < 0 or item['y'] < 0
                       or item['x'] + glyph.width > project.screen_width
                       or item['y'] + glyph.height > project.screen_height)
            byte_count = len(pack(glyph.pixels, layout))
            append_array(f'{project.symbol}_part_{index}', glyph.pixels,
                         f'实例ID={_comment(item["id"])} | 源对象ID={_comment(object_id)} | '
                         f'名称={_comment(resource.name)} | 类型={"文字" if resource.kind in ("text", "font") else "图片"} | '
                         f'X={item["x"]}, Y={item["y"]}（x={item["x"]}, y={item["y"]}） | 宽={glyph.width}, 高={glyph.height} | 字节={byte_count} | '
                         f'超屏={"是" if outside else "否"}；超屏像素由显示端负责裁剪')
    return {f'{project.symbol}_{mode}.c': ('\n'.join(lines) + '\n').encode('utf-8')}
