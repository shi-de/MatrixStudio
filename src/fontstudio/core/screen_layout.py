"""Pixel-exact OLED placement, independent of GUI and any hardware driver."""
from dataclasses import dataclass, field
from .packing import pack, unpack
from .model import Glyph, item_animation, is_text_kind


@dataclass
class Composition:
    pixels: list
    boxes: list = field(default_factory=list)
    missing: list = field(default_factory=list)
    clipped: bool = False


def glyph_lookup(result):
    return {(built.resource.id, glyph.key): glyph
            for built in (result.resources if result else []) for glyph in built.glyphs}

def object_bitmap(built, glyph_key=""):
    """Return one immutable rendering unit for a complete object definition."""
    if built is None or not built.glyphs:
        return None
    glyphs = {glyph.key: glyph for glyph in built.glyphs}
    if glyph_key:
        return glyphs.get(glyph_key)
    if not is_text_kind(built.resource.kind):
        return built.glyphs[0]
    lines = built.resource.text.splitlines() or [built.resource.text]
    line_height = max((glyph.height for glyph in built.glyphs), default=built.resource.height)
    widths = []
    for line in lines:
        x = 0
        for char in line:
            glyph = glyphs.get(char)
            if glyph is not None:
                x += glyph.advance
        widths.append(max(0, x))
    width = max(widths, default=0)
    height = max(1, len(lines) * line_height)
    if width <= 0:
        return None
    pixels = [[0] * width for _ in range(height)]
    for line_index, line in enumerate(lines):
        x = 0
        y = line_index * line_height
        for char in line:
            glyph = glyphs.get(char)
            if glyph is None:
                continue
            for py, row in enumerate(glyph.pixels):
                for px, on in enumerate(row):
                    if on and 0 <= x + px < width and y + py < height:
                        pixels[y + py][x + px] = 1
            x += glyph.advance
    return Glyph(built.resource.id, pixels, width, baseline=built.resource.baseline)


def instance_bitmap(result, item):
    """Resolve a layout instance without mutating its source object."""
    object_id = item.get("object_id", item.get("resource_id", ""))
    key = item.get("glyph_key", item.get("key", ""))
    if key == object_id:
        key = ""
    built = next((entry for entry in (result.resources if result else [])
                  if entry.resource.id == object_id), None)
    return object_bitmap(built, key)


def profile_overflow(project, result, width, height):
    """List out-of-bounds instances with stable object names for profile switching."""
    names = {resource.id: resource.name for resource in project.resources}
    output = []
    for item in project.screen_items:
        glyph = instance_bitmap(result, item)
        if glyph is None:
            continue
        x, y = item["x"], item["y"]
        if x < 0 or y < 0 or x + glyph.width > width or y + glyph.height > height:
            output.append({"instance_id": item["id"], "object_id": item.get("object_id", item["resource_id"]),
                           "name": names.get(item.get("object_id", item["resource_id"]), "未知对象"),
                           "x": x, "y": y, "width": glyph.width, "height": glyph.height})
    return output


def compose_layout(project, result, *, width=None, height=None):
    width = project.screen_width if width is None else width
    height = project.screen_height if height is None else height
    composed = Composition([[0] * width for _ in range(height)])
    items = sorted(project.screen_items, key=lambda item: item.get("z_order", 0))
    for item in items:
        if not item.get("visible", True):
            continue
        glyph = instance_bitmap(result, item)
        if glyph is None:
            composed.missing.append(item["id"])
            continue
        x, y = item["x"], item["y"]
        composed.boxes.append((item["id"], x, y, glyph.width, glyph.height))
        decoded = unpack(pack(glyph.pixels, project.layout), glyph.width, glyph.height, project.layout)
        if x < 0 or y < 0 or x + glyph.width > width or y + glyph.height > height:
            composed.clipped = True
        for py, row in enumerate(decoded):
            for px, on in enumerate(row):
                if on and 0 <= x + px < width and 0 <= y + py < height:
                    composed.pixels[y + py][x + px] = 1
    return composed



def render_animation_frame(project, result, time_ms):
    """Render deterministic animation pixels without changing source glyphs.

    Time is an unsigned millisecond offset from playback start. Effects repeat
    their duration ``repeat`` times; after completion they settle at the
    original placement and remain visible. Missing/clipped bookkeeping matches
    ``compose_layout`` and the frame always has the requested screen dimensions.
    """
    if type(time_ms) is not int or not 0 <= time_ms <= 0xFFFFFFFF:
        raise ValueError("time_ms must be an integer in [0, 4294967295]")
    width, height = project.screen_width, project.screen_height
    frame = Composition([[0] * width for _ in range(height)])
    for item in sorted(project.screen_items, key=lambda node: node.get("z_order", 0)):
        if not item.get("visible", True):
            continue
        glyph = instance_bitmap(result, item)
        if glyph is None:
            frame.missing.append(item['id'])
            continue
        animation = item_animation(item)
        x, y = item['x'], item['y']
        frame.boxes.append((item['id'], x, y, glyph.width, glyph.height))
        decoded = unpack(pack(glyph.pixels, project.layout), glyph.width, glyph.height, project.layout)
        elapsed = time_ms - animation.delay_ms
        visible = True
        reveal_width = glyph.width
        draw_x, draw_y = x, y
        if animation.type != 'static':
            if elapsed < 0:
                visible = False
            elif elapsed < animation.duration_ms * animation.repeat:
                cycle = elapsed % animation.duration_ms
                progress = cycle / animation.duration_ms
                if animation.type == 'reveal':
                    visible = False
                elif animation.type == 'blink':
                    visible = cycle < animation.duration_ms / 2
                elif animation.type == 'slide':
                    draw_x = x + round(animation.dx * (1.0 - progress))
                    draw_y = y + round(animation.dy * (1.0 - progress))
            # Reveal proceeds left-to-right; each repeat restarts the sweep.
            if animation.type == 'reveal' and elapsed >= 0:
                visible = True
                if elapsed >= animation.duration_ms * animation.repeat:
                    reveal_width = glyph.width
                else:
                    reveal_width = min(glyph.width, (glyph.width * (elapsed % animation.duration_ms + 1)) // animation.duration_ms)
        if x < 0 or y < 0 or x + glyph.width > width or y + glyph.height > height:
            frame.clipped = True
        if visible:
            for py, row in enumerate(decoded):
                for px, on in enumerate(row[:reveal_width]):
                    if on and 0 <= draw_x + px < width and 0 <= draw_y + py < height:
                        frame.pixels[draw_y + py][draw_x + px] = 1
    return frame

def automatic_items(built, text, width, alignment=0):
    """Convert current automatic rows to (key,x,y); caller supplies unique IDs."""
    if not built:
        return []
    glyphs = {g.key: g for g in built.glyphs}
    if built.resource.kind == 'image':
        rows = [built.glyphs[:1]]
    else:
        rows = []
        for line in text.splitlines():
            row, row_width = [], 0
            for char in line:
                glyph = glyphs.get(char)
                if glyph is None:
                    continue
                if row and row_width + glyph.advance > width:
                    rows.append(row)
                    row, row_width = [], 0
                row.append(glyph)
                row_width += glyph.advance
            rows.append(row)
    output, y = [], 0
    for row in rows:
        row_width = sum(g.advance for g in row)
        x = [0, (width - row_width) // 2, width - row_width][alignment]
        for glyph in row:
            output.append((glyph.key, x, y))
            x += glyph.advance
        y += max((g.height for g in row), default=built.resource.height) + 2
    return output


def layout_manifest(project, records):
    """Resolve object instances to emitted glyph records without changing authored layout."""
    lookup = {(project.resources[r['resource']].id, r['key']): r for r in records}
    resources = {resource.id: resource for resource in project.resources}
    resource_records = {}
    for (object_id, key), record in lookup.items():
        resource_records.setdefault(object_id, []).append(record)
    items = []

    def append_record(instance, record, x, y, component_index=None):
        entry = instance.as_mapping() if hasattr(instance, 'as_mapping') else dict(instance)
        entry.update(x=x, y=y, key=record['key'], glyph_index=record['index'],
                     instance_id=instance['id'])
        if component_index is not None:
            entry['component_index'] = component_index
        if 'array' in record:
            entry['array'] = record['array']
        items.append(entry)

    for instance in project.screen_items:
        object_id = instance.get('object_id', instance.get('resource_id', ''))
        resource = resources.get(object_id)
        glyph_key = instance.get('glyph_key', '')
        if resource is None:
            if project.screen_layout_enabled:
                raise ValueError('OLED 布局引用的对象不存在，请删除对应实例。')
            continue
        if glyph_key:
            record = lookup.get((object_id, glyph_key))
            if record is None and project.screen_layout_enabled:
                raise ValueError('OLED 布局引用的字形或图标不存在，请重新取模或删除对应实例。')
            if record is not None:
                append_record(instance, record, instance.x, instance.y)
            continue
        if not is_text_kind(resource.kind):
            record = lookup.get((object_id, object_id))
            if record is None and project.screen_layout_enabled:
                raise ValueError('OLED 布局引用的图片不存在，请重新取模或删除对应实例。')
            if record is not None:
                append_record(instance, record, instance.x, instance.y)
            continue
        line_height = max((record['height'] for record in resource_records.get(object_id, [])), default=resource.height)
        component_index = 0
        for line_index, line in enumerate(resource.text.splitlines() or [resource.text]):
            x = instance.x
            for char in line:
                record = lookup.get((object_id, char))
                if record is None:
                    if project.screen_layout_enabled:
                        raise ValueError('OLED 布局引用的文字对象缺少字形，请重新取模。')
                    continue
                append_record(instance, record, x, instance.y + line_index * line_height, component_index)
                component_index += 1
                x += record['advance']
    return {'enabled': project.screen_layout_enabled, 'width': project.screen_width,
            'height': project.screen_height, 'origin': 'top-left', 'blend': 'or', 'items': items}


def layout_c_header(project, manifest):
    name = project.symbol
    c51 = project.template == 'c51'
    guard = f'FONTSTUDIO_{name.upper()}_LAYOUT_H'
    preamble = ('#if !defined(__C51__) && !defined(__CX51__)\n#ifndef code\n#define code\n#endif\n#endif\n'
                if c51 else '#include <stdint.h>\n')
    index_type, coord_type = ('unsigned long', 'short') if c51 else ('uint32_t', 'int16_t')
    storage = 'unsigned char'  # declaration below uses a struct, not bitmap storage
    items = manifest['items']
    rows = [f"    {{{item['glyph_index']}UL, {item['x']}, {item['y']}}}" for item in items]
    if not rows:
        rows = ['    {0UL, 0, 0}']
    text = ('/* OLED 布局坐标表；左上角为原点，单位像素，透明叠加亮点。\n'
            ' * glyph_index 对应 JSON/BIN 清单中的字形索引；不是字符编码。\n'
            ' * 字形内偏移已烘焙到位图，不要重复应用。请用自己的 OLED 驱动逐项绘制。 */\n'
            f'#ifndef {guard}\n#define {guard}\n{preamble}'
            f'#define {name.upper()}_SCREEN_WIDTH {manifest["width"]}\n'
            f'#define {name.upper()}_SCREEN_HEIGHT {manifest["height"]}\n'
            f'#define {name.upper()}_LAYOUT_COUNT {len(items)}\n'
            f'typedef struct {{ {index_type} glyph_index; {coord_type} x; {coord_type} y; }} {name}_placement;\n'
            f'static const {name}_placement {"code " if c51 else ""}{name}_layout[{max(1, len(items))}] = {{\n'
            + ',\n'.join(rows) + '\n};\n#endif\n')
    return text.encode('utf-8')
