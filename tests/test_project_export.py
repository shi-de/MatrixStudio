from copy import deepcopy
from dataclasses import asdict
import json
from pathlib import Path
import shutil
import subprocess

import pytest

from fontstudio.core.engine import build_project, default_font, file_hash
from fontstudio.core.model import BuildResult, BuiltResource, Glyph, Issue, Layout, Project, Resource
from fontstudio.exporters import raw
from fontstudio.exporters.raw import export_bundle, render_bundle
from fontstudio.project import storage
from fontstudio.project.storage import load_project, save_project


@pytest.fixture
def sample(tmp_path):
    first = Resource(id="icon", kind="image", image_path=str(tmp_path / "source.png"), image_hash="ab" * 32,
                     width=13, height=17)
    second = Resource(id="small", kind="image", image_path=str(tmp_path / "second.png"), image_hash="cd" * 32,
                      width=3, height=2)
    pixels = [[int((x * 3 + y * 7) % 11 < 4) for x in range(13)] for y in range(17)]
    project = Project(resources=[first, second], symbol="test_assets")
    result = BuildResult([BuiltResource(deepcopy(first), [Glyph("icon", pixels, 15, baseline=14)]),
                          BuiltResource(deepcopy(second), [Glyph("small", [[1, 0, 1], [0, 1, 0]], 4, baseline=2)])])
    return project, result


def test_relative_path_roundtrip_and_relocation(sample, tmp_path):
    project, _ = sample
    original = asdict(project)
    for resource in project.resources:
        Path(resource.image_path).write_bytes(b"portable source")
    target = tmp_path / "project.json"
    save_project(project, target)
    assert asdict(project) == original
    saved = json.loads(target.read_text())
    assert saved["resources"][0]["image_path"] == "source.png"
    assert asdict(load_project(target)) == original
    moved = tmp_path / "moved"
    moved.mkdir()
    for source in (target, tmp_path / "source.png", tmp_path / "second.png"):
        shutil.copy2(source, moved / source.name)
    loaded = load_project(moved / "project.json")
    assert loaded.resources[0].image_path == str((moved / "source.png").resolve())
    assert loaded.resources[0].image_hash == project.resources[0].image_hash


def test_v1_defaults_and_unknown_version(tmp_path):
    target = tmp_path / "old.json"
    target.write_text('{"version":1,"resources":[{"id":"legacy"}]}', encoding="utf-8")
    project = load_project(target)
    assert project.version == 1 and project.layout == Layout()
    assert project.resources[0].id == "legacy" and project.resources[0].pixel_size == 14
    for content in ('{"version":2}', '{"version":0}', '{}', '{"version":true}', '{"version":1,"surprise":1}'):
        target.write_text(content)
        with pytest.raises(ValueError):
            load_project(target)
        assert target.read_text() == content


@pytest.mark.parametrize("mutation", [
    lambda data: data.update(encoding="utf8"),
    lambda data: data.update(resources={}),
    lambda data: data["resources"][0].update(width=True),
    lambda data: data["resources"][0].update(height=-1),
    lambda data: data["resources"][0].update(font_hash="short"),
    lambda data: data["resources"][0].update(unknown=1),
    lambda data: data["resources"][0].update(crop=[0, 0, 1]),
    lambda data: data["resources"][0].update(overrides={"x": {"signature": "s", "pixels": [[1], [0, 1]]}}),
    lambda data: data["layout"].update(active_low=1),
    lambda data: data.update(symbol="../../oops"),
    lambda data: data.update(symbol="static"),
    lambda data: data.update(template="unknown"),
    lambda data: data["resources"].append(deepcopy(data["resources"][0])),
])
def test_schema_rejects_invalid_files(sample, tmp_path, mutation):
    project, _ = sample
    data = asdict(project)
    mutation(data)
    target = tmp_path / "invalid.json"
    target.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError):
        load_project(target)


def test_duplicate_json_keys_and_nan(tmp_path):
    target = tmp_path / "invalid.json"
    for content in ('{"version":1,"version":1}', '{"version":1,"screen_width":NaN}'):
        target.write_text(content)
        with pytest.raises(ValueError):
            load_project(target)


def test_failed_save_retains_old_project(sample, tmp_path, monkeypatch):
    project, _ = sample
    target = tmp_path / "project.json"
    target.write_bytes(b"old project bytes")
    project.resources[0].width = 0
    with pytest.raises(ValueError):
        save_project(project, target)
    assert target.read_bytes() == b"old project bytes"
    project.resources[0].width = 13

    def fail_replace(*args):
        raise OSError("simulated sharing violation")

    monkeypatch.setattr(storage.os, "replace", fail_replace)
    with pytest.raises(OSError):
        save_project(project, target)
    assert target.read_bytes() == b"old project bytes"
    assert sorted(path.name for path in tmp_path.iterdir()) == ["project.json"]


def test_deterministic_manifest_layout_hashes_offsets_and_warnings(sample, tmp_path):
    project, result = sample
    before = asdict(project), asdict(result)
    result.issues.append(Issue("warning", "review_me", "Needs review"))
    first = render_bundle(project, result)
    assert first == render_bundle(project, result)
    assert set(first) == {"test_assets.h", "test_assets.c", "test_assets.bin", "test_assets.json"}
    manifest = json.loads(first["test_assets.json"])
    assert manifest["layout"] == asdict(project.layout)
    assert manifest["resources"][0]["source"] == "source.png"
    assert manifest["resources"][0]["sha256"] == "ab" * 32
    assert manifest["issues"][0]["code"] == "review_me"
    assert manifest["glyphs"][0]["offset"] == 0
    assert manifest["glyphs"][1]["offset"] == 39
    assert manifest["byte_length"] == 42
    assert manifest["statistics"]["pixels"] == 227
    assert str(tmp_path).encode() not in b"".join(first.values())
    # Moving sources on disk must not affect a renderer's bytes.
    relocated = deepcopy(project)
    relocated_result = deepcopy(result)
    for resource, built in zip(relocated.resources, relocated_result.resources):
        resource.image_path = str(tmp_path / "other-machine" / Path(resource.image_path).name)
        built.resource.image_path = resource.image_path
    assert render_bundle(relocated, relocated_result) == first
    assert asdict(project) == before[0]
    assert [asdict(item) for item in result.resources] == before[1]["resources"]
    paths = export_bundle(project, result, tmp_path / "export")
    assert {path.name: path.read_bytes() for path in paths} == first


@pytest.mark.parametrize("template,extra", [("standard", None), ("c51", None), ("asm", ".asm"), ("custom", ".txt")])
def test_export_templates_always_include_c_and_binary(sample, template, extra):
    project, result = sample
    project.template = template
    project.custom_template = "// {name}\n{{literal}}\n{data}\n"
    files = render_bundle(project, result)
    assert "test_assets.c" in files and "test_assets.bin" in files
    if extra:
        assert "test_assets" + extra in files
    if template == "custom":
        assert b"{literal}" in files["test_assets.txt"]
    if template == "c51":
        assert b"unsigned char code" in files["test_assets.c"]
        assert b"stdint" not in files["test_assets.h"]


@pytest.mark.parametrize("template", ["{pixels}", "{name.__class__}", "{data[0]}", "{name!r}",
                                      "{name:>20}", "{name", "{}", "{data:{name}}"])
def test_bad_custom_template_blocks_all_writes(sample, tmp_path, template):
    project, result = sample
    project.template, project.custom_template = "custom", template
    out = tmp_path / "export"
    with pytest.raises(ValueError):
        export_bundle(project, result, out)
    assert not out.exists()


def test_error_empty_incomplete_and_stale_block(sample, tmp_path):
    project, result = sample
    out = tmp_path / "export"
    out.mkdir()
    old = out / "test_assets.bin"
    old.write_bytes(b"keep me")
    result.issues.append(Issue("error", "failure", "stop"))
    with pytest.raises(ValueError, match="failure"):
        export_bundle(project, result, out)
    assert old.read_bytes() == b"keep me"
    result.issues.clear()
    project.resources[0].threshold += 1
    with pytest.raises(ValueError, match="stale"):
        render_bundle(project, result)
    assert old.read_bytes() == b"keep me"
    with pytest.raises(ValueError, match="empty"):
        render_bundle(Project(), BuildResult())
    result.resources[0].resource = deepcopy(project.resources[0])
    result.resources[0].glyphs = []
    with pytest.raises(ValueError, match="no glyphs"):
        render_bundle(project, result)


def test_gbk_manifest_keys_and_actual_font(tmp_path):
    path = default_font()
    resource = Resource(text="中A ", extra_text="", font_path=path, font_hash=file_hash(path),
                        width=24, height=24, pixel_size=18, baseline=20)
    project = Project(resources=[resource], encoding="gbk", symbol="chinese")
    result = build_project(project)
    assert not result.errors
    files = render_bundle(project, result)
    manifest = json.loads(files["chinese.json"])
    assert [item["encoded_key"] for item in manifest["glyphs"]] == [0xD6D0, 65, 32]
    assert manifest["glyphs"][0]["codepoint"] == ord("中")
    result.resources[0].glyphs.pop()
    with pytest.raises(ValueError, match="incomplete"):
        render_bundle(project, result)


@pytest.mark.parametrize("per_glyph", [False, True])
def test_transaction_rolls_back_existing_and_new_files(sample, tmp_path, monkeypatch, per_glyph):
    project, result = sample
    out = tmp_path / "export"
    out.mkdir()
    originals = {"test_assets.h": b"old header", "test_assets.bin": b"old bytes", "test_assets.json": b"old manifest"}
    for name, content in originals.items():
        (out / name).write_bytes(content)
    replace = raw.os.replace

    def fail_third(source, destination):
        if Path(destination).name == "test_assets.bin" and Path(source).name == "test_assets.bin":
            raise OSError("simulated failed commit")
        return replace(source, destination)

    monkeypatch.setattr(raw.os, "replace", fail_third)
    with pytest.raises(OSError, match="simulated"):
        export_bundle(project, result, out, per_glyph=per_glyph)
    assert {path.name: path.read_bytes() for path in out.iterdir()} == originals


def test_stage_failure_retains_existing(sample, tmp_path, monkeypatch):
    project, result = sample
    out = tmp_path / "export"
    out.mkdir()
    original = out / "test_assets.h"
    original.write_bytes(b"old header")

    def fail_sync(*args):
        raise OSError("simulated full disk")

    monkeypatch.setattr(raw.os, "fsync", fail_sync)
    with pytest.raises(OSError, match="full disk"):
        export_bundle(project, result, out)
    assert {path.name: path.read_bytes() for path in out.iterdir()} == {"test_assets.h": b"old header"}


@pytest.mark.parametrize("boundary", [1, 3, 7])
@pytest.mark.parametrize("per_glyph", [False, True])
def test_cancel_export_at_start_staging_and_before_commit(sample, tmp_path, boundary, per_glyph):
    project, result = sample
    out = tmp_path / "export"
    out.mkdir()
    (out / "test_assets.bin").write_bytes(b"old bytes")
    calls = 0

    def cancel():
        nonlocal calls
        calls += 1
        return calls >= boundary

    with pytest.raises(InterruptedError):
        export_bundle(project, result, out, cancel, per_glyph=per_glyph)
    assert {path.name: path.read_bytes() for path in out.iterdir()} == {"test_assets.bin": b"old bytes"}


@pytest.mark.parametrize("template", ["standard", "c51"])
@pytest.mark.parametrize("layout", [Layout("row"), Layout("row", "msb", True, True, True, 1, False),
                                    Layout("column", "msb", False, True, True, 0, True),
                                    Layout("column", "lsb", True, False, False, 1, False),
                                    Layout("page"), Layout("page", "msb", True, True, True, 1)])
def test_gcc_generated_lookup_matches_every_pixel(sample, tmp_path, template, layout):
    assert shutil.which("gcc"), "GCC is required for generated C validation"
    project, result = sample
    project.layout, project.template = layout, template
    export_bundle(project, result, tmp_path)
    expected = [value for built in result.resources for glyph in built.glyphs for row in glyph.pixels for value in row]
    verify = tmp_path / "verify.c"
    verify.write_text('''#include "test_assets.h"
static const unsigned char expected[] = {''' + ",".join(map(str, expected)) + '''};
int main(void) {
    unsigned long i, p = 0;
    unsigned int x, y;
    for (i = 0; i < test_assets_glyph_count; ++i) {
        for (y = 0; y < test_assets_glyphs[i].height; ++y)
            for (x = 0; x < test_assets_glyphs[i].width; ++x)
                if (test_assets_get_pixel(i, x, y) != expected[p++]) return 1;
        if (test_assets_get_pixel(i, test_assets_glyphs[i].width, 0)) return 2;
        if (test_assets_get_pixel(i, 0, test_assets_glyphs[i].height)) return 3;
    }
    if (test_assets_get_pixel(0xFFFFFFFFUL, 0, 0)) return 4;
    if (test_assets_glyphs[1].offset == 0) return 5;
    return 0;
}
''', encoding="ascii")
    executable = tmp_path / "verify.exe"
    compile_result = subprocess.run(["gcc", "-std=c99", "-Wall", "-Wextra", "-Werror", "-pedantic",
                                     str(tmp_path / "test_assets.c"), str(verify), "-o", str(executable)],
                                    capture_output=True, text=True, timeout=30)
    assert compile_result.returncode == 0, compile_result.stderr
    checked = subprocess.run([str(executable)], capture_output=True, timeout=10)
    assert checked.returncode == 0, checked.stderr


def test_gcc_lookup_invalid_record_offset_returns_zero(sample, tmp_path):
    project, result = sample
    files = render_bundle(project, result)
    source = files["test_assets.c"].decode("ascii")
    assert "{0UL, 0UL," in source
    files["test_assets.c"] = source.replace("{0UL, 0UL,", "{0UL, 4294967295UL,", 1).encode("ascii")
    for name in ("test_assets.h", "test_assets.c"):
        (tmp_path / name).write_bytes(files[name])
    (tmp_path / "verify.c").write_text('#include "test_assets.h"\nint main(void) { return test_assets_get_pixel(0,0,0); }')
    executable = tmp_path / "verify.exe"
    completed = subprocess.run(["gcc", str(tmp_path / "test_assets.c"), str(tmp_path / "verify.c"), "-o", str(executable)],
                               capture_output=True, text=True, timeout=30)
    assert completed.returncode == 0, completed.stderr
    assert subprocess.run([str(executable)], timeout=10).returncode == 0


def test_two_libraries_link_without_duplicate_symbols(sample, tmp_path):
    project, result = sample
    sources = []
    for name in ("assets_one", "assets_two"):
        project.symbol = name
        export_bundle(project, result, tmp_path)
        sources.append(str(tmp_path / f"{name}.c"))
    (tmp_path / "verify.c").write_text('#include "assets_one.h"\n#include "assets_two.h"\nint main(void) {\n'
                                      'return assets_one_get_pixel(0,0,0) != assets_two_get_pixel(0,0,0);\n}')
    executable = tmp_path / "verify.exe"
    completed = subprocess.run(["gcc", "-Wall", "-Wextra", "-Werror", *sources, str(tmp_path / "verify.c"),
                                "-o", str(executable)], capture_output=True, text=True, timeout=30)
    assert completed.returncode == 0, completed.stderr
    assert subprocess.run([str(executable)], timeout=10).returncode == 0


@pytest.fixture
def glyph_sample(sample):
    project, result = sample
    # Arbitrary image ids must remain comments, never become C identifiers/code.
    project.resources[0].id = 'icon */ /* ??/\n图'
    result.resources[0].resource = deepcopy(project.resources[0])
    result.resources[0].glyphs[0].key = project.resources[0].id
    for number in range(2):
        resource = Resource(id=f'font{number}', text='矿山A /"\\😀', extra_text='',
                            font_path='test.ttf', font_hash='ef'*32, width=13, height=17)
        glyphs = [Glyph(char, [[int(char != ' ' and (x*3+y*7+i+number) % 11 < 4)
                               for x in range(13)] for y in range(17)], 13,
                        codepoint=ord(char), baseline=15)
                  for i, char in enumerate(resource.text)]
        project.resources.append(resource)
        result.resources.append(BuiltResource(deepcopy(resource), glyphs))
    return project, result


@pytest.mark.parametrize('template', ['standard', 'c51'])
@pytest.mark.parametrize('layout', [Layout('page'), Layout('row', 'msb', True, True, True, 1, False),
                                   Layout('column', 'lsb', False, True, False, 1, True)])
def test_per_glyph_c_compiles_and_matches_all_packed_bytes(glyph_sample, tmp_path, template, layout):
    from fontstudio.core.packing import pack
    project, result = glyph_sample
    project.template, project.layout = template, layout
    files = render_bundle(project, result, per_glyph=True)
    assert files == render_bundle(project, result, per_glyph=True)
    manifest = json.loads(files['test_assets.json'])
    assert manifest['c_storage'] == 'per-glyph-arrays'
    names = [record['array'] for record in manifest['glyphs']]
    assert len(names) == len(set(names))
    assert 'test_assets_r2_u77FF' in names and 'test_assets_r3_u77FF' in names
    assert 'test_assets_r2_u0020' in names and 'test_assets_r2_u1F600' in names
    source = files['test_assets.c'].decode('utf-8')
    assert '"矿" U+77FF' in source and '13x17 像素' in source
    assert 'test_assets_data[]' not in source
    assert ('unsigned char code' in source) == (template == 'c51')
    expected = b''.join(pack(glyph.pixels, layout) for built in result.resources for glyph in built.glyphs)
    assert files['test_assets.bin'] == expected
    assert files['test_assets.bin'] == render_bundle(project, result)['test_assets.bin']
    paths = export_bundle(project, result, tmp_path, per_glyph=True)
    assert {path.name: path.read_bytes() for path in paths} == files
    statements = []
    for record in manifest['glyphs']:
        array = record['array']
        statements.append(f'    if (sizeof({array}) != {record["byte_length"]}U) return 1;')
        statements.append(f'    if (fwrite({array}, 1, sizeof({array}), stdout) != sizeof({array})) return 2;')
    verify = tmp_path/'verify_arrays.c'
    verify.write_text('#include <stdio.h>\n#include <fcntl.h>\n#include <io.h>\n'
                      '#include "test_assets.h"\n#include "test_assets.h"\n'
                      'int main(void) {\n    _setmode(_fileno(stdout), _O_BINARY);\n'
                      + '\n'.join(statements) + '\n    return 0;\n}\n', encoding='ascii')
    executable = tmp_path/'verify_arrays.exe'
    compiled = subprocess.run(['gcc', '-std=c99', '-Wall', '-Wextra', '-Werror', '-pedantic',
                               str(tmp_path/'test_assets.c'), str(verify), '-o', str(executable)],
                              capture_output=True, text=True, timeout=30)
    assert compiled.returncode == 0, compiled.stderr
    checked = subprocess.run([str(executable)], capture_output=True, timeout=10)
    assert checked.returncode == 0, checked.stderr
    assert checked.stdout == expected
