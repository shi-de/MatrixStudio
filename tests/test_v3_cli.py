"""Stage 09 CLI contracts through real ``python -m fontstudio`` processes.

All process files live under pytest's tmp_path (use --basetemp in scratch).
The converter double tests CLI/snapshot routing, not upstream bdfconv compression.
"""
from dataclasses import replace
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import textwrap

from PIL import Image
import pytest

from fontstudio.core.engine import default_font, file_hash
from fontstudio.core.model import Project, Resource
from fontstudio.project.storage import save_project as save_legacy
from fontstudio.v3 import storage
from fontstudio.v3.model import (Element, FontSource, ImageParameters, ImageSource,
                                 Instance, Presentation, ProjectDocument, Rect)


# Installed in each child process, so the parent pytest process may already have Qt.
_BOOTSTRAP = r'''
import atexit
import builtins
import json
import os
from pathlib import Path
import sys

attempts = []
original_import = builtins.__import__
def no_qt(name, *args, **kwargs):
    if name.split('.')[0] in ('PySide6', 'PySide2', 'PyQt6', 'PyQt5', 'qtpy'):
        attempts.append(name)
        raise AssertionError('CLI attempted a Qt import: ' + name)
    return original_import(name, *args, **kwargs)
builtins.__import__ = no_qt

def trace():
    modules = [name for name in sys.modules
               if name.split('.')[0] in ('PySide6', 'PySide2', 'PyQt6', 'PyQt5', 'qtpy')]
    Path(os.environ['FONTSTUDIO_TEST_TRACE']).write_text(
        json.dumps({'attempts': attempts, 'modules': modules}), encoding='utf-8')
atexit.register(trace)

fault = os.environ.get('FONTSTUDIO_TEST_FAULT', '')
def change_project():
    from fontstudio.v3 import storage
    path = Path(os.environ['FONTSTUDIO_TEST_PROJECT'])
    document = storage.load_project(path)
    document.name += ' changed before commit'
    storage.save_project(document, path)

if fault in ('KeyboardInterrupt', 'InterruptedError', 'stale', 'source'):
    from fontstudio.v3 import output
    original_export = output.export_snapshot
    def export(*args, **kwargs):
        if fault == 'KeyboardInterrupt':
            raise KeyboardInterrupt()
        if fault == 'InterruptedError':
            raise InterruptedError('cancelled')
        if fault == 'stale':
            change_project()
        if fault == 'source':
            path = Path(os.environ['FONTSTUDIO_TEST_SOURCE'])
            path.write_bytes(path.read_bytes() + b'changed')
        return original_export(*args, **kwargs)
    output.export_snapshot = export

if os.environ.get('FONTSTUDIO_TEST_CONVERTER_DOUBLE'):
    from fontstudio.adapters import u8g2
    def converter_double(glyphs, output, symbol, converter, cancel=None):
        assert Path(converter).is_file()
        assert all(g.offset_x == g.offset_y == 0 for g in glyphs)
        bdf = u8g2.glyphs_to_bdf(glyphs)
        assert bdf.startswith('STARTFONT 2.1\n')
        if fault == 'converter-stale':
            change_project()
        Path(output).write_text('/* converter double; ' + symbol + ' */\n', encoding='ascii')
        return {'adapter': 'u8g2-test-double', 'symbol': symbol, 'glyph_count': len(glyphs)}
    u8g2.export_u8g2 = converter_double
'''


@pytest.fixture
def cli(tmp_path):
    bootstrap = tmp_path / 'bootstrap'
    bootstrap.mkdir()
    (bootstrap / 'sitecustomize.py').write_text(textwrap.dedent(_BOOTSTRAP), encoding='utf-8')
    scratch = tmp_path / 'scratch'
    scratch.mkdir()
    trace = tmp_path / 'imports.json'
    src = Path(__file__).resolve().parents[1] / 'src'

    def run(*args, extra_env=None):
        env = os.environ.copy()
        env['PYTHONPATH'] = os.pathsep.join([str(bootstrap), str(src), env.get('PYTHONPATH', '')])
        env['FONTSTUDIO_TEST_TRACE'] = str(trace)
        env['PYTHONUTF8'] = '1'
        env['PYTHONDONTWRITEBYTECODE'] = '1'
        for name in ('TMPDIR', 'TEMP', 'TMP', 'PI_SCRATCH_DIR'):
            env[name] = str(scratch)
        env.update(extra_env or {})
        trace.unlink(missing_ok=True)
        result = subprocess.run([sys.executable, '-m', 'fontstudio', *map(str, args)],
                                cwd=tmp_path, env=env, capture_output=True,
                                text=True, encoding='utf-8', timeout=60)
        assert trace.is_file(), result.stderr
        assert json.loads(trace.read_text(encoding='utf-8')) == {'attempts': [], 'modules': []}
        return result
    return run


def json_messages(result):
    """Build emits the inspection report followed by a separate files object."""
    decoder = json.JSONDecoder()
    content = result.stdout.strip()
    messages = []
    while content:
        message, end = decoder.raw_decode(content)
        messages.append(message)
        content = content[end:].lstrip()
    return messages


def picture(eid, size, values):
    image = Image.new('L', size)
    image.putdata(values)
    stream = io.BytesIO()
    image.save(stream, 'PNG')
    element = Element.image_element(eid, ImageSource.from_bytes(stream.getvalue()),
                                    ImageParameters(base_width=size[0], base_height=size[1]))
    element.id = eid
    return element


@pytest.fixture
def image_project(tmp_path):
    first = picture('first', (3, 2), [0, 255, 0, 255, 0, 255])
    second = picture('second', (2, 1), [0, 0])
    document = ProjectDocument(elements={first.id: first, second.id: second})
    document.export_settings = {'bytes': {'mode': 'row', 'bit_order': 'msb'},
                                'output': {'symbol': 'stage09'}}
    screen = document.screens[document.active_screen_id]
    screen.width, screen.height = 8, 4
    screen.instances = {
        'left': Instance('left', first.id, Rect(0, 0, 3, 2), Presentation()),
        'right': Instance('right', second.id, Rect(4, 0, 2, 1), Presentation()),
    }
    path = tmp_path / 'images.fontproj'
    storage.save_project(document, path)
    return document, path


@pytest.fixture
def text_project(tmp_path):
    font = default_font()
    if not font:
        pytest.skip('no system font available for real FreeType CLI checks')
    bound = tmp_path / ('bound-font' + Path(font).suffix)
    shutil.copyfile(font, bound)
    element = Element.text_element('AB', 'text', FontSource(str(bound), file_hash(bound)))
    element.id = 'text'
    element.text_parameters = replace(element.text_parameters, width=32, height=32, baseline=22)
    document = ProjectDocument(elements={element.id: element})
    document.export_settings = {'output': {'symbol': 'stage09'}}
    path = tmp_path / 'text.fontproj'
    storage.save_project(document, path)
    return document, path, bound


@pytest.mark.parametrize('target,count,total', [
    ('independent', 2, 3), ('page', 1, 4), ('parts', 2, 3), ('bundle', 4, 6),
])
def test_all_targets_report_real_bytes_and_build(cli, image_project, tmp_path, target, count, total):
    _, path = image_project
    result = cli('inspect', path, '--target', target)
    assert result.returncode == 0, result.stderr
    report = json_messages(result)[0]
    assert report['target'] == target
    assert report['record_count'] == len(report['records']) == count
    assert report['pixel_bytes'] == sum(r['byte_length'] for r in report['records']) == total
    expected = {'independent': [[0xA0, 0x40], [0xC0]],
                'page': [[0xAC, 0x40, 0, 0]],
                'parts': [[0xA0, 0x40], [0xC0]],
                'bundle': [[0xA0, 0x40], [0xC0], [0xA0, 0x40], [0xC0]]}
    assert [record['data'] for record in report['records']] == expected[target]
    assert report['warnings'] == []
    destination = tmp_path / target
    built = cli('build', path, '--target', target, '-o', destination)
    assert built.returncode == 0, built.stderr
    messages = json_messages(built)
    assert messages[0] == report
    files = [Path(name) for name in messages[1]['files']]
    assert all(file.is_file() for file in files)
    if target in ('page', 'parts'):
        assert {file.name for file in files} == {f'stage09_{target}.c'}
    else:
        assert {file.name for file in files} == {'stage09.h', 'stage09.c', 'stage09.bin', 'stage09.json'}
        assert (destination / 'stage09.bin').read_bytes() == bytes(sum(expected[target], []))
        manifest = json.loads((destination / 'stage09.json').read_text(encoding='utf-8'))
        assert manifest['target'] == target
        assert manifest['byte_length'] == total
    before = {file.name: file.read_bytes() for file in files}
    assert cli('build', path, '--target', target, '-o', destination).returncode == 0
    assert {file.name: file.read_bytes() for file in files} == before


def test_default_independent_needs_no_instances(cli, image_project, tmp_path):
    document, path = image_project
    document.screens[document.active_screen_id].instances.clear()
    storage.save_project(document, path)
    result = cli('inspect', path)
    assert result.returncode == 0, result.stderr
    assert json_messages(result)[0]['target'] == 'independent'
    assert cli('build', path, '-o', tmp_path / 'independent').returncode == 0
    assert cli('inspect', path, '--target', 'page').returncode == 2
    assert cli('inspect', path, '--target', 'parts').returncode == 2


@pytest.mark.parametrize('target', ['independent', 'bundle'])
def test_repeated_element_filters(cli, image_project, target):
    _, path = image_project
    result = cli('inspect', path, '--target', target, '--element', 'second')
    assert result.returncode == 0, result.stderr
    independent = [r for r in json_messages(result)[0]['records'] if not r['instance_id']]
    assert [r['element_id'] for r in independent] == ['second']
    result = cli('inspect', path, '--target', target, '--element', 'second', '--element', 'first')
    assert result.returncode == 0, result.stderr
    independent = [r for r in json_messages(result)[0]['records'] if not r['instance_id']]
    assert [r['element_id'] for r in independent] == ['first', 'second']


@pytest.mark.parametrize('options', [
    ['--target', 'page', '--element', 'first'],
    ['--target', 'parts', '--element', 'first'],
    ['--element', 'missing'], ['--element', 'first', '--element', 'first'],
    ['--animation-callbacks'], ['--target', 'unknown'],
])
def test_unsupported_v3_options_leave_output_untouched(cli, image_project, tmp_path, options):
    _, path = image_project
    output = tmp_path / 'out'
    output.mkdir()
    sentinel = output / 'stage09.c'
    sentinel.write_bytes(b'previous output')
    for command in ('inspect', 'build'):
        args = [command, path, *options]
        if command == 'build':
            args += ['-o', output]
        result = cli(*args)
        assert result.returncode == 2
        assert result.stderr
    assert sentinel.read_bytes() == b'previous output'
    assert sorted(p.name for p in output.iterdir()) == ['stage09.c']


def test_inspect_warnings_allowed_build_requires_ack(cli, image_project, tmp_path):
    document, path = image_project
    screen = document.screens[document.active_screen_id]
    screen.instances['left'].rect = Rect(-1, 0, 3, 2)
    storage.save_project(document, path)
    result = cli('inspect', path, '--target', 'page')
    assert result.returncode == 0, result.stderr
    assert json_messages(result)[0]['warnings']
    output = tmp_path / 'out'
    output.mkdir()
    sentinel = output / 'stage09_page.c'
    sentinel.write_bytes(b'old')
    rejected = cli('build', path, '--target', 'page', '-o', output)
    assert rejected.returncode == 2
    assert '--allow-warnings' in rejected.stderr
    assert sentinel.read_bytes() == b'old'
    accepted = cli('build', path, '--target', 'page', '-o', output, '--allow-warnings')
    assert accepted.returncode == 0, accepted.stderr
    assert sentinel.read_bytes() != b'old'


@pytest.mark.parametrize('header', [
    {}, [], {'version': True}, {'version': 3}, {'version': 99},
    {'format': 'unknown', 'version': 2},
    {'format': 'unknown', 'format_version': 3, 'schema_version': 3},
    {'format': 'fontstudio-project', 'format_version': True, 'schema_version': 3},
    {'format': 'fontstudio-project', 'format_version': 4, 'schema_version': 3},
    {'format': 'fontstudio-project', 'format_version': 3, 'schema_version': 3},
])
def test_unknown_or_damaged_project_rejected(cli, tmp_path, header):
    path = tmp_path / 'invalid.json'
    path.write_text(json.dumps(header), encoding='utf-8')
    result = cli('build', path, '-o', tmp_path / 'out')
    assert result.returncode == 2
    assert result.stderr
    assert not (tmp_path / 'out').exists()


@pytest.mark.parametrize('content', ['{', '{"version": 1, "version": 2}', '{"version": NaN}'])
def test_invalid_json_is_diagnostic(cli, tmp_path, content):
    path = tmp_path / 'bad.json'
    path.write_text(content, encoding='utf-8')
    result = cli('inspect', path)
    assert result.returncode == 2
    assert result.stderr


@pytest.mark.parametrize('target', ['independent', 'page', 'parts', 'bundle'])
def test_generated_output_cannot_replace_project(cli, image_project, tmp_path, target):
    document, _ = image_project
    name = f'stage09_{target}.c' if target in ('page', 'parts') else 'stage09.json'
    path = tmp_path / name
    storage.save_project(document, path)
    before = path.read_bytes()
    result = cli('build', path, '--target', target, '-o', tmp_path)
    assert result.returncode == 2
    assert 'overwrite' in result.stderr
    assert path.read_bytes() == before
    assert not (tmp_path / 'stage09.bin').exists()


@pytest.mark.parametrize('fault,code', [('KeyboardInterrupt', 130), ('InterruptedError', 130), ('stale', 2)])
def test_commit_cancellation_and_project_reload(cli, image_project, tmp_path, fault, code):
    _, path = image_project
    directory = tmp_path / 'out'
    directory.mkdir()
    sentinel = directory / 'stage09.bin'
    sentinel.write_bytes(b'previous')
    result = cli('build', path, '-o', directory,
                 extra_env={'FONTSTUDIO_TEST_FAULT': fault, 'FONTSTUDIO_TEST_PROJECT': str(path)})
    assert result.returncode == code, result.stderr
    assert sentinel.read_bytes() == b'previous'
    assert list(directory.iterdir()) == [sentinel]
    if fault == 'stale':
        assert 'stale' in result.stderr


def test_changed_font_before_commit_is_rejected(cli, text_project, tmp_path):
    _, path, font = text_project
    result = cli('build', path, '-o', tmp_path / 'out', extra_env={
        'FONTSTUDIO_TEST_FAULT': 'source', 'FONTSTUDIO_TEST_SOURCE': str(font)})
    assert result.returncode == 2
    assert 'source changed' in result.stderr
    assert not (tmp_path / 'out').exists()


def test_build_cannot_replace_bound_font(cli, text_project, tmp_path):
    document, path, font = text_project
    protected = tmp_path / 'stage09.bin'
    shutil.copyfile(font, protected)
    document.elements['text'].source = FontSource(str(protected), file_hash(protected))
    storage.save_project(document, path)
    before = protected.read_bytes()
    result = cli('build', path, '-o', tmp_path)
    assert result.returncode == 2
    assert 'overwrite' in result.stderr
    assert protected.read_bytes() == before
    assert not (tmp_path / 'stage09.h').exists()


def u8g2_args(path, output, converter, alias='--element', eid='text'):
    return ['u8g2', path, alias, eid, '--converter', converter, '-o', output]


@pytest.mark.parametrize('alias', ['--resource', '--element'])
def test_u8g2_aliases_route_single_text_snapshot(cli, text_project, tmp_path, alias):
    _, path, _ = text_project
    converter = tmp_path / 'explicit-converter'
    converter.write_bytes(b'converter double identity')
    output = tmp_path / 'font.c'
    result = cli(*u8g2_args(path, output, converter, alias),
                 extra_env={'FONTSTUDIO_TEST_CONVERTER_DOUBLE': '1'})
    assert result.returncode == 0, result.stderr
    report, metadata = json_messages(result)
    assert report['target'] == 'independent'
    assert report['record_count'] == 2
    assert {r['element_id'] for r in report['records']} == {'text'}
    assert metadata == {'adapter': 'u8g2-test-double', 'symbol': 'stage09', 'glyph_count': 2}
    assert output.read_text(encoding='ascii') == '/* converter double; stage09 */\n'


def test_u8g2_text_unicode_and_single_selection_required(cli, text_project, image_project, tmp_path):
    document, path, _ = text_project
    _, images = image_project
    converter = tmp_path / 'missing-converter'
    output = tmp_path / 'font.c'
    output.write_bytes(b'old font')
    result = cli(*u8g2_args(images, output, converter, eid='first'))
    assert result.returncode == 2
    assert 'one text element' in result.stderr
    document.export_settings['output']['encoding'] = 'gbk'
    storage.save_project(document, path)
    result = cli(*u8g2_args(path, output, converter))
    assert result.returncode == 2
    assert 'Unicode' in result.stderr
    for suffix in (['--element', 'other'], ['--resource', 'text'], ['--animation-callbacks']):
        result = cli(*u8g2_args(path, output, converter), *suffix)
        assert result.returncode == 2
    assert output.read_bytes() == b'old font'


def test_u8g2_requires_warning_ack_and_rereads_after_conversion(cli, text_project, tmp_path):
    document, path, _ = text_project
    document.elements['text'].text_parameters = replace(document.elements['text'].text_parameters,
                                                        width=1, height=1)
    storage.save_project(document, path)
    converter = tmp_path / 'explicit-converter'
    converter.write_bytes(b'converter double identity')
    output = tmp_path / 'font.c'
    output.write_bytes(b'old')
    env = {'FONTSTUDIO_TEST_CONVERTER_DOUBLE': '1'}
    args = u8g2_args(path, output, converter)
    result = cli(*args, extra_env=env)
    assert result.returncode == 2
    assert '--allow-warnings' in result.stderr
    assert json_messages(result)[0]['warnings']
    assert output.read_bytes() == b'old'
    result = cli(*args, '--allow-warnings', extra_env=env)
    assert result.returncode == 0, result.stderr
    output.write_bytes(b'old')
    result = cli(*args, '--allow-warnings', extra_env={**env,
        'FONTSTUDIO_TEST_FAULT': 'converter-stale', 'FONTSTUDIO_TEST_PROJECT': str(path)})
    assert result.returncode == 2
    assert 'stale' in result.stderr
    assert output.read_bytes() == b'old'


@pytest.mark.parametrize('protected', ['project', 'font', 'converter'])
def test_u8g2_protects_input_files(cli, text_project, tmp_path, protected):
    _, path, font = text_project
    converter = tmp_path / 'converter'
    converter.write_bytes(b'converter identity')
    output = {'project': path, 'font': font, 'converter': converter}[protected]
    before = output.read_bytes()
    result = cli(*u8g2_args(path, output, converter),
                 extra_env={'FONTSTUDIO_TEST_CONVERTER_DOUBLE': '1'})
    assert result.returncode == 2
    assert 'overwrite' in result.stderr
    assert output.read_bytes() == before


def test_missing_converter_fails_without_replacing_output(cli, text_project, tmp_path):
    _, path, _ = text_project
    output = tmp_path / 'font.c'
    output.write_bytes(b'old')
    result = cli(*u8g2_args(path, output, tmp_path / 'not-installed'))
    assert result.returncode == 2
    assert result.stderr
    assert output.read_bytes() == b'old'


@pytest.mark.parametrize('version', [1, 2])
def test_legacy_dispatch_default_bundle_and_reject_new_combinations(cli, text_project, tmp_path, version):
    _, _, font = text_project
    resource = Resource(font_path=str(font), font_hash=file_hash(font), text='AB', extra_text='',
                        width=32, height=32, baseline=22)
    path = tmp_path / 'legacy.fontproj'
    save_legacy(Project(resources=[resource]), path)
    if version == 1:
        data = json.loads(path.read_text(encoding='utf-8'))
        data['version'] = 1
        for key in ('objects', 'layout_instances', 'screen_profile'):
            data.pop(key, None)
        path.write_text(json.dumps(data), encoding='utf-8')
    inspected = cli('inspect', path)
    assert inspected.returncode == 0, inspected.stderr
    assert json_messages(inspected)[0]['resources'] == 1
    destination = tmp_path / 'legacy-out'
    result = cli('build', path, '-o', destination)
    assert result.returncode == 0, result.stderr
    binary = destination / 'fontstudio_assets.bin'
    before = binary.read_bytes()
    assert cli('build', path, '--target', 'bundle', '-o', destination).returncode == 0
    for options in (['--target', 'independent'], ['--target', 'page'], ['--target', 'parts'],
                    ['--element', resource.id], ['--animation-callbacks']):
        for command in ('inspect', 'build'):
            args = [command, path, *options]
            if command == 'build':
                args += ['-o', destination]
            result = cli(*args)
            assert result.returncode == 2
            assert 'legacy' in result.stderr or 'animation callbacks' in result.stderr
        assert binary.read_bytes() == before
    # Unknown headers on an otherwise valid legacy body must not fall back.
    data = json.loads(path.read_text(encoding='utf-8'))
    data['format'] = 'unrecognized-project'
    path.write_text(json.dumps(data), encoding='utf-8')
    result = cli('inspect', path)
    assert result.returncode == 2
    assert 'unsupported project format/version' in result.stderr


def test_collect_preserves_lexical_contract_without_qt(cli, tmp_path):
    source = tmp_path / 'screen.c'
    source.write_text('#include "skip.h"\n// "skip"\nconst char *s=u8"安全\\nA\\u00B0C";\n',
                      encoding='utf-8')
    output = tmp_path / 'chars.txt'
    result = cli('collect', source, '--source', '-o', output)
    assert result.returncode == 0, result.stderr
    assert output.read_text(encoding='utf-8') == '安全A°C'
    source.write_text('auto s=R"(unsupported)";', encoding='utf-8')
    assert cli('collect', source, '--source', '-o', output).returncode == 2
    assert output.read_text(encoding='utf-8') == '安全A°C'
    plain = tmp_path / 'plain.txt'
    plain.write_text('ABA安全\n', encoding='utf-8-sig')
    assert cli('collect', plain, '-o', output).returncode == 0
    assert output.read_text(encoding='utf-8') == 'AB安全'
