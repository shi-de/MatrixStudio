"""MatrixStudio frozen desktop entry and unattended release smoke test."""
import json
import sys
from pathlib import Path


def smoke_test(report_path):
    from PIL import Image
    from PySide6.QtWidgets import QApplication, QLabel
    from fontstudio.ui.v3_workbench import MemoryWorkbench, fit_window_to_screen
    from fontstudio.v3 import output
    from fontstudio.v3.model import Element, ImageParameters, ImageSource, Rect
    import io
    from fontstudio import __version__

    path = Path(report_path)
    app = QApplication.instance() or QApplication([])
    window = MemoryWorkbench(config_dir=path.parent / 'v3-smoke-config')
    result = {'kind': 'matrixstudio-release', 'passed': False, 'platform': app.platformName()}
    try:
        fit_window_to_screen(window, app.primaryScreen().availableGeometry(), 1024, 700)
        result['blank'] = not window.session.document.elements and not window._screen().instances
        result['visible'] = (app.primaryScreen().availableGeometry().contains(window.frameGeometry())
                             and window.isVisible())
        result['branding'] = window.windowTitle().startswith('MatrixStudio v3')
        result['size'] = [window.width(), window.height()]
        result['tabs'] = window.tabs.count()
        from fontstudio.ui.about import AboutDialog
        window._about_dialog = AboutDialog(window, release_mode=True, check_on_open=False)
        window._about_dialog.open()
        result['about_release'] = (window._about_dialog.release_mode
                                   and hasattr(window._about_dialog, 'v3_update_button')
                                   and window._about_dialog.github_button.isVisible()
                                   and window._about_dialog.issues_button.isVisible())
        result['navigation'] = ([button.accessibleName() for button in window.navigation.buttons]
                                == ['OLED 布局', '字节 / 导出', '动画预览']
                                and window.tabs.currentIndex() == 0)
        result['branding'] = (result['branding'] and window._about_dialog.windowTitle().startswith('关于 MatrixStudio')
                              and window._about_dialog.findChild(QLabel, 'aboutTitle').text().startswith('MatrixStudio'))
        result['version'] = __version__ in ' '.join(label.text() for label in window._about_dialog.findChildren(QLabel))
        window._about_dialog.close()
        result['dpi'] = app.primaryScreen().logicalDotsPerInch()
        result['device_pixel_ratio'] = app.primaryScreen().devicePixelRatio()
        app.processEvents()
        result['panel_widths'] = window.horizontal_split.sizes()
        result['filters_fit'] = all(b.height() >= b.sizeHint().height() for b in window.filter_buttons.values())
        data = io.BytesIO()
        Image.new('RGB', (2, 2), 'black').save(data, 'PNG')
        element = Element.image_element('smoke', ImageSource.from_bytes(data.getvalue()),
                                        ImageParameters(base_width=2, base_height=2))
        window.session.create(element, Rect(1, 1, 2, 2))
        snapshot = output.render_snapshot(window.session.document, 'bundle')
        files = output.render_files(snapshot)
        result['static_only'] = bool(snapshot.screen_pixels) and not any('animation' in name for name in files)
        result['passed'] = (all(result[key] for key in ('blank', 'visible', 'about_release', 'version',
                                                        'static_only', 'branding', 'navigation', 'filters_fit'))
                            and result['tabs'] == 4)
    except Exception as exc:
        result['error'] = str(exc)
    finally:
        window.session.mark_saved(window.session.document)
        window.close()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    return 0 if result['passed'] else 1


if __name__ == '__main__':
    if len(sys.argv) == 3 and sys.argv[1] == '--smoke-test':
        raise SystemExit(smoke_test(sys.argv[2]))
    from fontstudio.ui.v3_workbench import main
    raise SystemExit(main())
