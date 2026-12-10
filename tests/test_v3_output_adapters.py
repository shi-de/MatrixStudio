"""v3 formal cells -> explicit upstream converter -> real u8g2 receiver."""
from dataclasses import replace
import json
from pathlib import Path
import shutil
import subprocess
import sys

import pytest
from fontstudio.core.engine import default_font, file_hash
from fontstudio.core.model import Glyph
from fontstudio.v3.model import Element, FontSource, ProjectDocument
from fontstudio.v3.output import render_snapshot, export_u8g2_snapshot
from fontstudio.v3.storage import save_project
from fontstudio.adapters import u8g2
from test_adapters import converter, toolchain, expected_screen


@pytest.fixture
def text_document(tmp_path):
    font = tmp_path/'font.ttc'
    shutil.copyfile(default_font(), font)
    element = Element.text_element('A 中', 'real', FontSource(str(font), file_hash(font)))
    element.id = 'text'
    element.text_parameters = replace(element.text_parameters, width=20, height=20, pixel_size=12,
                                      baseline=15, offset_x=2, offset_y=-1, proportional=True)
    doc = ProjectDocument(elements={element.id:element})
    doc.export_settings = {'output': {'symbol':'fontstudio_test_font'}}
    return doc


def test_real_converter_decoder_preserves_v3_pixels_space_advance_and_cli(converter, text_document, tmp_path):
    repo, gcc, executable = converter
    snapshot = render_snapshot(text_document)
    output = tmp_path/'font.c'
    metadata = export_u8g2_snapshot(snapshot, output, executable, current_document=text_document, allow_warnings=True)
    assert metadata['glyph_count'] == 3
    first = output.read_bytes()
    export_u8g2_snapshot(snapshot, output, executable, current_document=text_document, allow_warnings=True)
    assert output.read_bytes() == first
    glyphs = [Glyph(r.key, [list(row) for row in r.pixels], r.advance, ord(r.key), 0, 0, r.baseline)
              for r in snapshot.records]
    renderer = toolchain.build_renderer(repo, output, tmp_path/'render.exe', gcc=gcc)
    result = subprocess.run([str(renderer), *[str(g.codepoint) for g in glyphs]], capture_output=True, check=True, timeout=10).stdout.decode('ascii').splitlines()
    advance, pixels = expected_screen(glyphs)
    assert int(result[0]) == advance
    assert bytes.fromhex(result[1]) == pixels
    project = tmp_path/'project.fontproj'
    save_project(text_document, project)
    command = [sys.executable,'-m','fontstudio','u8g2',str(project),'--element','text','--converter',str(executable),'-o',str(tmp_path/'cli.c'),'--allow-warnings']
    process = subprocess.run(command, capture_output=True, timeout=30)
    assert process.returncode == 0, process.stderr.decode(errors='replace')
    assert (tmp_path/'cli.c').read_bytes() == first


@pytest.mark.parametrize('change', ['document','source','cancel'])
def test_converter_success_cannot_publish_after_dependency_change(converter, text_document, tmp_path, monkeypatch, change):
    _, _, executable = converter
    snapshot = render_snapshot(text_document)
    target = tmp_path/'font.c'
    target.write_bytes(b'OLD')
    original = u8g2.export_u8g2
    cancelled = False
    def convert(*args, **kwargs):
        nonlocal cancelled
        metadata = original(*args, **kwargs)
        if change == 'document':
            text_document.name = 'changed'
        elif change == 'source':
            Path(text_document.elements['text'].source.path).write_bytes(b'changed')
        else:
            cancelled = True
        return metadata
    monkeypatch.setattr(u8g2,'export_u8g2',convert)
    with pytest.raises((ValueError, InterruptedError)):
        export_u8g2_snapshot(snapshot, target, executable, current_document=text_document,
                             allow_warnings=True, cancel=lambda:cancelled)
    assert target.read_bytes() == b'OLD'


def test_u8g2_rejects_non_bmp_negative_advance_and_other_encodings(text_document, tmp_path):
    element = text_document.elements['text']
    element.text = '\U00010400'
    font = Path('C:/Windows/Fonts/seguisym.ttf')
    element.source = FontSource(str(font),file_hash(font))
    snapshot = render_snapshot(text_document)
    with pytest.raises(ValueError, match='BMP'):
        export_u8g2_snapshot(snapshot,tmp_path/'font.c',tmp_path/'missing.exe',current_document=text_document,allow_warnings=True)
    element.text = 'A'
    element.text_parameters = replace(element.text_parameters,spacing=-100)
    snapshot = render_snapshot(text_document)
    with pytest.raises(ValueError, match='advance'):
        export_u8g2_snapshot(snapshot,tmp_path/'font.c',tmp_path/'missing.exe',current_document=text_document,allow_warnings=True)
    text_document.export_settings['output']['encoding'] = 'gbk'
    snapshot = render_snapshot(text_document)
    with pytest.raises(ValueError, match='Unicode'):
        export_u8g2_snapshot(snapshot,tmp_path/'font.c',tmp_path/'missing.exe',current_document=text_document,allow_warnings=True)
