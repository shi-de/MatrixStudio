"""Archive an onedir release, preserving its folder and checking ZIP integrity."""
from __future__ import annotations
import argparse
import hashlib
from pathlib import Path
import zipfile
import tomllib


def _project_version() -> str:
    pyproject = Path(__file__).resolve().parents[1] / 'pyproject.toml'
    return tomllib.loads(pyproject.read_text(encoding='utf-8'))['project']['version']


def package(directory: Path, version: str | None = None) -> Path:
    version = version or _project_version()
    directory = directory.resolve(strict=True)
    product = 'MatrixStudio' if (directory/'MatrixStudio.exe').is_file() else 'FontStudio'
    if not (directory/f'{product}.exe').is_file():
        raise ValueError('MatrixStudio.exe or FontStudio.exe is missing')
    files = sorted(p for p in directory.rglob('*') if p.is_file() and p.name != 'SHA256SUMS.txt')
    if any(p.suffix.lower() in ('.ttf', '.ttc', '.otf') or p.name.lower() == 'bdfconv.exe' for p in files):
        raise ValueError('release must not bundle fonts or bdfconv')
    sums = ''.join(f'{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.relative_to(directory).as_posix()}\n' for p in files)
    (directory/'SHA256SUMS.txt').write_text(sums, encoding='utf-8', newline='\n')
    output = directory.parent/f'{product}-{version}-win64.zip'
    staged = output.with_suffix('.zip.tmp')
    try:
        with zipfile.ZipFile(staged, 'w', zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
            for path in sorted(p for p in directory.rglob('*') if p.is_file()):
                archive.write(path, path.relative_to(directory.parent).as_posix())
        with zipfile.ZipFile(staged) as archive:
            failed = archive.testzip()
            if failed:
                raise RuntimeError(f'ZIP integrity check failed: {failed}')
        staged.replace(output)
    finally:
        staged.unlink(missing_ok=True)
    checksum = hashlib.sha256(output.read_bytes()).hexdigest()
    output.with_suffix('.zip.sha256').write_text(f'{checksum}  {output.name}\n', encoding='ascii')
    if product == 'MatrixStudio':
        (directory.parent/'SHA256SUMS.txt').write_text(f'{checksum}  {output.name}\n', encoding='ascii')
    print(f'ZIP verified: {output.name} ({output.stat().st_size/1024/1024:.1f} MiB)')
    print(f'SHA256: {checksum}')
    return output


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--directory', type=Path, required=True)
    parser.add_argument('--version', help='archive version; defaults to pyproject.toml')
    args = parser.parse_args()
    package(args.directory, args.version)
