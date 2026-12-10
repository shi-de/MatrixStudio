"""Deterministic native bitmap format (not u8g2) and transactional bundle export."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict, replace
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile
import unicodedata

from fontstudio.core.model import BuildResult, BuiltResource, Glyph, Issue, Project, is_text_kind
from fontstudio.core.packing import pack, unpack, validate_pixels
from fontstudio.validation.schema import integer, validate_project


def _encoded_key(key: str, encoding: str) -> int:
    if encoding == "unicode":
        key.encode("utf-32-be", errors="strict")
        return ord(key)
    return int.from_bytes(key.encode(encoding, errors="strict"), "big")


def _hex_lines(data: bytes) -> str:
    return "\n".join("    " + ", ".join(f"0x{value:02X}" for value in data[start:start + 12]) + ","
                     for start in range(0, len(data), 12))


def _c_files(project, data, records):
    name = project.symbol
    c51 = project.template == "c51"
    u32, s32, u16, u8 = (("unsigned long", "long", "unsigned int", "unsigned char") if c51
                         else ("uint32_t", "int32_t", "uint16_t", "uint8_t"))
    qualifier = " code" if c51 else ""
    constant = "" if c51 else "const "
    guard = f"FONTSTUDIO_{name.upper()}_H"
    preamble = ("/* Keil C51: unsigned long >= 32 bits; unsigned int >= 16 bits. */\n"
                "#if !defined(__C51__) && !defined(__CX51__)\n#ifndef code\n#define code\n#endif\n#endif\n"
                if c51 else "#include <stdint.h>\n")
    header = f"""/* Fontstudio native bitmap format, version 1. Logical foreground is 1.
 * All offsets and byte lengths refer to {name}_data; padding is not a pixel.
 * Not an u8g2 font. The lookup function checks glyph, coordinates and byte bounds.
 */
#ifndef {guard}
#define {guard}
{preamble}
typedef struct {{
    {u32} codepoint;
    {u32} offset;
    {u32} byte_length;
    {u16} width;
    {u16} height;
    {s32} advance;
    {s32} baseline;
    {s32} offset_x;
    {s32} offset_y;
    {u16} resource;
    {u32} encoded_key;
}} {name}_glyph;

extern {constant}{u8}{qualifier} {name}_data[];
extern const {name}_glyph{qualifier} {name}_glyphs[];
extern const {u32} {name}_data_length;
extern const {u32} {name}_glyph_count;
/* glyph_index is an index into the record array, not a Unicode codepoint. */
unsigned char {name}_get_pixel(unsigned long glyph_index, unsigned int x, unsigned int y);
#endif
"""
    rows = []
    for record in records:
        values = [record[key] for key in ("codepoint", "offset", "byte_length", "width", "height", "advance",
                                          "baseline", "offset_x", "offset_y", "resource", "encoded_key")]
        rows.append("    {" + ", ".join(str(value) + ("L" if value < 0 else "UL") for value in values) + "},")
    layout = project.layout
    if layout.mode == "page":
        addressing = "byte_index = (sy / 8UL) * width + sx;\n    bit_index = sy % 8UL;"
    else:
        count, primary, secondary = (("width", "sy", "sx") if layout.mode == "row" else ("height", "sx", "sy"))
        stride = f"(({count} + 7UL) / 8UL) * 8UL" if layout.align else count
        addressing = f"position = {primary} * ({stride}) + {secondary};\n    byte_index = position / 8UL;\n    bit_index = position % 8UL;"
    # Only declare temporaries used by the selected addressing formula: clean -Werror builds.
    position_decl = "\n    unsigned long position;" if layout.mode != "page" else ""
    source = f"""#include "{name}.h"

{constant}{u8}{qualifier} {name}_data[] = {{
{_hex_lines(data)}
}};
const {name}_glyph{qualifier} {name}_glyphs[] = {{
{chr(10).join(rows)}
}};
const {u32} {name}_data_length = {len(data)}UL;
const {u32} {name}_glyph_count = {len(records)}UL;

unsigned char {name}_get_pixel(unsigned long glyph_index, unsigned int x, unsigned int y)
{{
    unsigned long width, height, sx, sy, byte_index, bit_index, offset, length;{position_decl}
    if (glyph_index >= {name}_glyph_count) return 0;
    width = {name}_glyphs[glyph_index].width;
    height = {name}_glyphs[glyph_index].height;
    if (x >= width || y >= height) return 0;
    sx = {"width - 1UL - x" if layout.reverse_x else "x"};
    sy = {"height - 1UL - y" if layout.reverse_y else "y"};
    {addressing}
    {"bit_index = 7UL - bit_index;" if layout.bit_order == "msb" else "/* first pixel occupies the least significant bit */"}
    offset = {name}_glyphs[glyph_index].offset;
    length = {name}_glyphs[glyph_index].byte_length;
    if (byte_index >= length || offset >= {name}_data_length) return 0;
    if (length > {name}_data_length - offset || byte_index >= {name}_data_length - offset) return 0;
    return (unsigned char)((({name}_data[offset + byte_index] >> bit_index) & 1U) ^ {int(layout.active_low)}U);
}}
"""
    return header.encode("ascii"), source.encode("ascii")


def _glyph_c_files(project, data, records):
    """Separate named byte arrays; the BIN retains the same packed order."""
    name = project.symbol
    c51 = project.template == "c51"
    declaration = "unsigned char code" if c51 else "const uint8_t"
    preamble = ("#if !defined(__C51__) && !defined(__CX51__)\n#ifndef code\n#define code\n#endif\n#endif\n"
                if c51 else "#include <stdint.h>\n")
    layout = project.layout
    scan = {'page': '纵向8点分页', 'row': '逐行', 'column': '逐列'}[layout.mode]
    note = ('/* 字模工坊：每个字形独立一个数组；注释编码 UTF-8。\n'
            f' * 排列：{scan}；首点在{"最低位" if layout.bit_order == "lsb" else "最高位"}；'
            f'横向{"反向" if layout.reverse_x else "正向"}；纵向{"反向" if layout.reverse_y else "正向"}。\n'
            f' * 亮点存{0 if layout.active_low else 1}；补位值{layout.pad_bit}；'
            f'行列字节对齐：{"是" if layout.align else "否"}。\n'
            ' * 数组包含补位和极性处理，请使用匹配的显示函数。尺寸、字距及数组名同时记录在 JSON 清单中。\n'
            ' */\n')
    guard = f"FONTSTUDIO_{name.upper()}_H"
    header = [note, f"#ifndef {guard}\n#define {guard}\n", preamble]
    source = [note, f'#include "{name}.h"\n']
    for record in records:
        resource = record["resource"]
        is_font = is_text_kind(project.resources[resource].kind)
        suffix = f'u{record["codepoint"]:04X}' if is_font else "image"
        array = f"{name}_r{resource}_{suffix}"
        record["array"] = array
        key = json.dumps(record["key"], ensure_ascii=False)
        key = key.replace("*/", "* /").replace("/*", "/ *").replace("??", "?\\u003F")
        key = key.replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
        codepoint = f'U+{record["codepoint"]:04X}' if is_font else '图片'
        length = record["byte_length"]
        comment = (f'/* {key} {codepoint} | 资源 {resource} | '
                   f'{record["width"]}x{record["height"]} 像素 | {length} 字节 | '
                   f'字距 {record["advance"]} */\n')
        header.extend(["\n", comment, f"extern {declaration} {array}[{length}];\n"])
        payload = data[record["offset"]:record["offset"] + length]
        source.extend(["\n", comment, f"{declaration} {array}[{length}] = {{\n",
                       _hex_lines(payload), "\n};\n"])
    header.append("\n#endif\n")
    return "".join(header).encode("utf-8"), "".join(source).encode("utf-8")


def render_bundle(project: Project, result: BuildResult, *, per_glyph: bool = False) -> dict[str, bytes]:
    """Validate everything before returning reproducible .h/.c/.bin/.json bytes.

    Errors raise ValueError. Warnings are retained in the manifest; the UI must
    show result.issues and obtain its user's confirmation before export.
    This pure renderer does not reread sources or add host paths/timestamps.
    """
    validate_project(project)
    if not isinstance(result, BuildResult) or not isinstance(result.resources, list) or not isinstance(result.issues, list):
        raise ValueError("result must be a BuildResult")
    for issue in result.issues:
        if not isinstance(issue, Issue) or issue.severity not in ("error", "warning", "info"):
            raise ValueError("invalid build issue")
    if result.errors:
        raise ValueError("build has errors: " + ", ".join(issue.code for issue in result.errors))
    if not project.resources or len(project.resources) != len(result.resources):
        raise ValueError("empty or stale build: rebuild all project resources")
    data = bytearray()
    records, resources = [], []
    on_pixels = 0
    for index, (resource, built) in enumerate(zip(project.resources, result.resources)):
        if not isinstance(built, BuiltResource) or built.resource != resource:
            raise ValueError("stale build: resource settings changed; rebuild before exporting")
        if (isinstance(built.glyphs, list) and not built.glyphs
                and is_text_kind(resource.kind) and not (resource.text + resource.extra_text)):
            continue
        index = len(resources)
        if not isinstance(built.glyphs, list) or not built.glyphs:
            raise ValueError(f"resource {resource.id} has no glyphs")
        source = resource.font_path if is_text_kind(resource.kind) else resource.image_path
        digest = resource.font_hash if is_text_kind(resource.kind) else resource.image_hash
        if not source or not digest:
            raise ValueError("source path and recorded SHA-256 are required")
        integer(index, "resource index", 0, 65535)
        resources.append({"index": index, "id": resource.id, "name": resource.name, "kind": resource.kind,
                          "source": Path(source).name, "sha256": digest.lower(), "signature": resource.signature(),
                          "font_index": resource.font_index if is_text_kind(resource.kind) else None})
        keys = set()
        actual_keys = []
        for glyph in built.glyphs:
            if not isinstance(glyph, Glyph) or not isinstance(glyph.key, str) or not glyph.key or glyph.key in keys:
                raise ValueError("invalid or duplicate glyph key within resource")
            keys.add(glyph.key)
            actual_keys.append(glyph.key)
            width, height = validate_pixels(glyph.pixels)
            if is_text_kind(resource.kind):
                if len(glyph.key) != 1 or glyph.codepoint != ord(glyph.key):
                    raise ValueError("font glyph key must be exactly its Unicode codepoint")
                encoded = _encoded_key(glyph.key, project.encoding)
            else:
                if glyph.key != resource.id or glyph.codepoint != 0:
                    raise ValueError("image glyph key must equal its resource id, codepoint must be zero")
                encoded = 0
            integer(glyph.codepoint, "codepoint", 0, 0x10FFFF)
            for field in ("advance", "baseline", "offset_x", "offset_y"):
                integer(getattr(glyph, field), field, -2147483648, 2147483647)
            packed = pack(glyph.pixels, project.layout)
            if unpack(packed, width, height, project.layout) != glyph.pixels:
                raise ValueError("glyph pack/unpack validation failed")
            if len(data) + len(packed) > 0xFFFFFFFF:
                raise ValueError("bundle exceeds 32-bit byte offsets")
            records.append({"index": len(records), "key": glyph.key, "codepoint": glyph.codepoint,
                            "offset": len(data), "byte_length": len(packed), "width": width, "height": height,
                            "advance": glyph.advance, "baseline": glyph.baseline, "offset_x": glyph.offset_x,
                            "offset_y": glyph.offset_y, "resource": index, "encoded_key": encoded})
            data.extend(packed)
            on_pixels += sum(map(sum, glyph.pixels))
        if is_text_kind(resource.kind):
            expected = list(dict.fromkeys(char for char in resource.text + resource.extra_text
                                         if unicodedata.category(char) != "Cc" and char not in "\u2028\u2029"))
            if resource.sort:
                expected.sort()
            if actual_keys != expected:
                raise ValueError("incomplete or stale font build: glyph keys differ from resource text")
        elif len(built.glyphs) != 1:
            raise ValueError("image resource must contain exactly one glyph")
    if not records or not data:
        raise ValueError("cannot export an empty glyph library")
    binary = bytes(data)
    emitted_ids = {entry['id'] for entry in resources}
    emitted_project = replace(project, resources=[r for r in project.resources if r.id in emitted_ids])
    header, source = (_glyph_c_files if per_glyph else _c_files)(emitted_project, binary, records)
    from fontstudio.core.screen_layout import layout_manifest, layout_c_header
    screen_layout = layout_manifest(emitted_project, records) if project.screen_layout_enabled or project.screen_items else None
    manifest = {"format": "fontstudio-native", "version": 1, "project_version": project.version,
                "name": project.name, "symbol": project.symbol, "encoding": project.encoding,
                "template": project.template, "layout": asdict(project.layout), "resources": resources,
                "glyphs": records, "byte_length": len(binary), "sha256": hashlib.sha256(binary).hexdigest(),
                "statistics": {"resources": len(resources), "glyphs": len(records), "bytes": len(binary),
                               "pixels": sum(item["width"] * item["height"] for item in records), "on_pixels": on_pixels},
                "issues": [{"severity": item.severity, "code": item.code, "resource_id": item.resource_id,
                            "key": item.key} for item in result.issues]}
    if screen_layout is not None:
        manifest['screen_layout'] = screen_layout
    if per_glyph:
        manifest["c_storage"] = "per-glyph-arrays"
    name = project.symbol
    files = {f"{name}.h": header, f"{name}.c": source, f"{name}.bin": binary,
             f"{name}.json": (json.dumps(manifest, ensure_ascii=True, sort_keys=True, indent=2, allow_nan=False) + "\n").encode("utf-8")}
    if project.screen_layout_enabled:
        files[f'{name}_layout.h'] = layout_c_header(project, screen_layout)
    if not per_glyph and screen_layout is not None and any(item.get('animation', {}).get('type', 'static') != 'static'
                                         for item in project.screen_items):
        c51 = project.template == 'c51'
        prefix = ('#if !defined(__C51__) && !defined(__CX51__)\n#ifndef code\n#define code\n#endif\n#endif\n'
                  if c51 else '#include <stdint.h>\n')
        uint = 'unsigned long' if c51 else 'uint32_t'
        sint = 'long' if c51 else 'int32_t'
        constant = '' if c51 else 'const '
        events = []
        kinds = {'static': 0, 'reveal': 1, 'blink': 2, 'slide': 3}
        for entry in screen_layout['items']:
            animation = entry.get('animation', {})
            events.append('    {%sUL, %sL, %sL, %sUL, %sUL, %sL, %sL, %sUL},' % (
                entry['glyph_index'] or 0, entry['x'], entry['y'], animation.get('delay_ms', 0),
                animation.get('duration_ms', 1000), animation.get('dx', 0), animation.get('dy', 0),
                (kinds[animation.get('type', 'static')] << 16) | animation.get('repeat', 1)))
        if not events:
            events = ['    {0UL, 0L, 0L, 0UL, 1UL, 0L, 0L, 1UL},']
        guard = f'{name.upper()}_ANIMATION_H'
        files[f'{name}_animation.h'] = (f'/* Portable animation events; time_ms is unsigned elapsed milliseconds. */\n#ifndef {guard}\n#define {guard}\n{prefix}'
            f'typedef struct {{ {uint} glyph; {sint} x,y; {uint} delay,duration; {sint} dx,dy; {uint} mode_repeat; }} {name}_animation_event;\n'
            f'/* reveal_q16 is 0..65535; clip the glyph to width*reveal_q16/65535 pixels. */\n'
            f'typedef void (*{name}_animation_callback)({uint}, {sint}, {sint}, unsigned char, {uint});\n'
            f'extern {constant}{name}_animation_event {name}_animation_events[];\n'
            f'void {name}_animation_play({uint} time_ms, {name}_animation_callback callback);\n#endif\n').encode('ascii')
        files[f'{name}_animation.c'] = (f'#include "{name}_animation.h"\n'
            f'{constant}{name}_animation_event {name}_animation_events[{len(events)}] = {{\n'+'\n'.join(events)+'\n};\n'
            f'void {name}_animation_play({uint} t, {name}_animation_callback cb) {{\n'
            f'    unsigned int i; if (!cb) return; for(i=0;i<{len(events)}U;i++) {{\n'
            f'        {name}_animation_event e={name}_animation_events[i]; {sint} x=e.x,y=e.y; unsigned char visible=1; {uint} elapsed,cycle,mode=e.mode_repeat>>16,repeat=e.mode_repeat&65535UL,progress=65535UL;\n'
            f'        if(mode && t<e.delay) {{ visible=0; progress=0; }} else if(mode) {{ elapsed=t-e.delay; if(elapsed<e.duration*repeat) {{ cycle=elapsed%e.duration; if(mode==1) {{ visible=1; progress=((cycle+1UL)*65535UL)/e.duration; }} else if(mode==2) visible=(cycle<e.duration/2UL); else if(mode==3) {{ x+=e.dx*(e.duration-cycle)/e.duration; y+=e.dy*(e.duration-cycle)/e.duration; }} }} }}\n'
            f'        cb(e.glyph,x,y,visible,progress); }} }}\n').encode('ascii')
    if project.template == "asm":
        lines = [f"; Fontstudio native raw bytes: {name}", f"{name}_data:"]
        lines += ["    DB " + ", ".join(f"0{value:02X}H" for value in binary[start:start + 12])
                  for start in range(0, len(binary), 12)]
        files[f"{name}.asm"] = ("\n".join(lines) + "\n").encode("ascii")
    elif project.template == "custom":
        files[f"{name}.txt"] = project.custom_template.format(name=name, data=_hex_lines(binary)).encode("utf-8")
    return files


def _cancel(cancel):
    if cancel is not None and cancel():
        raise InterruptedError("fontstudio export cancelled")


def export_bundle(project: Project, result: BuildResult, directory,
                  cancel: Callable[[], bool] | None = None, *, per_glyph: bool = False,
                  array_mode: str | None = None) -> list[Path]:
    """Stage and fsync every file, then replace, rolling back on commit failure.

    Cancellation is checked before rendering, while staging, and immediately
    before commit. Once commit begins it completes or rolls back as one operation.
    Warnings must be confirmed by the calling UI before invoking this function.
    """
    _cancel(cancel)
    if array_mode is not None:
        from fontstudio.exporters.page_arrays import render_page_arrays
        files = render_page_arrays(project, result, array_mode)
    else:
        files = render_bundle(project, result, per_glyph=per_glyph)
    _cancel(cancel)
    destination = Path(directory)
    destination.mkdir(parents=True, exist_ok=True)
    targets = [destination / name for name in files]
    for target in targets:
        if target.is_symlink() or (target.exists() and not target.is_file()):
            raise ValueError(f"export target must be a regular file: {target.name}")
    staging = Path(tempfile.mkdtemp(prefix=".fontstudio-", dir=destination))
    committed = []
    backups = {}
    keep_recovery = False
    try:
        for number, (name, payload) in enumerate(files.items()):
            _cancel(cancel)
            stage = staging / name
            with stage.open("wb") as stream:
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
            target = destination / name
            if target.exists():
                backup = staging / f"backup-{number}"
                shutil.copy2(target, backup)
                backups[target] = backup
        _cancel(cancel)
        try:
            for target in targets:
                os.replace(staging / target.name, target)
                committed.append(target)
        except OSError as original:
            rollback_errors = []
            for target in reversed(committed):
                try:
                    if target in backups:
                        os.replace(backups[target], target)
                    else:
                        target.unlink(missing_ok=True)
                except OSError as exc:
                    rollback_errors.append(str(exc))
            if rollback_errors:
                keep_recovery = True
                raise OSError(f"export commit failed; rollback incomplete; backups retained at {staging}: "
                              + "; ".join(rollback_errors)) from original
            raise
    finally:
        if not keep_recovery:
            shutil.rmtree(staging, ignore_errors=True)
    return targets
