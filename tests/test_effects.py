from copy import deepcopy
from dataclasses import asdict
import hashlib
import json

import pytest
from PIL import Image
from fontstudio.core.effects import prepare_gray, finish_pixels
from fontstudio.core.engine import build_project, default_font, file_hash
from fontstudio.core.model import Project, Resource
from fontstudio.project.storage import save_project, load_project
from fontstudio.validation.schema import validate_resource, project_from_dict


def test_tolerance_font_and_image_background():
    r = Resource(tolerance=80)
    gray = Image.new('L', (3, 1))
    gray.putdata([0, 75, 255])
    assert list(prepare_gray(gray, r, font=True).getdata()) == [0, 0, 255]
    gray.putdata([0, 180, 255])
    assert list(prepare_gray(gray, r).getdata()) == [0, 255, 255]


def test_smoothing_and_disabled_identity():
    gray = Image.new('L', (7, 7))
    gray.putpixel((3, 3), 255)
    assert prepare_gray(gray, Resource()) is gray
    blurred = prepare_gray(gray, Resource(smoothing=1))
    assert 0 < blurred.getpixel((3, 3)) < 255
    assert blurred.getpixel((2, 3)) > 0


def test_stroke_growth_erosion_edges_and_size():
    pixels = [[int(x == 2 and y == 2) for x in range(5)] for y in range(5)]
    before = deepcopy(pixels)
    thick = finish_pixels(pixels, Resource(stroke=1))
    assert sum(map(sum, thick)) == 9
    assert finish_pixels(thick, Resource(stroke=-1)) == before
    assert len(thick) == len(thick[0]) == 5
    assert pixels == before
    assert sum(map(sum, finish_pixels([[1]*5 for _ in range(5)], Resource(stroke=-1)))) == 9


def test_despeckle_eight_connected_and_area_limit():
    pixels = [[0]*7 for _ in range(6)]
    pixels[0][0] = pixels[1][1] = 1  # diagonal = one component of area 2
    pixels[4][4] = pixels[4][5] = pixels[5][4] = 1
    assert sum(map(sum, finish_pixels(pixels, Resource(despeckle=1)))) == 5
    result = finish_pixels(pixels, Resource(despeckle=2))
    assert sum(map(sum, result)) == 3
    assert result[0][0] == result[1][1] == 0
    assert sum(map(sum, pixels)) == 5


@pytest.mark.parametrize('field,value', [('tolerance', -1), ('tolerance', 256), ('smoothing', 4), ('despeckle', 17), ('stroke', -3), ('stroke', 3), ('stroke', True)])
def test_strict_effect_ranges(field, value):
    r = Resource()
    setattr(r, field, value)
    with pytest.raises(ValueError):
        validate_resource(r)


def test_legacy_signature_and_overrides_preserved():
    r = Resource(text='A')
    data = asdict(r)
    for key in ('overrides', 'glyph_settings', 'weight', 'name', 'id', 'text', 'extra_text', 'sort', 'font_path', 'image_path', 'tolerance', 'smoothing', 'despeckle', 'stroke'):
        data.pop(key)
    old_signature = hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()
    assert r.signature() == old_signature
    r.stroke = 1
    assert r.signature() != old_signature
    legacy = asdict(Project(resources=[Resource()]))
    for key in ('tolerance', 'smoothing', 'despeckle', 'stroke', 'weight', 'glyph_settings'):
        legacy['resources'][0].pop(key)
    assert project_from_dict(legacy).resources[0].signature() == Resource().signature()


def test_image_effects_build_invert_and_project_roundtrip(tmp_path):
    path = tmp_path/'gray.png'
    img = Image.new('L', (5, 5), 255)
    img.putpixel((2, 2), 180)
    img.save(path)
    r = Resource(kind='image', image_path=str(path), image_hash=file_hash(path), width=5, height=5, threshold=200)
    def pixels():
        result = build_project(Project(resources=[r]))
        assert not result.errors
        return result.resources[0].glyphs[0].pixels
    assert sum(map(sum, pixels())) == 1
    r.tolerance = 80
    assert sum(map(sum, pixels())) == 0
    r.tolerance = 0
    r.stroke = 1
    assert sum(map(sum, pixels())) == 9
    r.invert = True
    assert sum(map(sum, pixels())) == 16
    r.despeckle = 9
    assert sum(map(sum, pixels())) == 25  # remove foreground before final inversion
    project = Project(resources=[r])
    save_project(project, tmp_path/'effects.fontproj')
    assert load_project(tmp_path/'effects.fontproj') == project


def test_font_effects_space_and_manual_override():
    font = default_font()
    if not font:
        pytest.skip('no system font')
    r = Resource(font_path=font, font_hash=file_hash(font), text='A ', width=24, height=24, baseline=20, pixel_size=16)
    original = build_project(Project(resources=[r])).resources[0].glyphs
    r.stroke = 1
    thick = build_project(Project(resources=[r]))
    assert not thick.errors
    assert sum(map(sum, thick.resources[0].glyphs[0].pixels)) > sum(map(sum, original[0].pixels))
    assert not any(map(any, thick.resources[0].glyphs[1].pixels))
    override = [[0]*24 for _ in range(24)]
    override[0][0] = 1
    r.overrides['A'] = {'signature': r.signature(), 'pixels': override}
    result = build_project(Project(resources=[r]))
    assert result.resources[0].glyphs[0].pixels == override
    r.tolerance = 200
    assert 'stale_override' in {i.code for i in build_project(Project(resources=[r])).errors}
