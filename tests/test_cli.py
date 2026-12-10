from pathlib import Path
import json
from fontstudio.cli import collect_text, main
from fontstudio.core.engine import default_font, file_hash
from fontstudio.core.model import Project, Resource
from fontstudio.project.storage import save_project
from fontstudio.presets import save_preset, load_preset
from fontstudio.core.model import Layout
import pytest


def test_collect_utf8_and_restricted_source(tmp_path):
    source = tmp_path/'screen.c'
    source.write_text('#include "not_displayed.h"\n// "ignore"\nchar c=\'"\';\nconst char *s=u8"安全\\nA\\u00B0C"; /* "skip" */\nconst char *t="A";', encoding='utf-8')
    assert collect_text([source], source=True) == '安全A°C'
    output = tmp_path/'chars.txt'
    assert main(['collect', str(source), '--source', '-o', str(output)]) == 0
    assert output.read_text(encoding='utf-8') == '安全A°C'
    source.write_text('auto s=R"(unsupported)";', encoding='utf-8')
    assert main(['collect', str(source), '--source', '-o', str(output)]) == 2
    assert output.read_text(encoding='utf-8') == '安全A°C'


def test_build_cli_and_warning_exit(tmp_path):
    font = default_font()
    if not font:
        pytest.skip('no system font')
    resource = Resource(font_path=font, font_hash=file_hash(font), text='A ', extra_text='', width=32, height=32, baseline=22)
    project = Project(resources=[resource])
    path = tmp_path/'test.fontproj'
    save_project(project, path)
    assert main(['inspect', str(path)]) == 0
    assert main(['build', str(path), '-o', str(tmp_path/'out')]) == 0
    first = (tmp_path/'out/fontstudio_assets.bin').read_bytes()
    assert main(['build', str(path), '-o', str(tmp_path/'out')]) == 0
    assert (tmp_path/'out/fontstudio_assets.bin').read_bytes() == first
    project.resources[0].width = project.resources[0].height = 1
    save_project(project, path)
    assert main(['build', str(path), '-o', str(tmp_path/'out')]) == 2
    assert (tmp_path/'out/fontstudio_assets.bin').read_bytes() == first


def test_preset_roundtrip_rejects_invalid(tmp_path):
    path = tmp_path/'layout.json'
    layout = Layout('column', 'msb', reverse_x=True, pad_bit=1, align=False)
    save_preset(path, layout)
    assert load_preset(path) == layout
    data = json.loads(path.read_text())
    data['layout']['reverse_x'] = 'yes'
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError):
        load_preset(path)
