"""MatrixStudio frozen desktop entry and unattended release smoke test."""
import json
import sys
from pathlib import Path


def smoke_test(report_path):
    from PIL import Image
    from PySide6.QtCore import QSettings, Qt
    from PySide6.QtWidgets import QApplication, QLabel, QFileDialog, QComboBox, QSpinBox, QPushButton, QGroupBox
    from fontstudio.ui.v3_workbench import MemoryWorkbench, fit_window_to_screen
    from fontstudio.ui.v3_theme import ThemeDialog, ACCENT_PRESETS
    from fontstudio.ui.about import AboutDialog
    from fontstudio.v3 import output
    from fontstudio import __version__

    path = Path(report_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    app = QApplication.instance() or QApplication([])
    # Smoke checks never write the user's registry or V3 preferences.
    QSettings.setDefaultFormat(QSettings.Format.IniFormat)
    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(path.parent / 'smoke-settings'))
    config = path.parent / (path.stem + '-config')
    window = MemoryWorkbench(config_dir=config)
    result = {'kind': 'matrixstudio-release', 'passed': False, 'platform': app.platformName(), 'version': __version__}
    try:
        fit_window_to_screen(window, app.primaryScreen().availableGeometry(), 1024, 700)
        result['blank'] = not window.session.document.elements and not window._screen().instances
        result['visible'] = app.primaryScreen().availableGeometry().contains(window.frameGeometry()) and window.isVisible()
        result['branding'] = window.windowTitle().startswith('MatrixStudio v' + __version__)
        result['size'] = [window.width(), window.height()]
        result['tabs'] = window.tabs.count()
        result['dpi'] = app.primaryScreen().logicalDotsPerInch()
        result['device_pixel_ratio'] = app.primaryScreen().devicePixelRatio()
        result['navigation'] = [b.accessibleName() for b in window.navigation.buttons] == ['OLED 布局', '字节 / 导出', '动画预览']
        result['panel_widths'] = window.horizontal_split.sizes()
        result['theme_sidebar'] = (window.navigation.theme_button.accessibleName() == '主题颜色'
                                   and window.navigation.theme_button.isVisible()
                                   and window.navigation.theme_button.height() >= 24)
        controls = window.findChildren(QSpinBox) + window.findChildren(QComboBox)
        result['controls_fit'] = bool(controls) and all(control.height() >= 24 for control in controls if control.isVisible())
        from fontstudio.ui.v3_pixel_tools import transform_panel, TRANSFORMS
        tools, tool_buttons = transform_panel(lambda operation: None)
        result['pixel_tools'] = (len(tool_buttons) == len(TRANSFORMS)
                                 and [group.title() for group in tools.findChildren(QGroupBox)]
                                 == ['像素变换', '位置与清除']
                                 and all(button.minimumWidth() >= 76 for button in tool_buttons.values()))
        tools.close()
        from fontstudio.ui import support
        import hashlib
        expected_hashes = {'微信赞赏': '4066908FDF307F7CEC3BBC0FFDA9B736C70819EA8A5E5CBE6CA8E1F5D228F0C1',
                           '支付宝': 'CF854ABB2CAFD804A42186C198749A193303F2E6CDFAC999764A7E99371A7B9D'}
        result['support_assets'] = all(image.is_file() and hashlib.sha256(image.read_bytes()).hexdigest().upper() == expected_hashes[label]
                                       for label, image in support.support_images().items())
        result['support_images_visible'] = True
        for image in support.support_images().values():
            popup = support.SupportImageDialog(image, window)
            popup.show()
            app.processEvents()
            result['support_images_visible'] &= (popup.image.isVisible() and popup.image.pixmap() is not None
                                                 and not popup.image.pixmap().isNull())
            popup.resize(420, 510)
            app.processEvents()
            result['support_images_visible'] &= not popup.image.pixmap().isNull()
            popup.close()
        from PySide6.QtCore import QTimer
        choices = []
        original_show = support._show_support_image
        try:
            support._show_support_image = lambda image, parent: choices.append(image)
            for label in expected_hashes:
                def click_option(label=label):
                    choice = app.activeModalWidget()
                    next(button for button in choice.findChildren(QPushButton) if button.text() == label).click()
                QTimer.singleShot(0, click_option)
                support.show_support_choice(window)
        finally:
            support._show_support_image = original_show
        result['support_choice'] = choices == list(support.support_images().values())

        source = path.parent / (path.stem + '-source.png')
        picker = QFileDialog.getOpenFileName
        imports = []
        try:
            QFileDialog.getOpenFileName = staticmethod(lambda *a, **k: (str(source), ''))
            for original, expected in [((1536,1536),(64,64)), ((256,128),(128,64)), ((32,16),(32,16))]:
                Image.new('RGB', original, 'black').save(source)
                window.choose_image()
                element = window._image_element
                assert element is not None, window.issue.text()
                params = element.image_parameters
                imports.append((params.base_width, params.base_height) == expected
                               and element.source.original_bytes == source.read_bytes()
                               and window.edit_heading.text() == '导入图片')
                window.grab().save(str(path.with_name(path.stem + '-image.png')))
                window.cancel_draft()
        finally:
            QFileDialog.getOpenFileName = picker
        result['image_defaults'] = all(imports)
        from fontstudio.v3.image import import_image
        from fontstudio.v3.model import Element, Rect
        source_copy, params = import_image(source)
        element = Element.image_element('smoke', source_copy, params)
        window.session.create(element, Rect(1, 1, 32, 16))
        window.refresh()
        before_doc = window.session.document
        snapshot = output.render_snapshot(before_doc, 'bundle')
        before_files = output.render_files(snapshot)
        result['static_only'] = bool(snapshot.screen_pixels) and not any('animation' in name for name in before_files)

        # Release editor checks use the real desktop/DPR and scratch-only data.
        from fontstudio.ui.v3_controls import control_layout_report
        from fontstudio.ui.v3_image import ImageProcessingDialog
        from fontstudio.core.engine import default_font
        from fontstudio.v3.model import FontSource, digest
        from PySide6.QtTest import QTest
        layouts = {}
        editor_dprs = []
        editor_checks = []
        image_editor = ImageProcessingDialog(window.session, element.id, window)
        image_editor.show()
        app.processEvents()
        editor_dprs.append(image_editor.devicePixelRatioF())
        image_editor.threshold.setValue(70)
        image_editor.restore_parameters.click()
        editor_checks.append(image_editor.edit.candidate == image_editor.edit.original and image_editor.canvas.allowed)
        for tab in range(2):
            image_editor.editor_body.sidebar.setCurrentIndex(tab)
            app.processEvents()
            layouts[f'image-{tab}'] = control_layout_report(image_editor)
            image_editor.grab().save(str(path.with_name(path.stem + f'-image-editor-{tab}.png')))
        image_editor.reject()
        font = default_font()
        assert font, 'A local system font is required for native text editor smoke'
        text_element = Element.text_element('editor smoke', 'AB', FontSource(font, digest(Path(font).read_bytes())))
        window.session.create(text_element)
        window.refresh()
        window.edit_advanced()
        app.processEvents()
        advanced = window.advanced
        editor_dprs.append(window.advanced_window.devicePixelRatioF())
        editor_checks.append(advanced.canvas.allowed and advanced.pixel_draft is not None)
        advanced.scope.setCurrentIndex(1)
        advanced.controls['threshold'].spin.setValue(90)
        QTest.qWait(150)
        editor_checks.append(advanced.canvas.allowed and advanced.pixel_draft is not None)
        pixels = [list(row) for row in advanced.canvas.pixels]
        pixels[0][0] = 1 - pixels[0][0]
        advanced.canvas.set_pixels(pixels)
        advanced.pixels_changed(pixels)
        advanced.controls['threshold'].spin.setValue(240)
        editor_checks.append(advanced.canvas.allowed and advanced.canvas.pixels[0][0] == pixels[0][0])
        for tab in range(2):
            advanced.editor_body.sidebar.setCurrentIndex(tab)
            app.processEvents()
            layouts[f'text-{tab}'] = control_layout_report(window.advanced_window)
            window.advanced_window.grab().save(str(path.with_name(path.stem + f'-text-editor-{tab}.png')))
        advanced.cancel()
        window.advanced_window.hide()
        window.session.undo()
        window.refresh()
        result['editor_dprs'] = editor_dprs
        result['editor_layouts'] = layouts
        result['editor_controls_fit'] = all(rows and all(row['passed'] for row in rows) for rows in layouts.values())
        result['editor_drafts'] = all(editor_checks) and window.session.document == before_doc

        manager = window.theme_manager
        initial = dict(manager.current)
        dialog = ThemeDialog(window, manager)
        dialog.open()
        dialog.appearance.setCurrentIndex(dialog.appearance.findData('dark'))
        dialog.color.setText('#2F71CA')
        app.processEvents()
        result['theme_preview'] = manager.current['appearance'] == 'dark'
        dialog.color.setText('invalid')
        result['theme_validation'] = not dialog.apply_button.isEnabled()
        dialog.reject()
        result['theme_cancel'] = manager.current == initial
        checks = []
        for mode in ('light', 'dark'):
            for accent in ACCENT_PRESETS.values():
                manager.apply({'appearance': mode, 'accent': accent})
                app.processEvents()
                checks.append(output.render_files(output.render_snapshot(window.session.document, 'bundle')) == before_files)
        result['theme_pixels_exports_unchanged'] = all(checks) and window.session.document == before_doc
        dialog = ThemeDialog(window, manager)
        dialog.open()
        dialog.appearance.setCurrentIndex(dialog.appearance.findData('dark'))
        dialog.color.setText('#327ACB')
        app.processEvents()
        result['theme_buttons_visible'] = dialog.apply_button.isVisible() and dialog.rect().contains(dialog.buttons.geometry())
        dialog.grab().save(str(path.with_name(path.stem + '-theme-dark.png')))
        dialog.accept()
        saved = dict(manager.current)
        restarted = MemoryWorkbench(config_dir=config)
        import subprocess
        persistence_report = path.with_name(path.stem + '-restarted.json')
        command = ([sys.executable] if getattr(sys, 'frozen', False) else [sys.executable, str(Path(__file__).resolve())])
        subprocess.run(command + ['--verify-theme', str(config), str(persistence_report)], check=True, timeout=30)
        result['theme_restart_process'] = json.loads(persistence_report.read_text(encoding='utf-8'))['passed']
        result['theme_persist'] = restarted.preferences.get('theme') == saved and manager.current == saved
        restarted.close()
        from PySide6.QtCore import QTimer
        from PySide6.QtGui import QColor
        from PySide6.QtWidgets import QColorDialog
        picker_check = ThemeDialog(window, manager)
        picker_check.open()
        def choose_color():
            picker = app.activeModalWidget()
            if isinstance(picker, QColorDialog):
                picker.setCurrentColor(QColor('#7C65AC'))
                picker.accept()
        QTimer.singleShot(0, choose_color)
        picker_check._choose_color()
        result['theme_color_picker'] = picker_check.color.text() == '#7C65AC'
        picker_check.reject()
        manager.apply({'appearance': 'system', 'accent': initial['accent']})
        result['theme_system'] = manager.current['appearance'] == 'system' and manager.tokens['dark'] == manager.system_is_dark()

        about = AboutDialog(window, release_mode=True, check_on_open=False)
        about.open()
        app.processEvents()
        result['about_release'] = about.release_mode and about.v3_update_button.isVisible() and about.github_button.isVisible() and about.issues_button.isVisible()
        result['about_version'] = __version__ in about.current_label.text()
        result['offline_current_notes'] = __version__ in about.v3_current_notes.toPlainText() and '初始正式版' in about.v3_current_notes.toPlainText()
        result['about_no_retired_hint'] = not any(tag in about.v3_install_hint.text() for tag in ('3.0.0', '3.0.1', '3.0.2'))
        result['about_no_retired_notes'] = not any(tag in about.v3_current_notes.toPlainText() for tag in ('3.0.0', '3.0.1', '3.0.2'))
        result['about_actions_visible'] = about.rect().contains(about.v3_check_button.geometry()) and about.v3_check_button.isVisible()
        about.grab().save(str(path.with_name(path.stem + '-about.png')))
        from fontstudio.ui.v3_update import UpdateFailure
        about._v3_prepared(UpdateFailure('URLError', 'SSL: UNEXPECTED_EOF_WHILE_READING', 'downloading'))
        result['about_failure_detail'] = ('下载' in about.v3_status.text()
                                          and 'UNEXPECTED_EOF_WHILE_READING' in about.v3_status.text()
                                          and '原安装未修改' in about.v3_status.text())
        about.close()
        for index in (1, 2, 0):
            window.navigate(index)
            app.processEvents()
            result['navigation'] = result['navigation'] and window._active_page == index
        window.resize(850, 560)
        app.processEvents()
        result['small_window'] = window.width() <= 850 and window.height() <= 560
        result['filters_fit'] = all(b.height() >= b.sizeHint().height() for b in window.filter_buttons.values())
        window.grab().save(str(path.with_name(path.stem + '-main.png')))
        required = ('blank','visible','branding','navigation','image_defaults','static_only','theme_preview',
                    'theme_validation','theme_cancel','theme_pixels_exports_unchanged','theme_buttons_visible',
                    'theme_persist','theme_restart_process','theme_color_picker','theme_system','about_release','about_version',
                    'offline_current_notes','about_no_retired_hint','about_no_retired_notes','about_actions_visible','about_failure_detail','small_window','filters_fit',
                    'theme_sidebar','controls_fit','pixel_tools','support_assets','support_images_visible','support_choice',
                    'editor_controls_fit','editor_drafts')
        result['passed'] = all(result[key] for key in required) and result['tabs'] == 4
    except Exception as exc:
        result['error'] = str(exc)
        import traceback
        result['traceback'] = traceback.format_exc()
    finally:
        window.cancel_draft()
        window.session.mark_saved(window.session.document)
        window.close()
        path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    return 0 if result['passed'] else 1


if __name__ == '__main__':
    if len(sys.argv) == 4 and sys.argv[1] == '--verify-theme':
        from PySide6.QtWidgets import QApplication
        from fontstudio.ui.v3_workbench import MemoryWorkbench
        app = QApplication([])
        window = MemoryWorkbench(config_dir=Path(sys.argv[2]))
        passed = (window.preferences.get('theme') == {'appearance': 'dark', 'accent': '#327ACB'}
                  and window.theme_manager.current == window.preferences['theme'])
        window.close()
        Path(sys.argv[3]).write_text(json.dumps({'passed': passed}), encoding='utf-8')
        raise SystemExit(0 if passed else 1)
    if len(sys.argv) == 3 and sys.argv[1] == '--smoke-test':
        raise SystemExit(smoke_test(sys.argv[2]))
    from fontstudio.ui.v3_workbench import main
    raise SystemExit(main())
