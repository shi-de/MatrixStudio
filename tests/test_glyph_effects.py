"""Bounded fine effects, independent glyph settings, and placement schema contracts."""
from copy import deepcopy
from dataclasses import asdict, replace
import hashlib
import json

import freetype
import pytest
from PIL import Image, ImageOps

from fontstudio.core.effects import prepare_gray
from fontstudio.core.engine import build_project, default_font, file_hash
from fontstudio.core.model import GLYPH_SETTING_FIELDS, Project, Resource, effective_resource
from fontstudio.exporters.raw import export_bundle, render_bundle
from fontstudio.project.storage import load_project, save_project
from fontstudio.validation.schema import project_from_dict, validate_project, validate_resource


@pytest.fixture
def font_resource():
    path = default_font()
    if not path:
        pytest.skip("no system FreeType font")
    return Resource(font_path=path, font_hash=file_hash(path), text="AB ",
                    width=40, height=40, pixel_size=16, baseline=30)


def glyphs(resource):
    result = build_project(Project(resources=[resource]))
    assert not result.errors, result.errors
    return {glyph.key: glyph for glyph in result.resources[0].glyphs}


def test_legacy_signatures_and_integral_smoothing():
    resource = Resource()
    data = asdict(resource)
    for name in ("overrides", "glyph_settings", "weight", "name", "id", "text", "extra_text",
                 "sort", "font_path", "image_path", "tolerance", "smoothing", "despeckle", "stroke"):
        data.pop(name)
    legacy = hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()
    assert resource.signature() == resource.signature("A") == legacy
    assert replace(resource, smoothing=0.0).signature() == legacy
    data.update(tolerance=3, smoothing=1, despeckle=2, stroke=-1)
    old_effects = hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()
    assert replace(resource, tolerance=3, smoothing=1.0, despeckle=2, stroke=-1).signature() == old_effects
    assert replace(resource, smoothing=1).signature() == replace(resource, smoothing=1.0).signature()
    assert replace(resource, smoothing=0.05).signature() != legacy
    resource.glyph_settings = {"A": {"weight": 10}}
    assert resource.signature() == resource.signature("B") == legacy
    assert resource.signature("A") != legacy
    legacy_project = project_from_dict({"version": 1, "resources": [{}]})
    assert legacy_project.resources[0].signature() == legacy
    assert legacy_project.screen_items == [] and legacy_project.screen_layout_enabled is False


def test_effective_copy_and_sparse_absolute_settings():
    resource = Resource(threshold=99, weight=20, glyph_settings={"A": {"weight": 0, "offset_x": 3}})
    before = asdict(resource)
    effective = effective_resource(resource, "A")
    assert effective is not resource and effective.weight == 0 and effective.threshold == 99
    effective.offset_x = 9
    assert asdict(resource) == before
    assert effective_resource(resource, "B") == resource


def test_a_tuning_does_not_stale_b_manual_pixels(font_resource):
    resource = font_resource
    original = glyphs(resource)
    hand = [[0] * 40 for _ in range(40)]
    hand[1][2] = 1
    resource.overrides = {key: {"signature": resource.signature(key), "pixels": deepcopy(hand)}
                          for key in ("A", "B")}
    old_a, old_b = resource.signature("A"), resource.signature("B")
    resource.glyph_settings["A"] = {"threshold": 220, "weight": 12, "pixel_size": 22,
                                     "offset_x": 4, "smoothing": 0.05}
    assert resource.signature("B") == old_b and resource.signature("A") != old_a
    result = build_project(Project(resources=[resource]))
    assert [(issue.code, issue.key) for issue in result.errors] == [("stale_override", "A")]
    built = {g.key: g for g in result.resources[0].glyphs}
    assert built["B"].pixels == hand
    assert built["A"].pixels != hand and built["A"].pixels != original["A"].pixels
    resource.overrides["A"]["signature"] = resource.signature("A")
    # Manual pixel coordinates already include offsets; never translate them again.
    assert glyphs(resource)["A"].pixels == hand


def test_independent_size_offsets_threshold_and_space_advance(font_resource):
    resource = font_resource
    resource.proportional = True
    original = glyphs(resource)
    settings = {"pixel_size": 24, "offset_x": 2, "offset_y": -2, "baseline": 31,
                "spacing": 4, "threshold": 200}
    resource.glyph_settings = {"A": settings, " ": {"pixel_size": 10, "spacing": 5}}
    before = asdict(resource)
    built = glyphs(resource)
    assert asdict(resource) == before
    assert built["B"] == original["B"]  # face size must be reset after A
    independent = replace(resource, text="A", glyph_settings={}, **settings)
    assert built["A"] == glyphs(independent)["A"]
    face = freetype.Face(resource.font_path, index=resource.font_index)
    face.set_pixel_sizes(0, 10)
    face.load_char(" ", freetype.FT_LOAD_RENDER)
    assert built[" "].advance == (face.glyph.advance.x + 32) // 64 + 5
    assert built[" "].advance > 5 and not any(map(any, built[" "].pixels))
    resource.proportional = False
    resource.glyph_settings = {"A": {"offset_x": 2, "offset_y": 1, "baseline": 31}}
    shifted = glyphs(resource)
    plain = glyphs(replace(resource, glyph_settings={}))
    assert [row[2:] for row in shifted["A"].pixels[2:]] == [row[:-2] for row in plain["A"].pixels[:-2]]
    resource.glyph_settings = {"A": {"threshold": 0}}
    low = glyphs(resource)
    resource.glyph_settings = {"A": {"threshold": 255}}
    high = glyphs(resource)
    assert sum(map(sum, low["A"].pixels)) > sum(map(sum, high["A"].pixels))
    assert low["B"] == high["B"]


@pytest.mark.parametrize("font", [False, True])
def test_weight_grayscale_monotonic_and_background_preserved(font):
    coverage = Image.new("L", (256, 1))
    coverage.putdata(range(256))
    source = coverage if font else ImageOps.invert(coverage)
    outputs = []
    for weight in (-100, -25, 0, 25, 100):
        out = prepare_gray(source, Resource(weight=weight), font=font)
        if not font:
            out = ImageOps.invert(out)
        values = list(out.getdata())
        assert values[0] == 0
        assert values == [max(0, min(255, value + weight)) if value else 0 for value in range(256)]
        outputs.append(values)
    assert all(all(a <= b for a, b in zip(low, high)) for low, high in zip(outputs, outputs[1:]))
    assert list(source.getdata()) == list((coverage if font else ImageOps.invert(coverage)).getdata())


def test_image_weight_build_monotonic_without_background_creation(tmp_path):
    path = tmp_path / "coverage.png"
    image = Image.new("L", (6, 1))
    image.putdata([255, 220, 170, 140, 100, 0])
    image.save(path)
    resource = Resource(kind="image", image_path=str(path), image_hash=file_hash(path),
                        width=6, height=1, fit="stretch")
    rows = []
    for weight in (-100, 0, 100):
        resource.weight = weight
        rows.append(glyphs(resource)[resource.id].pixels[0])
    assert [sum(row) for row in rows] == sorted(sum(row) for row in rows)
    assert sum(rows[0]) < sum(rows[1]) < sum(rows[2])
    assert all(row[0] == 0 for row in rows)


def test_fine_smoothing_is_gentler_than_high_blur():
    image = Image.new("L", (16, 16))
    for y in range(4, 12):
        image.putpixel((8, y), 255)
    tiny = prepare_gray(image, Resource(smoothing=0.05), font=True)
    high = prepare_gray(image, Resource(smoothing=3), font=True)
    error = lambda output: sum(abs(a - b) for a, b in zip(image.getdata(), output.getdata()))
    assert tiny.size == high.size == image.size
    assert error(tiny) < error(high)
    assert tiny.getpixel((8, 8)) > 240 and high.getpixel((8, 8)) < 100
    assert sum(value >= 128 for value in tiny.getdata()) == 8
    assert not any(value >= 128 for value in high.getdata())


@pytest.mark.parametrize("field", sorted(GLYPH_SETTING_FIELDS))
@pytest.mark.parametrize("value", [True, False, float("nan"), float("inf"), -float("inf"), "1", None])
def test_invalid_numeric_types_on_resource_and_glyph(field, value):
    with pytest.raises(ValueError):
        validate_resource(replace(Resource(), **{field: value}))
    with pytest.raises(ValueError):
        validate_resource(Resource(glyph_settings={"A": {field: value}}))


@pytest.mark.parametrize("field,low,high", [
    ("threshold", 0, 255), ("tolerance", 0, 255), ("smoothing", 0, 3),
    ("weight", -100, 100), ("stroke", -2, 2), ("despeckle", 0, 16),
    ("pixel_size", 1, 4096), ("baseline", -32768, 32767),
    ("offset_x", -32768, 32767), ("offset_y", -32768, 32767), ("spacing", -32768, 32767),
])
def test_identical_bounds_and_integer_contract(field, low, high):
    for value in (low, high):
        validate_resource(replace(Resource(), **{field: value}))
        validate_resource(Resource(glyph_settings={"A": {field: value}}))
    for value in (low - 1, high + 1, 0.5 if field != "smoothing" else 3.05):
        with pytest.raises(ValueError):
            validate_resource(replace(Resource(), **{field: value}))
        with pytest.raises(ValueError):
            validate_resource(Resource(glyph_settings={"A": {field: value}}))
    validate_resource(Resource(smoothing=0.05, glyph_settings={"A": {"smoothing": 1.25}}))


@pytest.mark.parametrize("settings", [[], None, {"": {}}, {"AB": {}}, {1: {}}, {"A": []},
                                      {"A": {"width": 2}}, {"A": {"invented": 1}}])
def test_reject_invalid_sparse_maps(settings):
    with pytest.raises(ValueError):
        validate_resource(Resource(glyph_settings=settings))


def test_image_rejects_nonempty_glyph_map_and_unknown_json_field():
    with pytest.raises(ValueError):
        validate_resource(Resource(kind="image", glyph_settings={"A": {}}))
    with pytest.raises(ValueError):
        project_from_dict({"version": 1, "resources": [{"unknown": 0}]})


def screen_item(**values):
    return dict(id="placed", resource_id="missing", key="missing glyph", x=-32768, y=32767, **values)


def test_screen_items_schema_defaults_limits_and_missing_references():
    resource = Resource(id="missing")
    project = Project(resources=[resource], screen_layout_enabled=True, screen_items=[screen_item()])
    validate_project(project)
    with pytest.raises(ValueError, match="引用缺失"):
        validate_project(Project(screen_layout_enabled=True, screen_items=[screen_item()]))
    project.screen_items = [dict(screen_item(), id=str(i)) for i in range(4096)]
    validate_project(project)
    project.screen_items.append(dict(screen_item(), id="overflow"))
    with pytest.raises(ValueError):
        validate_project(project)
    assert Project().screen_items is not Project().screen_items


@pytest.mark.parametrize("change", [
    {"id": ""}, {"id": "x" * 129}, {"id": 1}, {"resource_id": ""}, {"key": ""},
    {"resource_id": False}, {"key": False}, {"x": True}, {"y": 1.0},
    {"x": -32769}, {"y": 32768}, {"unexpected": 0},
])
def test_invalid_screen_item_fields(change):
    with pytest.raises(ValueError):
        validate_project(Project(screen_items=[dict(screen_item(), **change)]))


@pytest.mark.parametrize("items", [None, {}, [None], [{}], [screen_item(), screen_item()]])
def test_invalid_screen_maps_and_duplicate_ids(items):
    with pytest.raises(ValueError):
        validate_project(Project(screen_items=items))


def test_screen_enabled_must_be_boolean():
    for value in (0, 1, None, "true"):
        with pytest.raises(ValueError):
            validate_project(Project(screen_layout_enabled=value))


def test_persistence_build_export_and_stale_snapshot(font_resource, tmp_path):
    resource = font_resource
    resource.weight = 5
    resource.smoothing = 0.05
    resource.glyph_settings = {"A": {"pixel_size": 20, "threshold": 155, "weight": -10,
                                     "smoothing": 0.15, "offset_x": 2, "baseline": 28}}
    project = Project(resources=[resource], screen_layout_enabled=True,
                      screen_items=[dict(screen_item(), resource_id=resource.id, key="A")])
    path = tmp_path / "fine.fontproj"
    save_project(project, path)
    loaded = load_project(path)
    assert loaded == project
    original = asdict(project)
    result = build_project(loaded)
    assert not result.errors
    files = render_bundle(loaded, result)
    paths = export_bundle(loaded, result, tmp_path / "out")
    assert {path.name: path.read_bytes() for path in paths} == files
    assert asdict(project) == original
    loaded.resources[0].glyph_settings["A"]["weight"] += 1
    # Resource signatures exclude the map, but exporter dataclass comparison must not.
    assert loaded.resources[0].signature() == result.resources[0].resource.signature()
    with pytest.raises(ValueError, match="stale"):
        render_bundle(loaded, result)
