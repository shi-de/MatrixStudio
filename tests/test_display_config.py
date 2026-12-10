import json
from dataclasses import asdict
from copy import deepcopy

import pytest

from fontstudio.core.engine import build_project, default_font, file_hash
from fontstudio.core.model import Project, Resource
from fontstudio.core.display_preview import OledRefreshConfig, oled_refresh_steps
from fontstudio.exporters.raw import render_bundle
from fontstudio.project.storage import load_project, save_project
from fontstudio.validation.schema import project_from_dict


def test_oled_refresh_config_roundtrip_and_legacy_defaults_do_not_change_static_exports(tmp_path):
    font = default_font()
    project = Project(resources=[Resource(id='r', text='A', font_path=font, font_hash=file_hash(font))])
    result = build_project(project)
    before = render_bundle(project, result)
    project.oled_refresh = {
        'buffer_mode': 'full', 'api': 'u8x8', 'controller': 'ssd1306',
        'tile_area': [0, 0, 1, 1],
    }
    path = tmp_path / 'refresh.fontproj'
    save_project(project, path)
    loaded = load_project(path)
    assert loaded.oled_refresh == project.oled_refresh
    assert render_bundle(loaded, result) == before
    legacy = project_from_dict({'version': 1, 'resources': [{'id': 'legacy'}]})
    assert legacy.oled_refresh == {}
    assert [step['kind'] for step in oled_refresh_steps(
        [[0] * 8 for _ in range(8)], OledRefreshConfig())] == [
            'draw_full_buffer', 'commit_full_buffer']


@pytest.mark.parametrize('config', [
    {'buffer_mode': 'partial'}, {'api': 'unknown'}, {'controller': 'other'},
    {'buffer_mode': 'full', 'api': 'u8x8', 'controller': 'ssd1306', 'tile_area': [0, 0, 2, 1]},
])
def test_oled_refresh_config_rejects_unverified_or_out_of_bounds_values(config):
    project = Project(resources=[Resource(id='r')], screen_width=8, screen_height=8,
                      oled_refresh=config)
    from fontstudio.validation.schema import validate_project
    with pytest.raises(ValueError):
        validate_project(project)


def test_legacy_project_opens_generates_saves_and_keeps_static_exports_identical(tmp_path):
    font = default_font()
    legacy = Project(resources=[Resource(id='legacy', text='A', font_path=font,
                                        font_hash=file_hash(font))])
    legacy_data = asdict(legacy)
    legacy_data.pop('oled_refresh')
    legacy_path = tmp_path / 'legacy.fontproj'
    legacy_path.write_text(json.dumps(legacy_data), encoding='utf-8')

    opened = load_project(legacy_path)
    assert opened.oled_refresh == {}
    result = build_project(opened)
    assert not result.errors
    baseline = render_bundle(opened, result)
    assert any(name.endswith('.c') for name in baseline)
    assert any(name.endswith('.bin') for name in baseline)
    assert any(name.endswith('.json') for name in baseline)

    saved_path = tmp_path / 'saved.fontproj'
    save_project(opened, saved_path)
    reopened = load_project(saved_path)
    regenerated = build_project(reopened)
    assert not regenerated.errors
    assert render_bundle(reopened, regenerated) == baseline

    reopened.oled_refresh = {'buffer_mode': 'page', 'api': 'u8g2',
                             'controller': '', 'tile_area': None}
    refresh_saved_path = tmp_path / 'saved-with-refresh.fontproj'
    save_project(reopened, refresh_saved_path)
    refresh_reopened = load_project(refresh_saved_path)
    refresh_result = build_project(refresh_reopened)
    assert render_bundle(refresh_reopened, refresh_result) == baseline
