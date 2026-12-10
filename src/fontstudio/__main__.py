from __future__ import annotations
import sys


def main():
    # CLI remains usable without importing Qt or creating QApplication.
    if len(sys.argv) > 1 and sys.argv[1] in ('build', 'inspect', 'collect', 'u8g2', '--help', '-h'):
        from fontstudio.cli import main as cli_main
        return cli_main()
    from fontstudio.ui.v3_workbench import main as desktop_main
    argv = sys.argv[1:]
    if len(argv) == 1 and not argv[0].startswith('-'):
        argv = ['--project', argv[0]]
    return desktop_main(argv)


if __name__ == '__main__':
    raise SystemExit(main())
