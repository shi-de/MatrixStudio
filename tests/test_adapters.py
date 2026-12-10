"""Real upstream decoder integration; optional checkouts must be explicitly available."""
from __future__ import annotations
from copy import deepcopy
import hashlib
import importlib.util
import os
from pathlib import Path
import subprocess

import pytest
from fontstudio.adapters.u8g2 import glyphs_to_bdf, export_u8g2, build_converter
from fontstudio.adapters.kk_oled import capability
from fontstudio.core.model import Glyph, Resource, Project
from fontstudio.core.engine import default_font, file_hash, build_project

TOOLS = Path(__file__).resolve().parents[1]/'tools/adapter_toolchain.py'
spec = importlib.util.spec_from_file_location('adapter_toolchain', TOOLS)
toolchain = importlib.util.module_from_spec(spec)
spec.loader.exec_module(toolchain)


@pytest.fixture(scope='module')
def converter(tmp_path_factory):
    repo = Path(os.environ.get('FONTSTUDIO_U8G2_REPO', 'E:/u8g2'))
    gcc = Path(os.environ.get('FONTSTUDIO_GCC', str(toolchain.GCC)))
    if not repo.is_dir() or not gcc.is_file():
        pytest.skip('explicit u8g2 checkout or GCC unavailable')
    directory = tmp_path_factory.mktemp('adapter')
    return repo, gcc, build_converter(repo, directory/'bdfconv.exe', gcc=gcc)


def specimen():
    return [Glyph('A', [[1,0,1],[0,1,0],[1,1,1],[1,0,1],[1,0,1]], 5, 65, 1, -1, 4),
            Glyph(' ', [[0]*3 for _ in range(5)], 4, 32, 0, 0, 4),
            Glyph('中', [[1,1,1,1,1],[0,0,1,0,0],[1,1,1,1,1],[0,0,1,0,0],[0,0,1,0,0]], 7, ord('中'), -1, 1, 4)]


def expected_screen(glyphs):
    buffer = bytearray(1024)
    pen = 12
    for glyph in glyphs:
        for y, row in enumerate(glyph.pixels):
            for x, on in enumerate(row):
                dx, dy = pen+glyph.offset_x+x, 20+glyph.offset_y-glyph.baseline+y
                if on and 0 <= dx < 128 and 0 <= dy < 64:
                    buffer[(dy//8)*128+dx] |= 1 << (dy % 8)
        pen += glyph.advance
    return pen-12, bytes(buffer)


@pytest.mark.parametrize('kk', [False, True])
def test_real_decoder_pixels_advance_space_and_offsets(converter, tmp_path, kk):
    repo, gcc, executable = converter
    kk_repo = None
    if kk:
        value = os.environ.get('FONTSTUDIO_KK_OLED_REPO')
        if not value:
            pytest.skip('set FONTSTUDIO_KK_OLED_REPO to the inspected checkout')
        kk_repo = Path(value)
    glyphs = specimen()
    source = tmp_path/'font.c'
    metadata = export_u8g2(glyphs, source, 'fontstudio_test_font', executable)
    original = source.read_bytes()
    assert export_u8g2(glyphs, source, 'fontstudio_test_font', executable) == metadata
    assert source.read_bytes() == original
    assert metadata['output_sha256'] == hashlib.sha256(original).hexdigest()
    renderer = toolchain.build_renderer(repo, source, tmp_path/'render.exe', gcc=gcc, kk_repo=kk_repo)
    actual = subprocess.run([str(renderer), *[str(g.codepoint) for g in glyphs]], capture_output=True, check=True, timeout=10).stdout.decode('ascii').splitlines()
    advance, pixels = expected_screen(glyphs)
    assert int(actual[0]) == advance
    assert bytes.fromhex(actual[1]) == pixels


@pytest.mark.parametrize('offset', [0, 2])
def test_real_rasterized_font_not_double_translated(converter, tmp_path, offset):
    repo, gcc, executable = converter
    path = default_font()
    resource = Resource(font_path=path, font_hash=file_hash(path), text='A 中', extra_text='', width=20, height=20, pixel_size=12, baseline=15, offset_x=offset, offset_y=offset)
    result = build_project(Project(resources=[resource]))
    assert not result.errors
    glyphs = result.resources[0].glyphs
    assert all(g.offset_x == 0 and g.offset_y == 0 for g in glyphs)
    source = tmp_path/'font.c'
    export_u8g2(glyphs, source, 'fontstudio_test_font', executable)
    renderer = toolchain.build_renderer(repo, source, tmp_path/'render.exe', gcc=gcc)
    lines = subprocess.run([str(renderer), *[str(g.codepoint) for g in glyphs]], capture_output=True, check=True, timeout=10).stdout.decode().splitlines()
    advance, pixels = expected_screen(glyphs)
    assert int(lines[0]) == advance
    assert bytes.fromhex(lines[1]) == pixels


def test_bdf_golden_and_invalid_inputs(tmp_path):
    glyph = specimen()[0]
    text = glyphs_to_bdf([glyph])
    assert 'BBX 3 5 1 0\nBITMAP\nA0\n40\nE0\nA0\nA0\n' in text
    assert 'DWIDTH 5 0' in text
    for mutation in ('duplicate', 'astral', 'surrogate', 'advance', 'pixel'):
        glyphs = specimen()
        if mutation == 'duplicate':
            glyphs.append(deepcopy(glyphs[0]))
        elif mutation == 'astral':
            glyphs[0].codepoint = 0x1F600
        elif mutation == 'surrogate':
            glyphs[0].codepoint = 0xD800
        elif mutation == 'advance':
            glyphs[0].advance = 128
        else:
            glyphs[0].pixels[0][0] = 3
        with pytest.raises(ValueError):
            glyphs_to_bdf(glyphs)


def test_failure_does_not_replace_output(converter, tmp_path):
    _, _, executable = converter
    source = tmp_path/'font.c'
    source.write_bytes(b'previous valid font')
    with pytest.raises(ValueError):
        export_u8g2(specimen(), source, 'not valid', executable)
    assert source.read_bytes() == b'previous valid font'
    with pytest.raises((OSError, subprocess.SubprocessError, RuntimeError)):
        export_u8g2(specimen(), source, 'valid_font', tmp_path/'missing.exe')
    assert source.read_bytes() == b'previous valid font'


def test_kk_capability_does_not_claim_standalone_encoder():
    info = capability()
    assert not info['supported'] and not info['network_used']
    assert 'u8g2' in info['compatible_format']


@pytest.mark.parametrize('phase', ['before_start', 'before_commit'])
def test_cancel_keeps_previous_output(converter, tmp_path, phase):
    _, _, executable = converter
    output = tmp_path/'font.c'
    output.write_bytes(b'previous valid font')
    def cancel():
        return phase == 'before_start' or any(tmp_path.glob('.fontstudio-*/complete.c'))
    with pytest.raises(InterruptedError):
        export_u8g2(specimen(), output, 'valid_font', executable, cancel=cancel)
    assert output.read_bytes() == b'previous valid font'
    assert not list(tmp_path.glob('.fontstudio-*'))


def test_cancel_running_converter_terminates_process(converter, tmp_path, monkeypatch):
    import fontstudio.adapters.u8g2 as adapter
    _, gcc, _ = converter
    source = tmp_path/'slow.c'
    source.write_text('#include <windows.h>\nint main(void) { Sleep(30000); return 0; }\n')
    executable = tmp_path/'slow.exe'
    subprocess.run([str(gcc), str(source), '-o', str(executable)], check=True, capture_output=True, timeout=30)
    output = tmp_path/'font.c'
    output.write_bytes(b'previous valid font')
    processes = []
    popen = subprocess.Popen
    def tracked(*args, **kwargs):
        process = popen(*args, **kwargs)
        processes.append(process)
        return process
    monkeypatch.setattr(adapter.subprocess, 'Popen', tracked)
    calls = 0
    def cancel():
        nonlocal calls
        calls += 1
        return calls >= 3
    with pytest.raises(InterruptedError):
        export_u8g2(specimen(), output, 'valid_font', executable, cancel=cancel)
    assert len(processes) == 1 and processes[0].poll() is not None
    assert output.read_bytes() == b'previous valid font'
    assert not list(tmp_path.glob('.fontstudio-*'))
