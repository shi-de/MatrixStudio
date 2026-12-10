from copy import deepcopy
import json
import re
import subprocess

from PIL import Image
import pytest

from fontstudio.core.engine import build_project, default_font, file_hash
from fontstudio.core.model import Layout, Project, Resource
from fontstudio.core.packing import pack, unpack
from fontstudio.exporters.page_arrays import render_page_arrays
from fontstudio.exporters.raw import export_bundle, render_bundle


@pytest.fixture
def scene(tmp_path):
    path = tmp_path / 'icon.png'
    image = Image.new('L', (5, 9), 255)
    for x, y in [(0, 0), (4, 8), (1, 3), (3, 3)]:
        image.putpixel((x, y), 0)
    image.save(path)
    font = default_font()
    project = Project(symbol='scene', screen_width=13, screen_height=17, resources=[
        Resource(id='blank', font_path='', font_hash=''),
        Resource(id='picture', kind='image', image_path=str(path), image_hash=file_hash(path), width=5, height=9),
        Resource(id='text', text='A', font_path=font, font_hash=file_hash(font), width=9, height=11),
    ], screen_layout_enabled=True, screen_items=[
        {'id': 'icon*/??/\n', 'resource_id': 'picture', 'key': 'picture', 'x': -1, 'y': 3},
        {'id': 'letter', 'resource_id': 'text', 'key': 'A', 'x': 4, 'y': 6},
        {'id': 'repeat', 'resource_id': 'picture', 'key': 'picture', 'x': 8, 'y': 12},
    ])
    result = build_project(project)
    assert not result.errors
    return project, result


def arrays(source):
    return [(name, bytes(int(value, 16) for value in re.findall(r'0x([0-9A-F]{2})', body)))
            for name, body in re.findall(r'(scene_\w+)\[\d+\] = \{(.*?)\};', source, re.S)]


@pytest.mark.parametrize('mode', ['page', 'parts'])
@pytest.mark.parametrize('template', ['standard', 'c51'])
@pytest.mark.parametrize('layout', [Layout('page'), Layout('row', 'msb', True, True, True, 1, False),
                                   Layout('column', 'lsb', False, True, False, 1, True)])
def test_page_arrays_pixels_coordinates_and_standalone_c(scene, tmp_path, mode, template, layout):
    project, result = scene
    project.layout, project.template = layout, template
    before = deepcopy((project, result))
    files = render_page_arrays(project, result, mode)
    assert (project, result) == before
    assert files == render_page_arrays(project, result, mode)
    assert list(files) == [f'scene_{mode}.c']
    source = next(iter(files.values())).decode('utf-8')
    assert '#include' not in source and '_animation_play' not in source and '_get_pixel' not in source
    extracted = arrays(source)
    lookup = {(built.resource.id, g.key): g for built in result.resources for g in built.glyphs}
    expected = [[0] * 13 for _ in range(17)]
    for item in project.screen_items:
        glyph = lookup[(item['resource_id'], item['key'])]
        for y, row in enumerate(glyph.pixels):
            for x, on in enumerate(row):
                dx, dy = x + item['x'], y + item['y']
                if on and 0 <= dx < 13 and 0 <= dy < 17:
                    expected[dy][dx] = 1
    if mode == 'page':
        assert len(extracted) == 1
        assert unpack(extracted[0][1], 13, 17, layout) == expected
    else:
        assert len(extracted) == len(project.screen_items)
        for index, item in enumerate(project.screen_items):
            glyph = lookup[(item['resource_id'], item['key'])]
            assert extracted[index] == (f'scene_part_{index}', pack(glyph.pixels, layout))
            assert f'x={item["x"]}, y={item["y"]}' in source
    paths = export_bundle(project, result, tmp_path / mode, array_mode=mode)
    assert {p.name: p.read_bytes() for p in paths} == files
    verify = tmp_path / 'verify.c'
    statements = '\n'.join(f'fwrite({name},1,sizeof({name}),stdout);' for name, _ in extracted)
    verify.write_text('#include <stdio.h>\n#include <fcntl.h>\n#include <io.h>\n'
                      f'#include "{(tmp_path / mode / paths[0].name).as_posix()}"\n'
                      'int main(void) {_setmode(_fileno(stdout),_O_BINARY);\n' + statements + '\nreturn 0;}\n', encoding='utf-8')
    exe = tmp_path / 'verify.exe'
    checked = subprocess.run(['gcc', '-std=c99', '-Wall', '-Wextra', '-Werror', '-pedantic',
                              str(verify), '-o', str(exe)], capture_output=True, timeout=30)
    assert checked.returncode == 0, checked.stderr
    actual = subprocess.run([str(exe)], capture_output=True, check=True, timeout=10).stdout
    assert actual == b''.join(payload for _, payload in extracted)


@pytest.mark.parametrize('mode', ['page', 'parts'])
def test_missing_empty_or_stale_page_rejected_before_writing(scene, tmp_path, mode):
    project, result = scene
    output = tmp_path / 'output'
    project.screen_items[0]['resource_id'] = 'deleted'
    with pytest.raises(ValueError, match='引用缺失'):
        export_bundle(project, result, output, array_mode=mode)
    assert not output.exists()
    project.screen_items = []
    with pytest.raises(ValueError, match='自由布局'):
        render_page_arrays(project, result, mode)
    project.screen_items = [{'id': 'a', 'resource_id': 'text', 'key': 'A', 'x': 0, 'y': 0}]
    project.resources[-1].text = 'B'
    with pytest.raises(ValueError, match='stale'):
        render_page_arrays(project, result, mode)


def test_placeholder_does_not_shift_image_array_or_layout_reference(scene):
    project, result = scene
    files = render_bundle(project, result, per_glyph=True)
    manifest = json.loads(files['scene.json'])
    assert manifest['resources'][0]['id'] == 'picture'
    assert manifest['glyphs'][0]['array'] == 'scene_r0_image'
    assert manifest['screen_layout']['items'][0]['array'] == 'scene_r0_image'
    assert manifest['screen_layout']['items'][1]['array'] == 'scene_r1_u0041'


def test_page_export_cancellation_and_commit_failure_preserve_old_file(scene, tmp_path, monkeypatch):
    import fontstudio.exporters.raw as raw
    project, result = scene
    target = tmp_path / 'scene_page.c'
    target.write_bytes(b'original')
    with pytest.raises(InterruptedError):
        export_bundle(project, result, tmp_path, lambda: True, array_mode='page')
    assert target.read_bytes() == b'original'
    real_replace = raw.os.replace
    def fail_stage(source, destination):
        if str(source).endswith('scene_page.c'):
            raise OSError('simulated commit failure')
        return real_replace(source, destination)
    monkeypatch.setattr(raw.os, 'replace', fail_stage)
    with pytest.raises(OSError, match='simulated'):
        export_bundle(project, result, tmp_path, array_mode='page')
    assert target.read_bytes() == b'original'


@pytest.mark.parametrize('mode', ['page', 'parts'])
def test_page_animation_exports_authored_static_position(scene, mode):
    project, result = scene
    before = render_page_arrays(project, result, mode)
    project.screen_items[0]['animation'] = {'type': 'slide', 'duration_ms': 100, 'dx': 20}
    assert render_page_arrays(project, result, mode) == before
