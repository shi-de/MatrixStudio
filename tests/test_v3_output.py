"""Stage 09 actual byte/receiver/C/transaction checks, independent expected pixels."""
from copy import deepcopy
from dataclasses import asdict, replace
import io
import itertools
import json
import os
from pathlib import Path
import re
import shutil
import subprocess

from PIL import Image
import pytest

from fontstudio.core.engine import default_font, file_hash
from fontstudio.core.model import Layout
from fontstudio.core.packing import unpack
from fontstudio.v3.model import (Element, FontSource, ImageSource, ImageParameters, Instance,
                                 Presentation, ProjectDocument, Rect, PixelOverride, override_signature)
from fontstudio.v3.text import generate_text, layout_text, RENDERER_VERSION
from fontstudio.v3.image import generate_image, fit_image
from fontstudio.v3 import output
from fontstudio.v3.storage import save_project, load_project


def image_document():
    image = Image.new('RGB', (3, 2))
    image.putdata([(0,0,0), (255,255,255), (0,0,0), (255,255,255), (0,0,0), (255,255,255)])
    buffer = io.BytesIO()
    image.save(buffer, 'PNG')
    element = Element.image_element('图*/??片', ImageSource.from_bytes(buffer.getvalue(), 'deleted.png'),
                                    ImageParameters(base_width=3, base_height=2))
    element.id = 'picture'
    doc = ProjectDocument(elements={element.id: element})
    doc.export_settings = {'output': {'symbol': 'assets'}}
    return doc


@pytest.fixture
def mixed(tmp_path):
    doc = image_document()
    font = Path(default_font())
    text = Element.text_element('ABA\nB ', '文字', FontSource(str(font), file_hash(font)))
    text.id = 'text'
    text.text_parameters = replace(text.text_parameters, width=13, height=17, offset_x=-2, spacing=-15)
    g = generate_text(text).glyphs['A']
    pixels = [list(row) for row in g.pixels]
    pixels[0][0] ^= 1
    text.glyph_overrides['A'] = PixelOverride(tuple(map(tuple, pixels)), g.width, g.height,
                                           override_signature(text, RENDERER_VERSION, 'A'))
    doc.elements[text.id] = text
    screen = doc.screens[doc.active_screen_id]
    screen.width, screen.height = 31, 19
    screen.instances = {
        'image': Instance('image', 'picture', Rect(-2, -1, 7, 5), Presentation(fit='stretch')),
        'text-placement': Instance('text-placement', 'text', Rect(-3, 2, 9, 5), Presentation(wrap='none', align='right')),
        'shared': Instance('shared', 'text', Rect(14, 0, 8, 17), Presentation(overflow='clip')),
        'hidden': Instance('hidden', 'picture', Rect(27, 15, 7, 5), Presentation(), visible=False),
    }
    return doc


@pytest.mark.parametrize('values, expected', [({}, b'\x01\x02\x01'), ({'reverse_y': True}, b'\x02\x01\x02'),
                                             ({'mode': 'row', 'bit_order': 'msb'}, b'\xa0\x40')])
def test_hand_calculated_bytes(values, expected):
    doc = image_document()
    doc.export_settings['bytes'] = {**asdict(Layout()), **values}
    snapshot = output.render_snapshot(doc)
    assert snapshot.records[0].pixels == ((1,0,1), (0,1,0))
    assert snapshot.records[0].data == expected


LAYOUTS = [dict(zip(('mode','bit_order','reverse_x','reverse_y','active_low','pad_bit','align'), values))
           for values in itertools.product(('row','column','page'), ('lsb','msb'), (False,True), (False,True), (False,True), (0,1), (False,True))]


@pytest.mark.parametrize('layout', LAYOUTS)
def test_all_layouts_decode_parts_and_page_to_formal_pixels(mixed, layout):
    mixed.export_settings['bytes'] = layout
    parts = output.render_snapshot(mixed, 'parts')
    page = output.render_snapshot(mixed, 'page')
    screen = mixed.screens[mixed.active_screen_id]
    # Independent receiver builds pixels from official placement positions, never output records.
    expected = [[0]*screen.width for _ in range(screen.height)]
    for instance in screen.instances.values():
        if not instance.visible:
            continue
        element = mixed.elements[instance.element_id]
        if element.kind == 'image':
            raster = fit_image(generate_image(element), instance.rect, instance.presentation.fit)
            origin = raster.origin
        else:
            raster = layout_text(element, instance.rect, instance.presentation)
            origin = raster.raster_origin
        for y, row in enumerate(raster.pixels):
            for x, bit in enumerate(row):
                if 0 <= x+origin[0] < screen.width and 0 <= y+origin[1] < screen.height:
                    expected[y+origin[1]][x+origin[0]] |= bit
    assert page.screen_pixels == parts.screen_pixels == tuple(map(tuple, expected))
    assert unpack(page.records[0].data, screen.width, screen.height, Layout(**layout)) == expected
    rebuilt = [[0]*screen.width for _ in range(screen.height)]
    for record in parts.records:
        for y, row in enumerate(unpack(record.data, record.width, record.height, Layout(**layout))):
            for x, bit in enumerate(row):
                ox, oy = record.origin
                if 0 <= x+ox < screen.width and 0 <= y+oy < screen.height:
                    rebuilt[y+oy][x+ox] |= bit
    assert rebuilt == expected
    assert len(parts.records) == 3
    assert parts.records[1].origin != (screen.instances['text-placement'].rect.x, screen.instances['text-placement'].rect.y)


def test_independent_no_placement_multi_font_space_determinism_and_roundtrip(mixed, tmp_path):
    text = deepcopy(mixed.elements['text'])
    text.id = 'other-font'
    other_font = Path('C:/Windows/Fonts/seguisym.ttf')
    text.source = FontSource(str(other_font), file_hash(other_font))
    text.glyph_settings['A'] = {'weight': 25}
    text.glyph_overrides.clear()
    mixed.elements[text.id] = text
    mixed.screens[mixed.active_screen_id].instances.clear()
    snapshot = output.render_snapshot(mixed)
    files = output.render_files(snapshot)
    manifest = json.loads(files['assets.json'])
    names = [r['array'] for r in manifest['records']]
    assert len(set(names)) == len(names)
    assert 'assets_r1_u0041' in names and 'assets_r2_u0041' in names
    space = next(r for r in snapshot.records if r.key == ' ')
    assert not any(map(any, space.pixels)) and space.advance == -2
    assert output.render_files(output.render_snapshot(mixed)) == files
    path = tmp_path / 'saved.fontproj'
    save_project(mixed, path)
    assert output.render_files(output.render_snapshot(load_project(path))) == files
    for target in ('page', 'parts'):
        with pytest.raises(ValueError, match='visible'):
            output.render_snapshot(mixed, target)


def test_unicode_non_bmp_and_encoding_boundary():
    # A real installed font containing Deseret; generation still checks coverage.
    font = Path('C:/Windows/Fonts/seguisym.ttf')
    assert font.exists()
    element = Element.text_element('\U00010400 ', 'nonbmp', FontSource(str(font), file_hash(font)))
    doc = ProjectDocument(elements={element.id: element})
    files = output.render_files(output.render_snapshot(doc))
    assert b'u10400' in files['fontstudio_assets.c']
    doc.export_settings = {'output': {'encoding': 'gbk'}}
    with pytest.raises(UnicodeEncodeError):
        output.render_snapshot(doc)


@pytest.mark.parametrize('target', ['independent','bundle','page','parts'])
@pytest.mark.parametrize('template', ['standard','c51'])
@pytest.mark.parametrize('mode', ['row','column','page'])
def test_generated_c_compile_execute_bytes_and_pixels(mixed, tmp_path, target, template, mode):
    gcc = shutil.which('gcc')
    assert gcc, 'stage09 C verification needs available GCC'
    mixed.export_settings['output'] = {'symbol': 'assets', 'template': template}
    mixed.export_settings['bytes'] = {'mode': mode, 'reverse_y': True, 'reverse_x': True,
                                      'active_low': True, 'pad_bit': 1, 'bit_order': 'msb', 'align': False}
    snapshot = output.render_snapshot(mixed, target)
    files = output.render_files(snapshot)
    for name, data in files.items():
        (tmp_path/name).write_bytes(data)
    if target == 'bundle':
        statements = []
        for n, record in enumerate(snapshot.records):
            for y, row in enumerate(record.pixels):
                for x, bit in enumerate(row):
                    statements.append(f'if(assets_get_pixel({n},{x},{y})!={bit}) return 1;')
        harness = '#include "assets.h"\nint main(void){\n' + '\n'.join(statements) + '\nreturn 0;}\n'
        sources = [tmp_path/'assets.c']
    else:
        if target == 'independent':
            manifest = json.loads(files['assets.json'])
            arrays = [r['array'] for r in manifest['records']]
            includes = '#include "assets.h"\n'
            sources = [tmp_path/'assets.c']
        else:
            arrays = ['assets_page'] if target == 'page' else [f'assets_part_{n}' for n in range(len(snapshot.records))]
            includes = f'#include "assets_{target}.c"\n'
            sources = []
        checks = [f'if({name}[{i}]!={byte}) return 1;' for name, record in zip(arrays, snapshot.records) for i, byte in enumerate(record.data)]
        harness = includes + 'int main(void){\n' + '\n'.join(checks) + '\nreturn 0;}\n'
    (tmp_path/'main.c').write_text(harness, encoding='utf-8')
    exe = tmp_path/'verify.exe'
    compiled = subprocess.run([gcc, '-std=c99', '-Wall', '-Wextra', '-Werror', *map(str, sources), str(tmp_path/'main.c'), '-o', str(exe)], capture_output=True, timeout=30)
    assert compiled.returncode == 0, compiled.stderr.decode(errors='replace')
    assert subprocess.run([str(exe)], timeout=10).returncode == 0


@pytest.mark.parametrize('cancel_at', [1,3,6])
def test_cancel_preserves_all_old_artifacts(tmp_path, cancel_at):
    doc = image_document()
    snapshot = output.render_snapshot(doc)
    old = {name: b'OLD '+name.encode() for name in output.render_files(snapshot)}
    for name, data in old.items():
        (tmp_path/name).write_bytes(data)
    calls = 0
    def cancel():
        nonlocal calls
        calls += 1
        return calls >= cancel_at
    with pytest.raises(InterruptedError):
        output.export_snapshot(snapshot, tmp_path, current_document=doc, cancel=cancel)
    assert {p.name:p.read_bytes() for p in tmp_path.iterdir()} == old


def test_commit_failure_rolls_back_and_removes_new_files(tmp_path, monkeypatch):
    doc = image_document()
    snapshot = output.render_snapshot(doc)
    old = {'assets.c': b'OLD C', 'assets.json': b'OLD JSON'}
    for name, data in old.items():
        (tmp_path/name).write_bytes(data)
    original = output.os.replace
    calls = 0
    def fail(source, target):
        nonlocal calls
        calls += 1
        if calls == 3:
            raise OSError('injected commit failure')
        original(source, target)
    monkeypatch.setattr(output.os, 'replace', fail)
    with pytest.raises(OSError, match='injected'):
        output.export_snapshot(snapshot, tmp_path, current_document=doc)
    assert {p.name:p.read_bytes() for p in tmp_path.iterdir()} == old


@pytest.mark.parametrize('change', ['document','source'])
def test_final_guard_after_staging_keeps_old_outputs(mixed, tmp_path, change):
    # Isolate the source before injecting an external mutation.
    original_source = mixed.elements['text'].source
    copied_font = tmp_path / 'guard-font.ttc'
    shutil.copyfile(original_source.path, copied_font)
    mixed.elements['text'].source = replace(original_source, path=str(copied_font))
    snapshot = output.render_snapshot(mixed)
    destination = tmp_path/'out'
    destination.mkdir()
    old = {'assets.c': b'OLD'}
    (destination/'assets.c').write_bytes(b'OLD')
    count = 0
    def current():
        nonlocal count
        count += 1
        if count == 3:  # guard before render, before stage, and immediately before commit
            if change == 'source':
                Path(mixed.elements['text'].source.path).write_bytes(b'changed')
            else:
                mixed.name = 'changed'
        return mixed
    with pytest.raises(ValueError):
        output.export_snapshot(snapshot, destination, current_document=current, allow_warnings=True)
    assert {p.name:p.read_bytes() for p in destination.iterdir()} == old


def test_warnings_animation_templates_and_filter_rejections(mixed, tmp_path):
    snapshot = output.render_snapshot(mixed, 'page')
    assert snapshot.warnings
    with pytest.raises(ValueError, match='warnings'):
        output.export_snapshot(snapshot, tmp_path, current_document=mixed)
    with pytest.raises(ValueError, match='animation'):
        output.render_snapshot(mixed, animation_callbacks=True)
    with pytest.raises(ValueError, match='filter'):
        output.render_snapshot(mixed, 'parts', ['text'])
    for template, suffix in [('asm','.asm'),('custom','.txt')]:
        mixed.export_settings['output'] = {'symbol':'assets', 'template':template, 'custom_template':'{name}\n{data}'}
        assert 'assets'+suffix in output.render_files(output.render_snapshot(mixed))
        with pytest.raises(ValueError, match='templates'):
            output.render_snapshot(mixed, 'page')


@pytest.mark.parametrize('layout', LAYOUTS)
def test_byte_inspector_real_bits_padding_and_restore(layout):
    doc = image_document()
    doc.export_settings['bytes'] = layout
    snapshot = output.render_snapshot(doc)
    record = snapshot.records[0]
    inspector = output.ByteInspector(record, snapshot.layout)
    inspector.start('locate')
    seen = set()
    while inspector.position < len(record.data):
        for x, y, bit in inspector.coordinates:
            assert ((record.data[inspector.position] >> bit) & 1) ^ layout['active_low'] == record.pixels[y][x]
            seen.add((x,y))
        inspector.step()
    assert seen == {(x,y) for x in range(3) for y in range(2)}
    inspector.start('write')
    assert inspector.pixels == ((0,0,0),(0,0,0))
    while inspector.step():
        pass
    assert inspector.pixels == record.pixels
    inspector.stop()
    assert inspector.pixels == record.pixels


def test_final_cancel_callback_mutation_is_rechecked_before_commit(tmp_path):
    document = image_document()
    snapshot = output.render_snapshot(document)
    files = output.render_files(snapshot)
    for name in files:
        (tmp_path/name).write_bytes(b'OLD')
    calls = 0
    def cancel():
        nonlocal calls
        calls += 1
        if calls == len(files) + 2:
            document.name = 'changed during final event pump'
        return False
    with pytest.raises(ValueError, match='stale'):
        output.export_snapshot(snapshot, tmp_path, current_document=document, cancel=cancel)
    assert {p.name:p.read_bytes() for p in tmp_path.iterdir()} == {name:b'OLD' for name in files}
