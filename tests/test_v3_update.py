"""Release integrity, hostile archives and save cancellation use no network."""
import hashlib
import ssl
import io
import os
import zipfile
from pathlib import Path

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import pytest
from PySide6.QtWidgets import QApplication, QMessageBox
from fontstudio.ui import v3_update as update
from fontstudio.ui.about import AboutDialog
from fontstudio.updates import UpdateResult


def zipped(entries):
    out = io.BytesIO()
    with zipfile.ZipFile(out, 'w') as archive:
        for name, value in entries.items():
            archive.writestr(name, value)
    return out.getvalue()


def fake_download(data, checksum=None):
    def fetch(request, timeout):
        raw = (f'{checksum or hashlib.sha256(data).hexdigest()}  MatrixStudio-3.0.2-win64.zip\n'.encode()
               if request.full_url.endswith('SHA256SUMS.txt') else data)
        response = io.BytesIO(raw)
        response.headers = {'Content-Length': str(len(raw))}
        return response
    return fetch


def test_verified_staging_keeps_installation_untouched(tmp_path):
    install = tmp_path / 'MatrixStudio'
    install.mkdir()
    (install / 'MatrixStudio.exe').write_bytes(b'old')
    data = zipped({'MatrixStudio/MatrixStudio.exe': b'new', 'MatrixStudio/_internal/a.dll': b'lib'})
    progress = []
    phases = []
    staging = update.stage_release('v3.0.2', install, opener=fake_download(data),
                                   progress=lambda a, b: progress.append((a, b)), phase=phases.append)
    assert (install / 'MatrixStudio.exe').read_bytes() == b'old'
    assert (staging / 'prepared/MatrixStudio.exe').read_bytes() == b'new'
    assert progress[-1] == (len(data), len(data))
    assert phases == ['downloading', 'verifying', 'extracting']


def test_bad_checksum_removes_staging_and_keeps_install(tmp_path):
    install = tmp_path / 'MatrixStudio'
    install.mkdir()
    (install / 'MatrixStudio.exe').write_bytes(b'old')
    with pytest.raises(ValueError, match='SHA256'):
        update.stage_release('v3.0.2', install, opener=fake_download(b'bad', '0' * 64))
    assert list(tmp_path.iterdir()) == [install]
    assert (install / 'MatrixStudio.exe').read_bytes() == b'old'


@pytest.mark.parametrize('name', ['MatrixStudio/../escape.exe', '/MatrixStudio/x',
    'MatrixStudio/C:/x', 'MatrixStudio/CON.txt', 'MatrixStudio/a./x', 'MatrixStudio/a\\x'])
def test_reject_unsafe_archive_paths(tmp_path, name):
    archive = tmp_path / 'bad.zip'
    archive.write_bytes(zipped({name: b'bad'}))
    with pytest.raises(ValueError):
        update._extract(archive, tmp_path / 'out')
    assert not (tmp_path / 'escape.exe').exists()


def test_case_aliases_and_links_rejected(tmp_path):
    archive = tmp_path / 'bad.zip'
    archive.write_bytes(zipped({'MatrixStudio/A': b'a', 'MatrixStudio/a': b'b'}))
    with pytest.raises(ValueError, match='重复'):
        update._extract(archive, tmp_path / 'out')
    with zipfile.ZipFile(archive, 'w') as out:
        link = zipfile.ZipInfo('MatrixStudio/link')
        link.external_attr = 0o120777 << 16
        out.writestr(link, 'target')
    with pytest.raises(ValueError, match='链接'):
        update._extract(archive, tmp_path / 'other')


def test_cancel_save_never_schedules_install(tmp_path, monkeypatch):
    from fontstudio.ui.v3_workbench import MemoryWorkbench
    app = QApplication.instance() or QApplication([])
    owner = MemoryWorkbench(config_dir=tmp_path / 'config')
    dialog = AboutDialog(owner, release_mode=True, check_on_open=False)
    dialog._v3_result = UpdateResult('newer', 'new', 'v3.0.2', 'notes')
    staging = tmp_path / 'staging'
    staging.mkdir()
    calls = []
    monkeypatch.setattr(QMessageBox, 'question', lambda *a: QMessageBox.StandardButton.Yes)
    monkeypatch.setattr(owner, '_allow_project_replacement', lambda: False)
    monkeypatch.setattr(update, 'schedule_replace', lambda *a: calls.append(a))
    dialog._v3_prepared(staging)
    assert not calls and not staging.exists()
    assert '取消退出' in dialog.v3_status.text()
    dialog.close()
    owner.close()
    app.processEvents()


def test_about_current_release_and_offline_result(tmp_path):
    app = QApplication.instance() or QApplication([])
    dialog = AboutDialog(release_mode=True, check_on_open=False)
    dialog._v3_checked(UpdateResult('current', '最新', 'v3.0.1', '本次改动'))
    assert dialog.v3_notes.toPlainText() == '本次改动'
    assert 'v3.0.1' in dialog.latest_label.text()
    assert not dialog.v3_update_button.isEnabled()
    dialog._v3_checked(UpdateResult('error', '无法连接 GitHub'))
    assert '无法连接' in dialog.v3_status.text()
    dialog.close()
    app.processEvents()

def test_cancel_download_cleans_up(tmp_path):
    install = tmp_path / 'MatrixStudio'
    install.mkdir()
    (install / 'MatrixStudio.exe').write_bytes(b'old')
    with pytest.raises(InterruptedError):
        update.stage_release('v3.0.2', install, opener=fake_download(b'archive'), cancelled=lambda: True)
    assert list(tmp_path.iterdir()) == [install]


def test_inspector_form_and_filter_buttons_fit(tmp_path):
    from fontstudio.ui.v3_workbench import MemoryWorkbench
    from fontstudio.v3 import Element, Rect, ImageParameters
    from fontstudio.v3.model import ImageSource
    from PIL import Image
    from PySide6.QtWidgets import QLineEdit
    app = QApplication.instance() or QApplication([])
    window = MemoryWorkbench(config_dir=tmp_path / 'settings')
    window.resize(1280, 790)
    window.show()
    data = io.BytesIO()
    Image.new('RGB', (2, 2), 'black').save(data, 'PNG')
    element = Element.image_element('image', ImageSource.from_bytes(data.getvalue()),
                                    ImageParameters(base_width=2, base_height=2))
    window.session.create(element, Rect(0, 0, 2, 2))
    window._select('instance', next(iter(window._screen().instances)))
    app.processEvents()
    inputs = window.right.findChildren(QLineEdit)
    assert len(inputs) >= 4
    assert all(control.isVisible() and control.width() > 50 for control in inputs[:4])
    assert all(b.height() >= b.sizeHint().height() for b in window.filter_buttons.values())
    window.session.mark_saved(window.session.document)
    window.close()
    app.processEvents()


def test_checksum_failure_never_announces_extraction(tmp_path):
    install = tmp_path / 'MatrixStudio'
    install.mkdir()
    (install / 'MatrixStudio.exe').write_bytes(b'old')
    phases = []
    with pytest.raises(ValueError, match='SHA256'):
        update.stage_release('v3.0.2', install, opener=fake_download(b'bad', '0' * 64), phase=phases.append)
    assert phases == ['downloading', 'verifying']
    assert list(tmp_path.iterdir()) == [install]


def test_preparation_phase_ui(tmp_path):
    app = QApplication.instance() or QApplication([])
    dialog = AboutDialog(release_mode=True, check_on_open=False)
    dialog._v3_phase('verifying')
    assert '校验 SHA256' in dialog.v3_status.text()
    dialog._v3_phase('extracting')
    assert '安全解压' in dialog.v3_status.text()
    dialog.close()


def test_transient_tls_eof_retries_checksum_download_and_stages_real_package(tmp_path):
    install = tmp_path / 'MatrixStudio'
    install.mkdir()
    (install / 'MatrixStudio.exe').write_bytes(b'old')
    data = zipped({'MatrixStudio/MatrixStudio.exe': b'new', 'MatrixStudio/_internal/a.dll': b'lib'})
    base = fake_download(data)
    requests = []

    def fetch(request, timeout):
        requests.append(request.full_url)
        if request.full_url.endswith('SHA256SUMS.txt') and requests.count(request.full_url) == 1:
            raise update.URLError(ssl.SSLEOFError(8, 'UNEXPECTED_EOF_WHILE_READING'))
        return base(request, timeout)

    phases = []
    staging = update.stage_release('v3.0.2', install, opener=fetch, phase=phases.append)
    assert len(requests) == 3  # archive, failed checksum, successful checksum retry
    assert requests[1] == requests[2]
    assert phases == ['downloading', 'retrying', 'downloading', 'verifying', 'extracting']
    assert (staging / 'prepared/MatrixStudio.exe').read_bytes() == b'new'
    assert (install / 'MatrixStudio.exe').read_bytes() == b'old'


def test_permanent_http_error_is_not_retried(tmp_path):
    from urllib.error import HTTPError
    install = tmp_path / 'MatrixStudio'
    install.mkdir()
    (install / 'MatrixStudio.exe').write_bytes(b'old')
    calls = []

    def fetch(request, timeout):
        calls.append(request.full_url)
        raise HTTPError(request.full_url, 404, 'not found', {}, None)

    with pytest.raises(HTTPError):
        update.stage_release('v3.0.2', install, opener=fetch)
    assert len(calls) == 1 and list(tmp_path.iterdir()) == [install]


def test_update_failure_details_include_phase_and_error_but_not_secret_url():
    failure = update.UpdateFailure('URLError', 'https://release-assets.githubusercontent.com/blob?sig=secret&jwt=private TLS handshake EOF', 'downloading')
    detail = update.failure_details(failure)
    assert '下载' in detail and 'URLError' in detail and 'TLS handshake EOF' in detail
    assert 'release-assets.githubusercontent.com' not in detail and 'secret' not in detail and 'private' not in detail
    assert len(detail) < 320


def test_about_displays_update_failure_reason(tmp_path):
    app = QApplication.instance() or QApplication([])
    dialog = AboutDialog(release_mode=True, check_on_open=False)
    dialog._v3_result = UpdateResult('newer', 'new', 'v1.0.2', 'notes')
    dialog._v3_prepared(update.UpdateFailure('URLError', 'SSL: UNEXPECTED_EOF_WHILE_READING', 'downloading'))
    assert '下载' in dialog.v3_status.text()
    assert 'UNEXPECTED_EOF_WHILE_READING' in dialog.v3_status.text()
    assert '原安装未修改' in dialog.v3_status.text()
    assert dialog.v3_update_button.isEnabled()
    dialog.close()
    app.processEvents()


def test_transient_retry_exhausted_keeps_install_untouched(tmp_path, monkeypatch):
    install = tmp_path / 'MatrixStudio'
    install.mkdir()
    (install / 'MatrixStudio.exe').write_bytes(b'old')
    calls = []
    monkeypatch.setattr(update.time, 'sleep', lambda _: None)

    def fail(request, timeout):
        calls.append(request.full_url)
        raise update.URLError(ssl.SSLEOFError(8, 'UNEXPECTED_EOF_WHILE_READING'))

    with pytest.raises(update.URLError):
        update.stage_release('v3.0.2', install, opener=fail)
    assert len(calls) == update.FETCH_ATTEMPTS
    assert list(tmp_path.iterdir()) == [install]
    assert (install / 'MatrixStudio.exe').read_bytes() == b'old'


def test_truncated_download_retries_from_start(tmp_path, monkeypatch):
    install = tmp_path / 'MatrixStudio'
    install.mkdir()
    (install / 'MatrixStudio.exe').write_bytes(b'old')
    data = zipped({'MatrixStudio/MatrixStudio.exe': b'new', 'MatrixStudio/_internal/a.dll': b'lib'})
    real_fetch = fake_download(data)
    archive_requests = []
    monkeypatch.setattr(update.time, 'sleep', lambda _: None)

    def fetch(request, timeout):
        if request.full_url.endswith('.zip'):
            archive_requests.append(request.full_url)
            if len(archive_requests) == 1:
                response = io.BytesIO(data[:20])
                response.headers = {'Content-Length': str(len(data))}
                return response
        return real_fetch(request, timeout)

    staging = update.stage_release('v3.0.2', install, opener=fetch)
    assert len(archive_requests) == 2
    assert (staging / 'prepared/MatrixStudio.exe').read_bytes() == b'new'
    assert (install / 'MatrixStudio.exe').read_bytes() == b'old'


def test_cancelled_download_is_not_retried(tmp_path, monkeypatch):
    install = tmp_path / 'MatrixStudio'
    install.mkdir()
    (install / 'MatrixStudio.exe').write_bytes(b'old')
    calls = []
    monkeypatch.setattr(update.time, 'sleep', lambda _: pytest.fail('cancel must not sleep'))

    def fetch(request, timeout):
        calls.append(request.full_url)
        return fake_download(b'zip')(request, timeout)

    with pytest.raises(InterruptedError):
        update.stage_release('v3.0.2', install, opener=fetch, cancelled=lambda: True)
    assert len(calls) == 1
    assert list(tmp_path.iterdir()) == [install]
