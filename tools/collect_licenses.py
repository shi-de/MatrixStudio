"""Collect license texts for the exact Conda packages used by PyInstaller.

Reads build metadata and installed package records; never imports target DLLs,
fetches files, or modifies the Python installation. Non-Conda builds retain the
project notices and wheel metadata licenses and report missing package records.
"""
from __future__ import annotations
import argparse
import ast
from importlib import metadata
import json
from pathlib import Path
import shutil
import sys


def collect(dist: Path, analysis: Path) -> None:
    root = Path(__file__).resolve().parents[1]
    target = dist/'licenses'
    target.mkdir(exist_ok=True)
    shutil.copytree(root/'licenses', target, dirs_exist_ok=True)
    shutil.copy2(root/'THIRD_PARTY_NOTICES.md', dist/'THIRD_PARTY_NOTICES.md')
    sources = set()
    def walk(value):
        if isinstance(value, (tuple, list)):
            if len(value) == 3 and all(isinstance(v, str) for v in value):
                if Path(value[1]).is_file():
                    sources.add(Path(value[1]).resolve())
            else:
                for item in value:
                    walk(item)
    walk(ast.literal_eval(analysis.read_text(encoding='utf-8')))
    prefix = Path(sys.prefix).resolve()
    relative = set()
    for source in sources:
        try:
            relative.add(source.relative_to(prefix).as_posix().lower())
        except ValueError:
            pass
    packages = []
    missing = []
    for record in sorted((prefix/'conda-meta').glob('*.json')):
        info = json.loads(record.read_text(encoding='utf-8'))
        if not relative.intersection(p.replace('\\', '/').lower() for p in info.get('files', [])):
            continue
        identity = f"{info['name']}-{info['version']}-{info['build']}"
        cache = Path(info.get('link', {}).get('source', prefix/'pkgs'/identity))
        license_dir = cache/'info/licenses'
        entry = {key: info.get(key) for key in ('name', 'version', 'build', 'license', 'channel')}
        entry['license_texts'] = []
        if license_dir.is_dir():
            destination = target/'conda'/identity
            shutil.copytree(license_dir, destination, dirs_exist_ok=True)
            entry['license_texts'] = [p.relative_to(target).as_posix() for p in sorted(destination.rglob('*')) if p.is_file()]
        else:
            missing.append(identity)
        # Preserve source URLs/checksums and build patches for shared LGPL libs.
        if 'LGPL' in str(info.get('license', '')).upper() or info['name'] in ('pyside6', 'qtbase', 'qtsvg', 'qtwebengine', 'graphite2', 'libiconv'):
            recipe = cache/'info/recipe'
            if recipe.is_dir():
                shutil.copytree(recipe, target/'source-recipes'/identity, dirs_exist_ok=True)
        packages.append(entry)
    for name in ('freetype-py', 'pyinstaller', 'pillow'):
        package = metadata.distribution(name)
        for filename in package.files or []:
            if any('license' in part.lower() or part.lower() in ('copying', 'copying.txt', 'notice') for part in filename.parts[1:]):
                source = Path(package.locate_file(filename))
                if source.is_file():
                    destination = target/'python-packages'/name/Path(*filename.parts[1:])
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(source, destination)
    python_license = prefix/'LICENSE_PYTHON.txt'
    if python_license.is_file():
        shutil.copy2(python_license, target/'PYTHON-LICENSE.txt')
    # libiconv's full COPYING supplies the GPLv3 text referenced by LGPLv3.
    for package in packages:
        if package['name'] == 'libiconv':
            for item in package['license_texts']:
                path = target/item
                if path.name == 'COPYING' and 'GNU GENERAL PUBLIC LICENSE' in path.read_text(errors='replace'):
                    shutil.copy2(path, target/'GPL-3.0.txt')
    (target/'manifest.json').write_text(json.dumps({'packages': packages,
        'missing_cached_license_directories': missing,
        'note': 'Source recipes record upstream sources and Conda build patches; they are not the full corresponding source.'},
        ensure_ascii=False, indent=2), encoding='utf-8')
    print(f'License materials: {len(packages)} Conda packages; {len(missing)} missing cached license directories')
    if missing:
        print('Missing cached licenses: '+', '.join(missing))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dist', type=Path, required=True)
    parser.add_argument('--analysis', type=Path, required=True)
    args = parser.parse_args()
    collect(args.dist.resolve(strict=True), args.analysis.resolve(strict=True))
