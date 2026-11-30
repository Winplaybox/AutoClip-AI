import shutil
import urllib.request

import pytest

import autoclip_desktop as launcher


@pytest.mark.parametrize(('system', 'machine', 'asset'), [
    ('darwin', 'arm64', 'darwin-arm64'),
    ('darwin', 'x86_64', 'darwin-x64'),
    ('linux', 'x86_64', 'linux-x64'),
])
def test_unix_bootstrap_installs_both_executables(tmp_path, monkeypatch, system, machine, asset):
    def retrieve(url, path):
        downloads.append(url.rsplit('/', 1)[-1])
        path.write_bytes(b'executable')

    downloads = []
    monkeypatch.setattr(launcher.sys, 'platform', system)
    monkeypatch.setattr(launcher.platform, 'machine', lambda: machine)
    monkeypatch.setattr(urllib.request, 'urlretrieve', retrieve)
    monkeypatch.setenv('PATH', str(tmp_path / 'missing'))
    monkeypatch.setattr(launcher.sys, '_MEIPASS', str(tmp_path / 'bundle'), raising=False)
    launcher.ensure_ffmpeg(tmp_path)
    assert downloads == [f'ffmpeg-{asset}', f'ffprobe-{asset}']
    assert shutil.which('ffmpeg') == str(tmp_path / 'ffmpeg')
    assert shutil.which('ffprobe') == str(tmp_path / 'ffprobe')


def test_launcher_uses_path_before_network(tmp_path, monkeypatch):
    for name in ('ffmpeg', 'ffprobe'):
        binary = tmp_path / name
        binary.touch()
        binary.chmod(0o755)
    monkeypatch.setattr(launcher.sys, 'platform', 'linux')
    monkeypatch.setenv('PATH', str(tmp_path))
    monkeypatch.setattr(launcher, 'download_ffmpeg', lambda *_: pytest.fail('unexpected download'))
    launcher.ensure_ffmpeg(tmp_path / 'cache')
