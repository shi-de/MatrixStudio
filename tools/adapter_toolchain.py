"""Build explicitly selected adapter tools from source, outside third-party repos.

Run with PYTHONPATH=fontstudio/src. No repository EXE is used or discovered.
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import subprocess
import tempfile

from fontstudio.adapters.u8g2 import GCC, build_converter

U8G2_RENDER_SOURCES = ("u8g2_font.c", "u8g2_hvline.c", "u8g2_ll_hvline.c",
                       "u8g2_intersection.c", "u8x8_8x8.c", "u8g2_kerning.c",
                       "u8x8_display.c", "u8x8_gpio.c")


def build_renderer(repo: Path, font: Path, output: Path, *, gcc: Path = GCC,
                   kk_repo: Path | None = None) -> Path:
    """Compile the real renderer; font must define fontstudio_test_font.

    For KK_OLED, link the snapshot's real font decoder and real pixel buffer;
    only unreachable display-driver code is discarded by the linker.
    """
    repo, font, gcc = (Path(p).resolve(strict=True) for p in (repo, font, gcc))
    output = Path(output).resolve()
    roots = [repo]
    includes = [repo / "csrc"]
    flags = []
    tools = Path(__file__).resolve().parent
    if kk_repo is None:
        sources = [tools / "u8g2_render_harness.c"]
        sources += [repo / "csrc" / name for name in U8G2_RENDER_SOURCES]
    else:
        kk_repo = Path(kk_repo).resolve(strict=True)
        roots.append(kk_repo)
        runtime = kk_repo / "skills/kk-oled-port/assets/kk-oled-runtime"
        includes += [runtime / "include", runtime / "graphics", runtime / "driver"]
        sources = [tools / "kk_oled_render_harness.c", runtime / "graphics/kk_oled_font.c",
                   runtime / "graphics/kk_oled.c"]
        flags += ["-DKK_OLED_TEST"]
    if output in (gcc, font) or any(root == output or root in output.parents for root in roots):
        raise ValueError("renderer output must be outside source repositories, compiler and font")
    for source in sources:
        if not source.is_file():
            raise FileNotFoundError(source)
    with tempfile.TemporaryDirectory(prefix=".fontstudio-render-", dir=output.parent) as work:
        staged = Path(work) / ("render.exe" if os.name == "nt" else "render")
        command = [str(gcc), "-std=c99", "-O2", "-ffunction-sections", "-fdata-sections",
                   "-Wl,--gc-sections", *flags]
        for include in includes:
            command += ["-I", str(include)]
        command += [*map(str, sources), str(font), "-o", str(staged)]
        try:
            subprocess.run(command, cwd=work, capture_output=True, check=True,
                           timeout=60, shell=False)
        except subprocess.CalledProcessError as exc:
            raise RuntimeError(exc.stderr.decode("utf-8", errors="replace")) from exc
        os.replace(staged, output)
    return output


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--gcc", type=Path, default=GCC)
    parser.add_argument("--font", type=Path, help="Build renderer instead of converter; array fontstudio_test_font")
    parser.add_argument("--kk-repo", type=Path, help="Use this explicit KK_OLED snapshot for the renderer")
    args = parser.parse_args()
    if args.kk_repo and not args.font:
        parser.error("--kk-repo requires --font")
    if args.font:
        result = build_renderer(args.repo, args.font, args.output, gcc=args.gcc, kk_repo=args.kk_repo)
    else:
        result = build_converter(args.repo, args.output, gcc=args.gcc)
    print(result)


if __name__ == "__main__":
    main()
