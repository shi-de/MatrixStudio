# Third-party notices / 第三方组件声明

MatrixStudio 3.0.0 使用下列第三方组件。版权归各权利人，第三方许可独立适用。完整原文及构建时版本清单位于 `licenses/` 和 `licenses/manifest.json`。系统字体、bdfconv、u8g2 和 KK_OLED 的库代码不随软件发行；用户自行选择的字体及转换器仍适用各自许可。

| 组件 | 本机构建版本 | 许可与说明 |
| --- | --- | --- |
| Python | 3.13.9 | PSF 及历史许可，见 PYTHON-LICENSE.txt |
| PySide6 / shiboken6 | 6.9.2 | LGPL-3.0-only；Copyright The Qt Company Ltd. and other contributors |
| Qt 动态库及插件 | 6.9.2 | 本包采用 LGPLv3 路线；各模块及其第三方声明见所附原文和对应源码 |
| Pillow | 12.0.0 | 见 Pillow LICENSE 原文（包括历史 Imaging 许可） |
| freetype-py | 2.5.1 | BSD-3-Clause，Python 绑定许可 |
| FreeType | 2.13.2、2.13.3 | FreeType License（FTL）；本软件的部分功能基于 FreeType Team 的工作 |
| PyInstaller bootloader | 6.22.3 | 完整 COPYING.txt 包含 bootloader exception 和相关 Apache-2.0 条款 |

FreeType 2.13.2 随 freetype-py 使用，Copyright (C) 2000–2023 The FreeType Project；Qt 的字体依赖链另使用 Conda FreeType 2.13.3，Copyright (C) 2000–2024 The FreeType Project。二者分别保留对应许可，不以 Python 绑定的 BSD 许可替代 FreeType 本体许可。

This software is based in part on the work of the FreeType Team.
This software is based in part on the work of the Independent JPEG Group.
OpenSSL: Copyright 1998–2025 The OpenSSL Authors. All rights reserved.

图像、字体和标准库动态依赖可能包含 ICU、OpenSSL、HarfBuzz、Graphite2、GLib、PCRE2、libiconv、JPEG、PNG、TIFF、WebP、OpenJPEG、LittleCMS、AVIF、LERC、zlib、zstd、libdeflate、XZ、bzip2、Expat、libffi、libmpdec 和 Microsoft C/C++ runtime。以当前发行包 `manifest.json` 的实际记录为准；缓存许可正文按原目录保留，避免丢失第三方附加声明。未使用 NumPy/MKL。

## LGPL 共享库与源码来源

本软件以共享库方式使用 Qt/PySide6、GLib 等组件，相关 DLL 位于 `_internal`。可以在遵守相应许可、保持 ABI 和版本兼容的前提下替换这些库；本项目不限制为调试这些替换而进行的逆向工程。替换可能需要同步替换绑定和插件。不要删除 DLL 后仅保留 EXE。

所附 `licenses/source-recipes/` 保存本机构建所对应的 Conda 配方、源码 URL、校验值和补丁，便于定位相同源码；这些配方本身不是完整的对应源码归档。上游源码可从以下项目取得，Conda 的构建修改以所附配方为准：

- Qt 6.9.2：<https://download.qt.io/archive/qt/6.9/6.9.2/submodules/>
- PySide6 / shiboken6 6.9.2：<https://download.qt.io/official_releases/QtForPython/pyside6/PySide6-6.9.2-src/>
- Conda Qt 配方：<https://github.com/AnacondaRecipes/qt-main-feedstock>，对应发行包以缓存配方中的 source URL 和校验值为准。
- GLib：<https://download.gnome.org/sources/glib/2.84/>
- Graphite2：<https://github.com/silnrsi/graphite>
- libiconv：<https://ftp.gnu.org/pub/gnu/libiconv/>
- FreeType：<https://download.savannah.gnu.org/releases/freetype/>

LGPLv3 与其引用的 GPLv3 正文均随包附带。重新公开分发本包时，应保留本声明和全部许可材料，并按相关许可证落实对应源码等发行义务；缓存配方和上游链接不能单独替代这些义务。

## 额外原文来源

- `licenses/freetype-2.13.2/FTL.TXT`：FreeType 官方 `VER-2-13-2` 标签的 `docs/FTL.TXT`，原样保存。
- `licenses/supplemental/`：构建缓存之外需要补充的完整许可；各文件来源见同目录 SOURCES.md。
- 本声明不改变原始许可，出现差异时以组件许可原文为准。
