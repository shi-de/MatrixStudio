from pathlib import Path
root = Path(SPECPATH)
a = Analysis([str(root / 'run_v3_desktop.py')], pathex=[str(root / 'src')],
             binaries=[], datas=[(str(root / 'src/fontstudio/ui/assets'), 'fontstudio/ui/assets')],
             hiddenimports=['freetype'], hookspath=[], runtime_hooks=[],
             excludes=['numpy', 'matplotlib', 'scipy', 'pandas', 'IPython', 'notebook', 'tkinter',
                       'PyQt5', 'PyQt6', 'PySide2', 'pytest'])
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name='MatrixStudio',
          debug=False, bootloader_ignore_signals=False, strip=False, upx=False, console=False,
          icon=str(root / 'src/fontstudio/ui/assets/matrixstudio.ico'),
          version=str(root / 'tools/windows-version.txt'))
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name='MatrixStudio')
