"""Static v3 output: immutable formal rasters, byte inspection and guarded commits.

No Qt, legacy layout, source discovery or animation runtime. See spec section 13.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict, dataclass
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile
from types import SimpleNamespace

from fontstudio.core.model import Glyph, Layout
from fontstudio.core.packing import pack, unpack, pixel_map
from fontstudio.exporters.raw import _c_files, _glyph_c_files, _hex_lines, _encoded_key
from .model import FontSource, check_source, validate_document
from .presets import capture_preset
from .storage import document_to_data
from .text import generate_text, layout_text
from .image import generate_image, fit_image
from .canvas import compose_screen


def document_identity(document):
    return hashlib.sha256(json.dumps(document_to_data(document), ensure_ascii=True,
                                    separators=(',', ':'), allow_nan=False).encode('utf-8')).hexdigest()


def _comment(value):
    return json.dumps(value, ensure_ascii=False).replace('*/', '* /').replace('/*', '/ *').replace('?', r'\u003F').replace('\u2028', r'\u2028').replace('\u2029', r'\u2029')


@dataclass(frozen=True)
class OutputRecord:
    element_id: str
    element_index: int
    kind: str
    key: str
    pixels: tuple[tuple[int, ...], ...]
    data: bytes
    advance: int = 0
    baseline: int = 0
    instance_id: str = ''
    origin: tuple[int, int] = (0, 0)
    frame: tuple[int, int, int, int] | None = None
    name: str = ''

    @property
    def width(self):
        return len(self.pixels[0])

    @property
    def height(self):
        return len(self.pixels)


@dataclass(frozen=True)
class RenderSnapshot:
    identity: str
    target: str
    symbol: str
    # Tuples rather than mutable Layout/dicts keep the entire public snapshot immutable.
    layout_values: tuple
    output_values: tuple
    records: tuple[OutputRecord, ...]
    warnings: tuple[str, ...]
    sources: tuple
    element_kinds: tuple[str, ...]
    screen_pixels: tuple[tuple[int, ...], ...] = ()
    screen_size: tuple[int, int] | None = None
    animation_events: tuple = ()
    @property
    def layout(self):
        return Layout(**dict(self.layout_values))

    @property
    def options(self):
        return dict(self.output_values)


def render_snapshot(document, target='independent', element_ids=None, *, animation_callbacks=False):
    if animation_callbacks and target != 'bundle':
        raise ValueError('animation callbacks are supported only for v3 bundle output')
    if target not in ('independent', 'page', 'parts', 'bundle'):
        raise ValueError('unsupported static output target')
    doc = deepcopy(document)
    validate_document(doc)
    identity = document_identity(doc)
    layout = Layout(**capture_preset(doc, 'bytes'))
    options = capture_preset(doc, 'output')
    if target in ('page', 'parts') and options['template'] not in ('standard', 'c51'):
        raise ValueError('page/parts support only standard/c51 templates')
    if element_ids is not None:
        if target in ('page', 'parts') or isinstance(element_ids, (str, bytes)):
            raise ValueError('element filter requires independent/bundle and an ID collection')
        ids = tuple(element_ids)
        if not ids or len(set(ids)) != len(ids) or any(i not in doc.elements for i in ids):
            raise ValueError('empty, duplicate or missing element ID')
        selected = set(ids)
    else:
        selected = set(doc.elements)
    screen = doc.screens[doc.active_screen_id]
    visible = sorted((i for i in screen.instances.values() if i.visible), key=lambda i: i.z_order)
    needs_screen = target in ('page', 'parts') or (target == 'bundle' and bool(visible))
    if target in ('page', 'parts') and not visible:
        raise ValueError('page/parts require visible canvas instances')
    required = (selected if target in ('independent', 'bundle') else set()) | ({i.element_id for i in visible} if needs_screen else set())
    generated, sources, warnings = {}, [], []
    for eid, element in doc.elements.items():
        if eid not in required:
            continue
        sources.append(element.source)
        generated[eid] = generate_text(element) if element.kind == 'text' else generate_image(element)
        if element.kind == 'text':
            warnings.extend(d.message for d in generated[eid].diagnostics)
    records = []
    indices = {eid: n for n, eid in enumerate(doc.elements)}

    def record(element, pixels, key='', advance=0, baseline=0, instance=None, origin=(0, 0)):
        pixels = tuple(tuple(row) for row in pixels) or ((0,),)
        data = pack([list(row) for row in pixels], layout)
        if tuple(tuple(row) for row in unpack(data, len(pixels[0]), len(pixels), layout)) != pixels:
            raise ValueError('pack/unpack pixel mismatch')
        return OutputRecord(element.id, indices[element.id], element.kind, key, pixels, data,
                            advance, baseline, instance.id if instance else '', origin,
                            tuple(asdict(instance.rect).values()) if instance else None, element.name)

    if target in ('independent', 'bundle'):
        for eid, element in doc.elements.items():
            if eid not in selected:
                continue
            result = generated[eid]
            if element.kind == 'text':
                for key, glyph in result.glyphs.items():
                    _encoded_key(key, options['encoding'])  # strict before producing any artifact
                    records.append(record(element, glyph.pixels, key, glyph.advance, glyph.baseline))
            else:
                records.append(record(element, result.pixels))
    screen_pixels = ()
    animation_events = ()
    parts = []
    if needs_screen:
        texts, images = {}, {}
        for item in visible:
            element, raster = doc.elements[item.element_id], generated[item.element_id]
            if element.kind == 'text':
                result = layout_text(element, item.rect, item.presentation,
                                     (screen.width, screen.height), generated=raster)
                texts[item.id] = result
                warnings.extend(d.message for d in result.diagnostics)
                origin = result.raster_origin
            else:
                result = fit_image(raster, item.rect, item.presentation.fit)
                images[item.id] = result
                origin = result.origin
                if (item.rect.x < 0 or item.rect.y < 0 or item.rect.x + item.rect.width > screen.width
                        or item.rect.y + item.rect.height > screen.height):
                    warnings.append(f'{element.name}: frame outside screen')
                if any(bit and not (0 <= origin[0] + x < screen.width and 0 <= origin[1] + y < screen.height)
                       for y, row in enumerate(result.pixels) for x, bit in enumerate(row)):
                    warnings.append(f'{element.name}: ink outside screen')
            parts.append(record(element, result.pixels, instance=item, origin=origin))
        screen_pixels = compose_screen(screen, texts, images)
        # Validate receiving-side clipping of decoded parts, not just source rasters.
        reconstructed = [bytearray(screen.width) for _ in range(screen.height)]
        for part in parts:
            decoded = unpack(part.data, part.width, part.height, layout)
            ox, oy = part.origin
            for y in range(max(0, -oy), min(part.height, screen.height - oy)):
                for x in range(max(0, -ox), min(part.width, screen.width - ox)):
                    reconstructed[oy + y][ox + x] |= decoded[y][x]
        if tuple(tuple(row) for row in reconstructed) != screen_pixels:
            raise ValueError('decoded parts do not reconstruct formal screen')
        if target == 'page':
            # Page has no shared-element identity; its dimensions are the actual screen.
            records = [record(doc.elements[visible[0].element_id], screen_pixels)]
        else:
            records.extend(parts)
    if not records:
        raise ValueError('empty output: select elements containing glyphs or an image')
    if animation_callbacks:
        active = [(item, item.animation) for item in visible if item.animation.type != 'static']
        if not active:
            raise ValueError('animation callbacks require a visible non-static instance')
        if options['template'] not in ('standard', 'c51'):
            raise ValueError('animation callbacks support only standard/c51 templates')
        by_id = {record.instance_id: index for index, record in enumerate(records) if record.instance_id}
        animation_events = tuple((by_id[item.id], item.animation) for item, _ in active)
    snapshot = RenderSnapshot(identity, target, options['symbol'], tuple(asdict(layout).items()),
                              tuple(options.items()), tuple(records), tuple(dict.fromkeys(warnings)),
                              tuple(sources), tuple(doc.elements[eid].kind for eid in doc.elements if eid in selected),
                              screen_pixels, (screen.width, screen.height) if needs_screen else None,
                              animation_events)
    validate_snapshot(snapshot, doc)
    return snapshot


def validate_snapshot(snapshot, current_document):
    if document_identity(current_document) != snapshot.identity:
        raise ValueError('stale output snapshot: document changed; check again')
    for source in snapshot.sources:
        status = check_source(source)
        if status.state != 'valid':
            raise ValueError(f'output source {status.state}: {status.detail}')


def _record_data(snapshot):
    records, binary = [], bytearray()
    for index, item in enumerate(snapshot.records):
        cp = ord(item.key) if item.key else 0
        records.append({'index': index, 'key': item.key, 'codepoint': cp,
                        'encoded_key': _encoded_key(item.key, snapshot.options['encoding']) if item.key else 0,
                        'offset': len(binary), 'byte_length': len(item.data), 'width': item.width,
                        'height': item.height, 'advance': item.advance, 'baseline': item.baseline,
                        'offset_x': 0, 'offset_y': 0, 'resource': item.element_index,
                        'element_id': item.element_id, 'kind': item.kind,
                        'instance_id': item.instance_id, 'origin': item.origin, 'frame': item.frame})
        binary.extend(item.data)
    return records, bytes(binary)


def render_files(snapshot):
    """Pure rendering; callers must revalidate sources/document before publication."""
    extra_files = {}
    name, options = snapshot.symbol, snapshot.options
    if snapshot.target in ('page', 'parts'):
        qualifier = 'unsigned char code' if options['template'] == 'c51' else 'const unsigned char'
        lines = ['/* Static v3 arrays; logical foreground OR; no driver or animation. */',
                 f'/* layout={json.dumps(dict(snapshot.layout_values), sort_keys=True)} */',
                 f'/* screen={snapshot.screen_size}; receiving side clips parts to screen. */']
        if options['template'] == 'c51':
            lines += ['#if !defined(__C51__) && !defined(__CX51__)', '#ifndef code', '#define code', '#endif', '#endif']
        for index, item in enumerate(snapshot.records):
            array = name + ('_page' if snapshot.target == 'page' else f'_part_{index}')
            lines += [f'/* instance={_comment(item.instance_id)} element={_comment(item.element_id)} name={_comment(item.name)} kind={item.kind}',
                      f' * x={item.origin[0]}, y={item.origin[1]}, frame={item.frame}, width={item.width}, height={item.height}; offsets baked; empty raster uses 1x1 zero. */',
                      f'{qualifier} {array}[{len(item.data)}] = {{', _hex_lines(item.data), '};']
        return {f'{name}_{snapshot.target}.c': ('\n'.join(lines) + '\n').encode('utf-8')}
    records, binary = _record_data(snapshot)
    # Reuse only byte/C formatting helpers, never old model validation/layout.
    max_index = max(r.element_index for r in snapshot.records)
    resources = [SimpleNamespace(kind='image') for _ in range(max_index + 1)]
    for item in snapshot.records:
        resources[item.element_index] = SimpleNamespace(kind=item.kind)
    project = SimpleNamespace(symbol=name, template=options['template'], layout=snapshot.layout, resources=resources)
    header, source = (_glyph_c_files if snapshot.target == 'independent' else _c_files)(project, binary, records)
    if snapshot.target == 'bundle':
        parts = [(n, r) for n, r in enumerate(snapshot.records) if r.instance_id]
        if parts:
            c51 = options['template'] == 'c51'
            uint, sint = ('unsigned long', 'long') if c51 else ('uint32_t', 'int32_t')
            declaration = f'typedef struct {{ {uint} record; {sint} x,y; }} {name}_part;\n'
            header = header.replace(b'#endif\n', (declaration + f'extern const {name}_part {name}_parts[{len(parts)}];\n#endif\n').encode('ascii')) if not c51 else header
            if c51:
                pos = header.rfind(b'#endif')
                header = header[:pos] + (declaration + f'extern const {name}_part code {name}_parts[{len(parts)}];\n').encode('ascii') + header[pos:]
            qualifier = ' code' if c51 else ''
            source += (f'\nconst {name}_part{qualifier} {name}_parts[{len(parts)}] = {{\n' +
                       '\n'.join(f'    {{{n}UL, {r.origin[0]}L, {r.origin[1]}L}},' for n, r in parts) + '\n};\n').encode('ascii')
        if snapshot.animation_events:
            c51 = options['template'] == 'c51'
            uint = 'unsigned long' if c51 else 'uint32_t'
            prefix = ('#if !defined(__C51__) && !defined(__CX51__)\n#ifndef code\n#define code\n#endif\n#endif\n' if c51 else '#include <stdint.h>\n')
            guard = f'{name.upper()}_ANIMATION_H'
            ah = (f'/* Software time callback: caller draws/clips parts; no hardware driver. */\n#ifndef {guard}\n#define {guard}\n{prefix}'
                  f'typedef struct {{ {uint} record,delay,duration,repeat; long dx,dy; unsigned char mode; }} {name}_animation_event;\n'
                  f'typedef struct {{ {uint} record; long x,y; unsigned char visible; {uint} reveal_q16; }} {name}_animation_frame;\n'
                  f'extern const {name}_animation_event {name}_animation_events[{len(snapshot.animation_events)}];\n'
                  f'int {name}_animation_at({uint} event_index, {uint} time_ms, long origin_x, long origin_y, {name}_animation_frame *out);\n#endif\n')
            kinds = {'reveal': 1, 'blink': 2, 'slide': 3}
            rows = '\n'.join(f'    {{{index}UL, {a.delay_ms}UL, {a.duration_ms}UL, {a.repeat}UL, {a.dx}L, {a.dy}L, {kinds[a.type]}}},'
                             for index, a in snapshot.animation_events)
            ac = (f'#include "{name}_animation.h"\nconst {name}_animation_event {name}_animation_events[{len(snapshot.animation_events)}] = {{\n{rows}\n}};\n'
                  f'int {name}_animation_at({uint} event_index, {uint} time_ms, long origin_x, long origin_y, {name}_animation_frame *out) {{\n'
                  f'    const {name}_animation_event *e; {uint} elapsed, cycle, remaining;\n'
                  f'    if (out == 0 || event_index >= {len(snapshot.animation_events)}UL) return 0;\n'
                  f'    e = &{name}_animation_events[event_index];\n'
                  f'    out->record = e->record; out->x = origin_x; out->y = origin_y; out->visible = 1; out->reveal_q16 = 65535U;\n'
                  f'    if (time_ms < e->delay) {{ out->visible = 0; out->reveal_q16 = 0; return 1; }}\n'
                  f'    elapsed = time_ms - e->delay;\n'
                  f'    if (elapsed >= e->duration * e->repeat) return 1;\n'
                  f'    cycle = elapsed % e->duration;\n'
                  f'    if (e->mode == 1) out->reveal_q16 = ({uint})(((cycle + 1UL) * 65535UL) / e->duration);\n'
                  f'    else if (e->mode == 2 && cycle >= (e->duration + 1UL) / 2UL) {{ out->visible = 0; out->reveal_q16 = 0; }}\n'
                  f'    else if (e->mode == 3) {{\n'
                  f'        remaining = e->duration - cycle;\n'
                  f'        out->x += (e->dx < 0 ? -1L : 1L) * ((e->dx < 0 ? -e->dx : e->dx) * (long)remaining / (long)e->duration);\n'
                  f'        out->y += (e->dy < 0 ? -1L : 1L) * ((e->dy < 0 ? -e->dy : e->dy) * (long)remaining / (long)e->duration);\n'
                  f'    }}\n    return 1;\n}}\n')
            extra_files[f'{name}_animation.h'] = ah.encode('ascii')
            extra_files[f'{name}_animation.c'] = ac.encode('ascii')


    manifest = {'format': 'fontstudio-native-v3', 'version': 1, 'target': snapshot.target,
                'symbol': name, 'encoding': options['encoding'], 'template': options['template'],
                'layout': dict(snapshot.layout_values), 'records': records,
                'screen_size': snapshot.screen_size, 'byte_length': len(binary),
                'sha256': hashlib.sha256(binary).hexdigest(), 'warnings': snapshot.warnings,
                'c_storage': 'per-glyph-arrays' if snapshot.target == 'independent' else 'indexed'}
    if snapshot.animation_events:
        manifest['animation_callbacks'] = 'software-event-table-v1'
    files = {f'{name}.h': header, f'{name}.c': source, f'{name}.bin': binary,
             f'{name}.json': (json.dumps(manifest, ensure_ascii=True, sort_keys=True, indent=2) + '\n').encode('utf-8')}
    files.update(extra_files)
    if options['template'] == 'asm':
        files[f'{name}.asm'] = (f'{name}_data:\n' + '\n'.join('    DB ' + ', '.join(f'0{v:02X}H' for v in binary[n:n+12]) for n in range(0, len(binary), 12)) + '\n').encode('ascii')
    if options['template'] == 'custom':
        files[f'{name}.txt'] = options['custom_template'].format(name=name, data=_hex_lines(binary)).encode('utf-8')
    return files


def _cancel(cancel):
    if cancel and cancel():
        raise InterruptedError('output cancelled before commit')


def commit_files(files, directory, *, check, cancel=None, protected=()):
    """Stage, verify, guard, replace and roll back; no cancellation during commit."""
    _cancel(cancel)
    check()
    destination = Path(directory).resolve()
    targets = [destination / name for name in files]
    forbidden = {Path(p).resolve() for p in protected}
    for name, target in zip(files, targets):
        if Path(name).name != name or target.resolve() in forbidden:
            raise ValueError('output must not overwrite source files or escape directory')
        if target.is_symlink() or (target.exists() and not target.is_file()):
            raise ValueError('output target must be a regular file')
    destination.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix='.fontstudio-v3-', dir=destination))
    backups, committed, keep = {}, [], False
    try:
        for number, (name, payload) in enumerate(files.items()):
            _cancel(cancel)
            stage = staging / name
            with stage.open('wb') as stream:
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
            if stage.read_bytes() != payload:
                raise OSError('staged output verification failed')
            target = destination / name
            if target.exists():
                backup = staging / f'backup-{number}'
                shutil.copy2(target, backup)
                backups[target] = backup
        _cancel(cancel)
        check()  # A cancellation callback may process UI events and invalidate dependencies.
        try:
            for target in targets:
                os.replace(staging / target.name, target)
                committed.append(target)
        except BaseException as original:
            failures = []
            for target in reversed(committed):
                try:
                    if target in backups:
                        os.replace(backups[target], target)
                    else:
                        target.unlink(missing_ok=True)
                except OSError as exc:
                    failures.append(str(exc))
            if failures:
                keep = True
                raise OSError(f'rollback incomplete; backups retained at {staging}: {failures}') from original
            raise
    finally:
        if not keep:
            shutil.rmtree(staging)
    return targets


def _guard(snapshot, current_document, allow_warnings):
    if snapshot.warnings and not allow_warnings:
        raise ValueError('warnings require explicit confirmation for this snapshot')
    validate_snapshot(snapshot, current_document() if callable(current_document) else current_document)


def export_snapshot(snapshot, directory, *, current_document, cancel=None, allow_warnings=False):
    check = lambda: _guard(snapshot, current_document, allow_warnings)
    check()
    files = render_files(snapshot)
    protected = [s.path for s in snapshot.sources if isinstance(s, FontSource)]
    return commit_files(files, directory, check=check, cancel=cancel, protected=protected)


def export_u8g2_snapshot(snapshot, output, converter, *, current_document, cancel=None, allow_warnings=False):
    from fontstudio.adapters.u8g2 import export_u8g2
    if (snapshot.target != 'independent' or snapshot.element_kinds != ('text',)
            or snapshot.options['encoding'] != 'unicode'):
        raise ValueError('u8g2 requires one text element and Unicode encoding')
    glyphs = [Glyph(key=r.key, codepoint=ord(r.key), pixels=[list(row) for row in r.pixels],
                    advance=r.advance, baseline=r.baseline, offset_x=0, offset_y=0) for r in snapshot.records]
    check = lambda: _guard(snapshot, current_document, allow_warnings)
    check()
    _cancel(cancel)
    # Converter writes only scratch. Publication uses the same guarded transaction.
    with tempfile.TemporaryDirectory(prefix='fontstudio-v3-u8g2-', dir=os.environ.get('PI_SCRATCH_DIR')) as work:
        staged = Path(work) / 'font.c'
        metadata = export_u8g2(glyphs, staged, snapshot.symbol, converter, cancel=cancel)
        target = Path(output).resolve()
        protected = [converter] + [s.path for s in snapshot.sources if isinstance(s, FontSource)]
        commit_files({target.name: staged.read_bytes()}, target.parent, check=check, cancel=cancel, protected=protected)
    return metadata


class ByteInspector:
    """Actual storage-byte groups. Stepping changes only this view state."""
    def __init__(self, record, layout):
        self.record, self.layout = record, layout
        self.mapping = pixel_map(record.width, record.height, layout)
        self.position = 0
        self.mode = 'locate'
        self.active = False

    def start(self, mode='locate'):
        if mode not in ('locate', 'write'):
            raise ValueError('byte inspection mode must be locate/write')
        self.position, self.mode, self.active = 0, mode, True

    def step(self):
        self.position = min(len(self.record.data), self.position + 1)
        return self.position < len(self.record.data)

    @property
    def coordinates(self):
        return tuple((x, y, bit) for (x, y), (byte, bit) in self.mapping.items() if byte == self.position)

    @property
    def pixels(self):
        if not self.active or self.mode == 'locate':
            return self.record.pixels
        return tuple(tuple(value if self.mapping[x, y][0] < self.position else 0
                           for x, value in enumerate(row)) for y, row in enumerate(self.record.pixels))

    def stop(self):
        self.active, self.position = False, 0
