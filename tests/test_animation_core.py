from copy import deepcopy
import json
import shutil
import subprocess

import pytest

from fontstudio.core.model import BuildResult, BuiltResource, Glyph, Project, Resource
from fontstudio.core.screen_layout import compose_layout, render_animation_frame
from fontstudio.exporters.raw import render_bundle
from fontstudio.validation.schema import project_from_dict, validate_project


def scene(animation=None):
    resource = Resource(id='r', kind='image', image_path='image.png', image_hash='ab' * 32, width=4, height=2)
    item = {'id': 'n', 'resource_id': 'r', 'key': 'r', 'x': 2, 'y': 1}
    if animation is not None:
        item['animation'] = animation
    project = Project(resources=[resource], screen_width=10, screen_height=5, screen_layout_enabled=True,
                      screen_items=[item])
    result = BuildResult([BuiltResource(deepcopy(resource), [Glyph('r', [[1, 1, 1, 1], [0, 1, 0, 0]], 4)])])
    return project, result


def test_old_nodes_are_static_and_manifest_omits_defaults():
    project, result = scene()
    validate_project(project)
    legacy = project_from_dict({'version': 1, 'screen_items': [project.screen_items[0]],
                                'resources': [{'id': 'r'}]})
    assert legacy.screen_items[0].get('animation') is None
    assert render_animation_frame(project, result, 0).pixels == compose_layout(project, result).pixels
    manifest = json.loads(render_bundle(project, result)['fontstudio_assets.json'])
    assert 'animation' not in manifest['screen_layout']['items'][0]
    assert not any(name.endswith('_animation.c') for name in render_bundle(project, result))


@pytest.mark.parametrize('animation', [
    {'type': 'explode'}, {'type': 'slide', 'duration_ms': 0},
    {'type': 'blink', 'repeat': 65536}, {'type': 'reveal', 'delay_ms': -1},
    {'type': 'slide', 'dx': True}, {'type': 'static', 'bogus': 1},
])
def test_invalid_animation_rejected(animation):
    project, _ = scene(animation)
    with pytest.raises(ValueError):
        validate_project(project)


def test_effect_frames_are_deterministic_and_non_mutating():
    for kind in ('reveal', 'blink', 'slide'):
        project, result = scene({'type': kind, 'duration_ms': 8, 'repeat': 1, 'dx': 4, 'dy': 0})
        original = deepcopy(result.resources[0].glyphs[0].pixels)
        a = render_animation_frame(project, result, 4)
        b = render_animation_frame(project, result, 4)
        assert a.pixels == b.pixels and len(a.pixels) == 5 and len(a.pixels[0]) == 10
        assert result.resources[0].glyphs[0].pixels == original
        if kind == 'reveal':
            assert sum(map(sum, a.pixels)) < sum(map(sum, compose_layout(project, result).pixels))
        elif kind == 'blink':
            assert sum(map(sum, a.pixels)) == 0
        else:
            assert a.pixels[1][6] == 1


def test_animation_export_c_is_deterministic_and_compiles(tmp_path):
    gcc = shutil.which('gcc')
    if not gcc:
        pytest.skip('GCC unavailable')
    project, result = scene({'type': 'slide', 'delay_ms': 2, 'duration_ms': 10, 'repeat': 2, 'dx': 3})
    files = render_bundle(project, result)
    assert files == render_bundle(project, result)
    manifest = json.loads(files['fontstudio_assets.json'])
    assert manifest['screen_layout']['items'][0]['animation']['type'] == 'slide'
    for name, payload in files.items():
        (tmp_path / name).write_bytes(payload)
    (tmp_path / 'check.c').write_text(
        '#include "fontstudio_assets_animation.h"\n'
        'static int called; static void cb(uint32_t g,int32_t x,int32_t y,unsigned char v,uint32_t p){called+=(g==0 && x>=2 && y==1 && v && p==65535U);}\n'
        'int main(void){fontstudio_assets_animation_play(5,cb);return called!=1;}\n')
    run = subprocess.run([gcc, '-std=c99', '-Wall', '-Wextra', '-Werror', str(tmp_path / 'fontstudio_assets_animation.c'),
                          str(tmp_path / 'check.c'), '-o', str(tmp_path / 'check')], capture_output=True, text=True)
    assert run.returncode == 0, run.stderr
    assert subprocess.run([str(tmp_path / 'check')]).returncode == 0


def test_reveal_export_c_reports_fractional_progress(tmp_path):
    gcc = shutil.which('gcc')
    if not gcc:
        pytest.skip('GCC unavailable')
    project, result = scene({'type': 'reveal', 'delay_ms': 2, 'duration_ms': 10})
    files = render_bundle(project, result)
    for name, payload in files.items():
        (tmp_path / name).write_bytes(payload)
    (tmp_path / 'check.c').write_text(
        '#include "fontstudio_assets_animation.h"\n'
        'static int called; static void cb(uint32_t g,int32_t x,int32_t y,unsigned char v,uint32_t p){called+=(g==0 && x==2 && y==1 && v && p==39321U);}\n'
        'int main(void){fontstudio_assets_animation_play(7,cb);return called!=1;}\n')
    run = subprocess.run([gcc, '-std=c99', '-Wall', '-Wextra', '-Werror', str(tmp_path / 'fontstudio_assets_animation.c'),
                          str(tmp_path / 'check.c'), '-o', str(tmp_path / 'check')], capture_output=True, text=True)
    assert run.returncode == 0, run.stderr
    assert subprocess.run([str(tmp_path / 'check')]).returncode == 0


def test_independent_arrays_omit_animation_player_but_keep_layout_metadata():
    project, result = scene({'type': 'slide', 'duration_ms': 10, 'dx': 3})
    files = render_bundle(project, result, per_glyph=True)
    assert not any('_animation.' in name for name in files)
    assert '_animation_play' not in files['fontstudio_assets.c'].decode('utf-8')
    assert 'fontstudio_assets_layout.h' in files
    manifest = json.loads(files['fontstudio_assets.json'])
    assert manifest['screen_layout']['items'][0]['animation']['type'] == 'slide'
