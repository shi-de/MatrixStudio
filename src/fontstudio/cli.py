"""CLI entry; never imports Qt. Source extraction is limited to quoted C strings."""
from __future__ import annotations
import argparse
from dataclasses import asdict
import json
import re
import sys
from pathlib import Path
import os
import tempfile

from fontstudio.core.engine import build_project
from fontstudio.core.packing import pack
from fontstudio.core.model import is_text_kind
from fontstudio.project.storage import load_project
from fontstudio.exporters.raw import export_bundle

TOKEN = re.compile(r'//[^\n]*|/\*.*?\*/|(?:u8|u|U|L)?"((?:\\.|[^"\\])*)"|\'(?:\\.|[^\'\\])*\'', re.S)
ESCAPE = re.compile(r'\\(?:u[0-9a-fA-F]{4}|U[0-9a-fA-F]{8}|x[0-9a-fA-F]+|[0-7]{1,3}|[abfnrtv\\\'"?]|\r?\n)')


def collect_text(paths, source=False):
    """Conservative lexical extraction, not a preprocessor or arbitrary C parser."""
    texts = []
    for path in paths:
        file = Path(path)
        if file.stat().st_size > 16*1024*1024:
            raise ValueError(f'文本文件过大：{file.name}')
        content = file.read_text(encoding='utf-8-sig')
        if not source:
            texts.append(content)
            continue
        if 'R"' in content:
            raise ValueError('源码收集不支持 C++ 原始字符串，请改用 UTF-8 文本字符集。')
        for match in TOKEN.finditer(content):
            literal = match.group(1)
            if literal is None:
                continue
            # Include directive paths are not displayed strings.
            line_start = content.rfind('\n', 0, match.start()) + 1
            if re.match(r'\s*#\s*include\b', content[line_start:match.start()]):
                continue
            def decode(escape):
                value = escape.group()[1:]
                simple = {'a':'\a', 'b':'\b', 'f':'\f', 'n':'\n', 'r':'\r', 't':'\t', 'v':'\v', '\\':'\\', "'":"'", '"':'"', '?':'?'}
                if value in simple:
                    return simple[value]
                if value in ('\n', '\r\n'):
                    return ''
                if value[0] in 'uUx':
                    return chr(int(value[1:], 16))
                return chr(int(value, 8))
            if re.search(r'\\', ESCAPE.sub('', literal)):
                raise ValueError('源码含不支持的转义序列，请改用 UTF-8 字符集文件。')
            texts.append(ESCAPE.sub(decode, literal))
    return ''.join(dict.fromkeys(c for c in ''.join(texts) if c >= ' ' and not 0xD800 <= ord(c) <= 0xDFFF))


def atomic_text(path, text):
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(prefix='.'+target.name, dir=target.parent)
    try:
        with os.fdopen(handle, 'w', encoding='utf-8', newline='\n') as stream:
            stream.write(text)
        os.replace(temporary, target)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


class _SingleResource(argparse.Action):
    def __call__(self, parser, namespace, values, option_string=None):
        if getattr(namespace, self.dest, None) is not None:
            parser.error('u8g2 requires exactly one --resource/--element ID')
        setattr(namespace, self.dest, values)


def make_parser():
    parser = argparse.ArgumentParser(prog='fontstudio-cli', description='字模工坊 · 离线资源生成（不启动图形界面）')
    commands = parser.add_subparsers(dest='command', required=True)
    for name, help_text in [('inspect', '检查项目与占用'), ('build', '构建全部资源包')]:
        command = commands.add_parser(name, help=help_text)
        command.add_argument('project', type=Path)
        command.add_argument('--target', choices=('independent', 'page', 'parts', 'bundle'),
                             help='v3 默认 independent；旧项目默认 bundle')
        command.add_argument('--element', dest='element_ids', action='append', metavar='ID',
                             help='限定独立/包输出元素，可重复指定')
        command.add_argument('--animation-callbacks', action='store_true', help='仅 v3 bundle 支持兼容动画回调；静态输出不附带回调')
        if name == 'build':
            command.add_argument('-o', '--output', type=Path, required=True)
            command.add_argument('--allow-warnings', action='store_true', help='明确接受裁切等警告；错误始终阻止导出')
    collect = commands.add_parser('collect', help='从 UTF-8 文本或受限 C 字符串收集字符')
    collect.add_argument('files', nargs='+', type=Path)
    collect.add_argument('-o', '--output', type=Path, required=True)
    collect.add_argument('--source', action='store_true', help='只提取双引号字符串；非完整预处理器，需人工核对业务文字')
    adapter = commands.add_parser('u8g2', help='使用明确指定的本地 bdfconv 导出字体')
    adapter.add_argument('project', type=Path)
    adapter.add_argument('--resource', '--element', dest='resource', required=True,
                         action=_SingleResource, help='字体资源/文本元素 ID')
    adapter.add_argument('--converter', type=Path, required=True)
    adapter.add_argument('-o', '--output', type=Path, required=True)
    adapter.add_argument('--allow-warnings', action='store_true')
    adapter.add_argument('--animation-callbacks', action='store_true', help='u8g2 不支持动画回调')
    return parser


def _project_version(path):
    """Dispatch only recognized headers; each storage loader validates the body."""
    data = json.loads(Path(path).read_text(encoding='utf-8-sig'))
    if type(data) is not dict:
        raise ValueError('unsupported project format/version')
    if any(key in data for key in ('format', 'format_version', 'schema_version')):
        if (data.get('format') == 'fontstudio-project'
                and type(data.get('format_version')) is int and data['format_version'] == 3
                and type(data.get('schema_version')) is int and data['schema_version'] == 3):
            return 3
        raise ValueError('unsupported project format/version')
    if type(data.get('version')) is int and data['version'] in (1, 2):
        return data['version']
    raise ValueError('unsupported project format/version')


def _reject_overwrite(paths, inputs):
    protected = {Path(path).resolve() for path in inputs if path}
    for path in paths:
        if Path(path).resolve() in protected:
            raise ValueError('output must not overwrite project or source files')


def _v3_command(args):
    from fontstudio.v3 import output, storage

    document = storage.load_project(args.project)
    if args.command == 'u8g2':
        target, element_ids = 'independent', [args.resource]
        if args.animation_callbacks:
            raise ValueError('u8g2 does not support animation callbacks')
    else:
        target, element_ids = args.target or 'independent', args.element_ids
        if args.animation_callbacks:
            if args.command != 'build' or target != 'bundle':
                raise ValueError('animation callbacks require build --target bundle')
            screen = document.screens[document.active_screen_id]
            if document.export_settings.get('output', {}).get('template', 'standard') not in ('standard', 'c51'):
                raise ValueError('animation callbacks support only standard/c51 templates')
            if not any(item.visible and item.animation.type != 'static' for item in screen.instances.values()):
                raise ValueError('animation callbacks require a visible non-static instance')
    snapshot = output.render_snapshot(document, target, element_ids,
                                      animation_callbacks=args.animation_callbacks)
    output.validate_snapshot(snapshot, document)
    records = [{'element_id': item.element_id, 'instance_id': item.instance_id,
                'kind': item.kind, 'key': item.key,
                'width': len(item.pixels[0]), 'height': len(item.pixels),
                'byte_length': len(item.data), 'data': list(item.data)}
               for item in snapshot.records]
    report = {'target': snapshot.target, 'symbol': snapshot.symbol,
              'record_count': len(records), 'records': records,
              'pixel_bytes': sum(len(item.data) for item in snapshot.records),
              'warnings': snapshot.warnings,
              'screen_size': ([len(snapshot.screen_pixels[0]), len(snapshot.screen_pixels)]
                              if snapshot.screen_pixels else None)}
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if args.command == 'inspect':
        return 0
    if snapshot.warnings and not args.allow_warnings:
        raise ValueError('存在警告；请修复或明确指定 --allow-warnings。')
    current_document = lambda: storage.load_project(args.project)
    if args.command == 'build':
        _reject_overwrite((args.output / name for name in output.render_files(snapshot)),
                          [args.project])
        paths = output.export_snapshot(snapshot, args.output, current_document=current_document,
                                       allow_warnings=args.allow_warnings)
        print(json.dumps({'files': list(map(str, paths))}, ensure_ascii=False))
    else:
        _reject_overwrite([args.output], [args.project, args.converter])
        metadata = output.export_u8g2_snapshot(snapshot, args.output, args.converter,
                                              current_document=current_document,
                                              allow_warnings=args.allow_warnings)
        print(json.dumps(metadata, ensure_ascii=False, default=str))
    return 0


def main(argv=None):
    try:
        if hasattr(sys.stdout, 'reconfigure'):
            sys.stdout.reconfigure(encoding='utf-8')
            sys.stderr.reconfigure(encoding='utf-8')
        args = make_parser().parse_args(argv)
        if args.command == 'collect':
            text = collect_text(args.files, args.source)
            atomic_text(args.output, text)
            print(json.dumps({'characters': len(text), 'output': str(args.output)}, ensure_ascii=False))
            return 0
        if _project_version(args.project) == 3:
            return _v3_command(args)
        if args.animation_callbacks:
            raise ValueError('animation callbacks are not supported by this CLI')
        if args.command in ('inspect', 'build'):
            if args.target not in (None, 'bundle') or args.element_ids is not None:
                raise ValueError('legacy projects support only bundle without --element filters')
        project = load_project(args.project)
        result = build_project(project)
        count = sum(len(item.glyphs) for item in result.resources)
        report = {'issues': [asdict(i) for i in result.issues], 'resources': len(result.resources), 'glyphs': count,
                  'pixel_bytes': sum(len(pack(g.pixels, project.layout)) for r in result.resources for g in r.glyphs),
                  'framebuffer_estimate': (project.screen_width * project.screen_height + 7)//8}
        print(json.dumps(report, ensure_ascii=False, indent=2))
        if result.errors:
            return 2
        if args.command == 'inspect':
            return 0
        if any(i.severity == 'warning' for i in result.issues) and not args.allow_warnings:
            print('存在警告；请修复或明确指定 --allow-warnings。', file=sys.stderr)
            return 2
        if args.command == 'build':
            from fontstudio.exporters.raw import render_bundle
            inputs = [args.project] + [path for resource in project.resources
                                       for path in (resource.font_path, resource.image_path)]
            _reject_overwrite((args.output / name for name in render_bundle(project, result)), inputs)
            paths = export_bundle(project, result, args.output)
            print(json.dumps({'files': list(map(str, paths))}, ensure_ascii=False))
        elif args.command == 'u8g2':
            _reject_overwrite([args.output], [args.project, args.converter] +
                              [r.font_path for r in project.resources])
            from fontstudio.adapters.u8g2 import export_u8g2
            resource = next((r for r in result.resources if r.resource.id == args.resource), None)
            if resource is None or not is_text_kind(resource.resource.kind):
                raise ValueError('未找到指定字体资源 ID')
            print(json.dumps(export_u8g2(resource.glyphs, args.output, project.symbol+'_u8g2', args.converter), ensure_ascii=False, default=str))
        return 0
    except SystemExit as exit_status:
        return exit_status.code
    except (KeyboardInterrupt, InterruptedError):
        print('已取消。', file=sys.stderr)
        return 130
    except Exception as error:
        print(f'{type(error).__name__}: {error}', file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
