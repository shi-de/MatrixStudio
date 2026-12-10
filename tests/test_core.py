from copy import deepcopy
from dataclasses import asdict
import itertools
from pathlib import Path

import freetype
from PIL import Image
import pytest

from fontstudio.core.engine import build_project, default_font, file_hash
from fontstudio.core.model import Layout, Project, Resource
from fontstudio.core.packing import pack, pixel_map, unpack


def pattern():
    pixels = [[0] * 13 for _ in range(17)]
    for y in range(17):
        pixels[y][0] = 1
    pixels[0][12] = pixels[16][12] = pixels[2][3] = 1
    return pixels


# Hand calculated bytes: a vertical line at x=0, endpoints at (12,0),
# (12,16), and one asymmetric point at (3,2). No packing code generates these.
GOLDENS = [
    (Layout(mode="row"), bytes([1, 16, 1, 0, 9, 0] + [1, 0] * 13 + [1, 16])),
    (Layout(mode="row", align=False), bytes.fromhex(
        "01 30 00 24 80 00 10 00 02 40 00 08 00 01 20 00 04 80 00 10 00 02 40 00 08 00 01 10")),
    (Layout(mode="column"), bytes([255, 255, 1] + [0] * 6 + [4, 0, 0] + [0] * 24 + [1, 0, 1])),
    (Layout(mode="column", align=False), bytes([255, 255, 1] + [0] * 3 + [32] + [0] * 18 + [16, 0, 16])),
    (Layout(mode="page"), bytes([255, 0, 0, 4] + [0] * 8 + [1] + [255] + [0] * 12 + [1] + [0] * 11 + [1])),
    (Layout(mode="row", reverse_x=True, reverse_y=True),
     bytes([1, 16] + [0, 16] * 13 + [0, 18, 0, 16, 1, 16])),
    (Layout(mode="page", reverse_x=True, reverse_y=True),
     bytes([1] + [0] * 11 + [255] + [0] * 9 + [64, 0, 0, 255] + [1] + [0] * 11 + [1])),
]


@pytest.mark.parametrize("layout,expected", GOLDENS)
def test_hand_calculated_13x17(layout, expected):
    assert pack(pattern(), layout) == expected
    assert unpack(expected, 13, 17, layout) == pattern()


@pytest.mark.parametrize("mode,align,msb,low,pad,rx,ry", itertools.product(
    ("row", "column", "page"), (False, True), (False, True), (False, True),
    (0, 1), (False, True), (False, True)))
def test_polarity_padding_directions(mode, align, msb, low, pad, rx, ry):
    layout = Layout(mode, "msb" if msb else "lsb", rx, ry, low, pad, align)
    pixels = pattern()
    data = pack(pixels, layout)
    mapping = pixel_map(13, 17, layout)
    assert len(set(mapping.values())) == 221
    # Independent scan-coordinate formulas also check the diagnostic pixel map.
    for (x, y), (byte, bit) in mapping.items():
        sx, sy = (12 - x if rx else x), (16 - y if ry else y)
        if mode == "page":
            expected_byte, scan_bit = (sy // 8) * 13 + sx, sy % 8
        else:
            position = sy * (16 if align else 13) + sx if mode == "row" else sx * (24 if align else 17) + sy
            expected_byte, scan_bit = divmod(position, 8)
        assert (byte, bit) == (expected_byte, 7 - scan_bit if msb else scan_bit)
        assert ((data[byte] >> bit) & 1) == (pixels[y][x] ^ low)
    used = set(mapping.values())
    for byte in range(len(data)):
        for bit in range(8):
            if (byte, bit) not in used:
                assert (data[byte] >> bit) & 1 == pad
    assert unpack(data, 13, 17, layout) == pixels


def test_golden_polarity_does_not_invert_padding():
    pixels = [[1, 0, 1], [0, 1, 0]]
    assert pack(pixels, Layout("row", "lsb", active_low=True, pad_bit=1)) == b"\xfa\xfd"
    assert pack(pixels, Layout("row", "msb", active_low=True, pad_bit=0)) == b"\x40\xa0"
    assert pack(pixels, Layout("page", "msb", active_low=True, pad_bit=1)) == b"\x7f\xbf\x7f"


@pytest.mark.parametrize("pixels", ([], [[]], [[1], [1, 0]], [[2]], [[True]], [[0.0]], "01", [None]))
def test_invalid_pixels(pixels):
    with pytest.raises(ValueError):
        pack(pixels, Layout())


@pytest.mark.parametrize("layout", (Layout(mode="bad"), Layout(bit_order="bad"), Layout(pad_bit=2),
                                      Layout(reverse_x=1), Layout(align=None), Layout(pad_bit=True)))
def test_invalid_layout(layout):
    with pytest.raises(ValueError):
        pack([[1]], layout)


@pytest.mark.parametrize("data", (b"", b"\x00\x00", bytearray(b"\x00")))
def test_exact_input_length(data):
    with pytest.raises(ValueError):
        unpack(data, 1, 1, Layout())


@pytest.fixture
def font_resource():
    path = default_font()
    assert path, "These tests require an installed FreeType-readable font"
    return Resource(font_path=path, font_hash=file_hash(path), text="A BAA\n\t\r", extra_text="B",
                    width=32, height=32, baseline=24, pixel_size=20)


def codes(result):
    return {issue.code for issue in result.issues}


def test_font_dedup_space_sort_metrics_and_snapshot(font_resource):
    resource = font_resource
    resource.proportional = True
    resource.spacing = 3
    project = Project(resources=[resource])
    original = asdict(project)
    result = build_project(project)
    assert not result.errors
    assert asdict(project) == original
    glyphs = result.resources[0].glyphs
    assert [glyph.key for glyph in glyphs] == ["A", " ", "B"]
    space = glyphs[1]
    face = freetype.Face(resource.font_path, index=resource.font_index)
    face.set_pixel_sizes(0, resource.pixel_size)
    face.load_char(" ", freetype.FT_LOAD_RENDER)
    assert space.advance == (face.glyph.advance.x + 32) // 64 + 3
    assert space.advance > 3 and not any(map(any, space.pixels))
    assert space.width == min(resource.width, (face.glyph.advance.x + 32) // 64)
    resource.sort = True
    assert [glyph.key for glyph in build_project(project).resources[0].glyphs] == [" ", "A", "B"]
    assert result.resources[0].resource.sort is False


def test_baseline_offsets_and_nonblank_clipping(font_resource):
    resource = font_resource
    resource.text, resource.extra_text = "A ", ""
    original = build_project(Project(resources=[resource])).resources[0].glyphs[0]
    resource.offset_x = resource.offset_y = 1
    shifted = build_project(Project(resources=[resource])).resources[0].glyphs[0]
    assert [row[1:] for row in shifted.pixels[1:]] == [row[:-1] for row in original.pixels[:-1]]
    resource.width = resource.height = 1
    result = build_project(Project(resources=[resource]))
    assert "clipped_glyph" in codes(result)
    assert all(issue.key != " " for issue in result.issues if issue.code == "clipped_glyph")
    assert result.resources[0].glyphs[1].advance > 0


def test_missing_encoding_complex_and_empty(font_resource):
    resource = font_resource
    resource.text, resource.extra_text = "\U0010ffff", ""
    assert "missing_glyph" in codes(build_project(Project(resources=[resource])))
    resource.text = "A\U0001f600e\u0301\u200d"
    result = build_project(Project(resources=[resource], encoding="gb2312"))
    assert {"complex_text", "unrepresentable_character"} <= codes(result)
    resource.text = "\ud800"
    assert "unrepresentable_character" in codes(build_project(Project(resources=[resource])))
    resource.text = "\n\r\t"
    assert "empty_charset" in codes(build_project(Project(resources=[resource])))
    assert "empty_project" in codes(build_project(Project()))


def test_gb2312_gbk_strict_difference(font_resource):
    # U+4E02 is part of GBK but absent from GB2312. Representation is checked
    # before font availability, so this assertion is independent of glyph coverage.
    font_resource.text, font_resource.extra_text = "丂", ""
    assert "unrepresentable_character" in codes(build_project(Project(resources=[font_resource], encoding="gb2312")))
    assert "unrepresentable_character" not in codes(build_project(Project(resources=[font_resource], encoding="gbk")))


def test_font_hash_changed_and_index(font_resource, tmp_path):
    target = tmp_path / "copy.ttc"
    target.write_bytes(Path(font_resource.font_path).read_bytes())
    font_resource.font_path = str(target)
    target.write_bytes(target.read_bytes() + b"changed")
    assert "source_hash_mismatch" in codes(build_project(Project(resources=[font_resource])))
    font_resource.font_hash = ""
    assert "source_hash_missing" in codes(build_project(Project(resources=[font_resource])))
    font_resource.font_hash = file_hash(target)
    font_resource.font_index = 65535
    assert "source_error" in codes(build_project(Project(resources=[font_resource])))


def test_overrides_applied_stale_and_invalid(font_resource):
    resource = font_resource
    resource.text, resource.extra_text = "A", ""
    resource.overrides["A"] = {"signature": resource.signature(), "pixels": [[1] * 32 for _ in range(32)]}
    result = build_project(Project(resources=[resource]))
    assert not result.errors and all(map(all, result.resources[0].glyphs[0].pixels))
    resource.pixel_size += 1
    assert "stale_override" in codes(build_project(Project(resources=[resource])))
    resource.overrides["A"]["signature"] = resource.signature()
    resource.overrides["A"]["pixels"] = [[1]]
    assert "override_dimensions" in codes(build_project(Project(resources=[resource])))
    resource.overrides["A"]["pixels"] = [[7]]
    assert "invalid_config" in codes(build_project(Project(resources=[resource])))


def image_resource(tmp_path, pixels, size):
    source = tmp_path / "source.png"
    image = Image.new("RGBA", size)
    image.putdata(pixels)
    image.save(source)
    return Resource(id="bitmap", kind="image", image_path=str(source), image_hash=file_hash(source),
                    width=size[0], height=size[1], fit="stretch")


def bitmap(resource):
    result = build_project(Project(resources=[resource]))
    assert not result.errors, result.issues
    return result.resources[0].glyphs[0].pixels


def test_image_rgba_background_threshold_invert_mirrors_crop_rotation(tmp_path):
    resource = image_resource(tmp_path, [(0, 0, 0, 255), (255, 255, 255, 255),
                                         (0, 0, 0, 0), (127, 127, 127, 255)], (2, 2))
    assert bitmap(resource) == [[1, 0], [0, 1]]
    resource.mirror_x = True
    assert bitmap(resource) == [[0, 1], [1, 0]]
    resource.mirror_y = True
    assert bitmap(resource) == [[1, 0], [0, 1]]
    resource.mirror_x = resource.mirror_y = False
    resource.invert = True
    assert bitmap(resource) == [[0, 1], [1, 0]]
    resource.invert = False
    resource.background = 0
    assert bitmap(resource) == [[1, 0], [1, 1]]
    resource.background = 255
    resource.rotation = 90
    assert bitmap(resource) == [[0, 1], [1, 0]]
    resource.rotation = 0
    resource.crop = [0, 0, 1, 2]
    assert bitmap(resource) == [[1, 1], [0, 0]]
    resource.crop = [0, 0, 3, 2]
    assert "source_error" in codes(build_project(Project(resources=[resource])))


def test_image_contain_cover_stretch_and_dither(tmp_path):
    resource = image_resource(tmp_path, [(0, 0, 0, 255), (255, 255, 255, 255)], (2, 1))
    resource.width = resource.height = 4
    resource.fit = "contain"
    assert bitmap(resource) == [[0, 0, 0, 0], [1, 1, 0, 0], [1, 1, 0, 0], [0, 0, 0, 0]]
    resource.fit = "stretch"
    assert bitmap(resource) == [[1, 1, 0, 0]] * 4
    resource.fit = "cover"
    assert bitmap(resource) == [[1, 1, 0, 0]] * 4
    resource = image_resource(tmp_path, [(128, 128, 128, 255)] * 4, (2, 2))
    assert bitmap(resource) == [[0, 0], [0, 0]]
    resource.dither = True
    assert bitmap(resource) == [[0, 1], [1, 0]]
    resource.smooth = True
    assert bitmap(resource) == [[0, 1], [1, 0]]
    Path(resource.image_path).write_bytes(b"changed")
    assert "source_hash_mismatch" in codes(build_project(Project(resources=[resource])))


@pytest.mark.parametrize("field,value", [("width", 0), ("pixel_size", -1), ("threshold", 300),
                                         ("baseline", "bad"), ("crop", [0, 0, 0, 0]),
                                         ("rotation", None), ("overrides", {"A": None}), ("fit", "bogus")])
def test_bad_configuration_returns_issues(font_resource, field, value):
    setattr(font_resource, field, value)
    assert "invalid_config" in codes(build_project(Project(resources=[font_resource])))


def test_cancel_before_and_during_font(font_resource):
    with pytest.raises(InterruptedError):
        build_project(Project(resources=[font_resource]), lambda: True)
    calls = 0

    def cancel():
        nonlocal calls
        calls += 1
        return calls >= 4  # resource and character boundaries, inside rendering try

    with pytest.raises(InterruptedError):
        build_project(Project(resources=[font_resource]), cancel)
    assert calls == 4


def test_ttc_face_index(font_resource):
    face = freetype.Face(font_resource.font_path)
    if face.num_faces < 2:
        pytest.skip("installed default font is not a collection")
    font_resource.font_index = 1
    result = build_project(Project(resources=[font_resource]))
    assert not result.errors


def test_blank_font_placeholder_does_not_block_image_build(tmp_path):
    path = tmp_path / 'only-image.png'
    Image.new('RGB', (8, 8), 'black').save(path)
    image = Resource(id='icon', kind='image', image_path=str(path), image_hash=file_hash(path),
                     width=8, height=8)
    placeholder = Resource(id='blank', text='', extra_text='', font_path='', font_hash='')
    project = Project(resources=[placeholder, image])
    result = build_project(project)
    assert not result.errors
    assert not result.resources[0].glyphs
    font = default_font()
    placeholder = Resource(id='blank', text='', extra_text='', font_path=font,
                           font_hash=file_hash(font))

    alone = build_project(Project(resources=[placeholder]))
    assert alone.errors  # A CLI project containing only an empty font remains invalid.
