import hashlib
import io
import json
import os
import platform
import shlex
import shutil
import signal
import socket
import stat
import subprocess
import sys
import tarfile
import threading
import time
import zipfile
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

import autoclip_updater
from updates import ASSETS, EXE, HELPER, download, extract, parse_manifest, version_parts

DESKTOP = Path(__file__).resolve().parents[1]


def manifest(version="1.1.10"):
    return {"version": version, "assets": {target: {"name": name, "sha256": "a" * 64}
                                           for target, name in ASSETS.items()}}


def test_versions_compare_numerically_and_reject_invalid_components():
    assert version_parts("1.1.10") > version_parts("1.1.2")
    assert version_parts("2.0.0") > version_parts("1.99.999")
    for value in ("1.1", "v1.1.0", "1.1.01", "1.1.0-beta", False, None):
        with pytest.raises(ValueError):
            version_parts(value)


@pytest.mark.parametrize("field,value", [("name", "../untrusted.zip"), ("sha256", "oops")])
def test_manifest_rejects_unexpected_asset_metadata(field, value):
    info = manifest()
    assert parse_manifest(info) == info
    info["assets"]["win64"][field] = value
    with pytest.raises(ValueError, match="Invalid update asset"):
        parse_manifest(info)
    del info["assets"]["win64"]
    with pytest.raises(ValueError, match="Incomplete"):
        parse_manifest(info)


def test_checksum_mismatch_rejects_download(tmp_path):
    class Response(io.BytesIO):
        headers = {"Content-Length": "3"}
    seen = []
    def mock_open(url, timeout):
        return Response(b"bad")
    with pytest.raises(ValueError, match="checksum did not match"):
        download(mock_open, "https://example.test/update.zip", tmp_path / "test.zip", "0" * 64,
                 lambda size, total: seen.append((size, total)))
    assert seen == [(3, 3)]


def test_extraction_rejects_traversal(tmp_path):
    archive = tmp_path / "bad.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        item = tarfile.TarInfo("AutoClipDesktop/../../outside")
        item.size = 3
        tar.addfile(item, io.BytesIO(b"bad"))
    with pytest.raises(ValueError, match="Invalid path"):
        extract(archive, tmp_path / "staged")
    assert not (tmp_path / "outside").exists()


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX staging symlinks")
@pytest.mark.parametrize("target", ["resource", "../../outside"], ids=["internal", "escaping"])
def test_extraction_checks_symlinks_under_canonical_staging_parent(tmp_path, target):
    staging_parent = tmp_path / "real"
    staging_parent.mkdir()
    alias = tmp_path / "alias"
    alias.symlink_to(staging_parent, target_is_directory=True)
    root = alias / "staged"
    root.mkdir()
    (root / "outside").write_bytes(b"outside")

    archive = tmp_path / "update.zip"
    with zipfile.ZipFile(archive, "w") as bundle:
        for launcher in (EXE, HELPER):
            item = zipfile.ZipInfo(f"AutoClipDesktop/{launcher}")
            item.external_attr = (stat.S_IFREG | 0o755) << 16
            bundle.writestr(item, b"launcher")
        bundle.writestr("AutoClipDesktop/_internal/resource", b"resource")
        link = zipfile.ZipInfo("AutoClipDesktop/_internal/link")
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        bundle.writestr(link, target)

    link_path = root / "AutoClipDesktop" / "_internal" / "link"
    if target == "resource":
        assert extract(archive, root) == root.resolve() / "AutoClipDesktop"
        assert link_path.is_symlink()
        assert link_path.read_bytes() == b"resource"
    else:
        with pytest.raises(ValueError, match="Unsafe update archive symlink"):
            extract(archive, root)
        assert not link_path.is_symlink()
        assert (root / "outside").read_bytes() == b"outside"


def test_failed_relaunch_restores_previous_folder_and_restarts_it(tmp_path):
    install = tmp_path / "install"
    staged = tmp_path / "work" / "new"
    install.mkdir()
    staged.mkdir(parents=True)
    (install / "marker").write_text("old")
    (staged / "marker").write_text("new")
    launches = []
    class Process:
        def poll(self):
            return 1
    def start(folder, args, log):
        launches.append((folder.joinpath("marker").read_text(), args))
        return Process()
    result = tmp_path / "result.json"
    assert not autoclip_updater.replace({"install": install, "staged": staged, "result": result, "args": ["--phone"],
                                         "port": 8770, "version": "1.1.10"}, start=start, healthy=lambda *_: False)
    assert launches == [("new", ["--phone"]), ("old", ["--phone"])]
    assert (install / "marker").read_text() == "old"
    assert "previous version was restored" in json.loads(result.read_text())["message"]


def build_fixture(destination, version, feed_url):
    internal = destination / "_internal"
    shutil.copytree(DESKTOP / "engine", internal / "engine", ignore=shutil.ignore_patterns("__pycache__", "data"))
    (internal / "engine" / "version.py").write_text(f'VERSION = "{version}"\n', encoding="utf-8")
    shutil.copy2(DESKTOP / "autoclip_desktop.py", internal)
    shutil.copy2(DESKTOP / "autoclip_updater.py", internal)
    (internal / "fixture.py").write_text(
        "import os, sys\n"
        "from pathlib import Path\n"
        "from autoclip_desktop import main\n"
        "with open(os.environ['AUTOCLIP_FIXTURE_PIDS'], 'a') as output:\n"
        "    output.write(str(os.getpid()) + '\\n')\n"
        f"main(install=Path(__file__).resolve().parents[1], manifest_url={feed_url!r})\n",
        encoding="utf-8",
    )
    python = shlex.quote(sys.executable)
    for name, entry in (("AutoClipDesktop", "_internal/fixture.py"), ("AutoClipUpdater", None)):
        script = destination / name
        source = f'"$root/{entry}"' if entry else shlex.quote(str(DESKTOP / "autoclip_updater.py"))
        script.write_text(f'#!/bin/sh\nroot=$(dirname "$0")\nexec {python} {source} "$@"\n', encoding="utf-8")
        script.chmod(0o755)


@pytest.mark.skipif(sys.platform != "linux" or platform.machine() not in ("x86_64", "amd64"), reason="Linux x64 update fixture")
def test_linux_desktop_updates_and_restarts_with_external_data_intact(tmp_path):
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        pytest.skip("Desktop launcher requires FFmpeg and FFprobe")
    feed_dir = tmp_path / "feed"
    feed_dir.mkdir()
    feed = ThreadingHTTPServer(("127.0.0.1", 0), partial(SimpleHTTPRequestHandler, directory=feed_dir))
    address = f"http://127.0.0.1:{feed.server_port}/latest.json"
    install = tmp_path / "old" / "AutoClipDesktop"
    staged = tmp_path / "new" / "AutoClipDesktop"
    build_fixture(install, "1.1.2", address)
    build_fixture(staged, "1.1.10", address)
    asset = feed_dir / ASSETS["linux-x64"]
    with tarfile.open(asset, "w:gz") as tar:
        tar.add(staged, arcname="AutoClipDesktop")
    info = manifest()
    info["assets"]["linux-x64"]["sha256"] = hashlib.sha256(asset.read_bytes()).hexdigest()
    (feed_dir / "latest.json").write_text(json.dumps(info))
    threading.Thread(target=feed.serve_forever, daemon=True).start()
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    data = tmp_path / "user-data"
    data.mkdir()
    (data / "saved-clip.mp4").write_bytes(b"keep me")
    pids = tmp_path / "pids"
    env = dict(os.environ, AUTOCLIP_NO_BROWSER="1", AUTOCLIP_PORT=str(port),
               NEONCLIPPING_LAN="0", NEONCLIPPING_PORT=str(port), NEONCLIPPING_DATA_DIR=str(data),
               XDG_DATA_HOME=str(tmp_path / "settings"), AUTOCLIP_FIXTURE_PIDS=str(pids))
    with (tmp_path / "old.log").open("wb") as log:
        old = subprocess.Popen([str(install / "AutoClipDesktop")], env=env, stdout=log, stderr=log, start_new_session=True)

    def await_json(path, predicate):
        deadline = time.monotonic() + 40
        while time.monotonic() < deadline:
            try:
                with urlopen(url + path, timeout=2) as response:
                    value = json.load(response)
                if predicate(value):
                    return value
            except (OSError, ValueError):
                pass
            time.sleep(.1)
        pytest.fail(f"{path} did not reach expected state; original launcher log:\n{(tmp_path / 'old.log').read_text()}")

    try:
        assert await_json("/ping", lambda ping: ping["version"] == "1.1.2")["desktop"] == "autoclip"
        assert await_json("/api/update", lambda status: status["phase"] == "available")["latest"] == "1.1.10"
        with pytest.raises(HTTPError) as missing_origin:
            urlopen(Request(url + "/api/update", method="POST"), timeout=5)
        assert missing_origin.value.code == 403
        with urlopen(Request(url + "/api/update", method="POST", headers={"Origin": url}), timeout=5) as response:
            assert response.status == 202
        assert old.wait(timeout=30) == 0
        assert await_json("/ping", lambda ping: ping["version"] == "1.1.10")["desktop"] == "autoclip"
        result = await_json("/api/update", lambda status: status["result"] is not None)
        assert result["result"]["ok"]
        assert (data / "saved-clip.mp4").read_bytes() == b"keep me"
        assert '1.1.10' in (install / "_internal" / "engine" / "version.py").read_text()
        assert len(set(pids.read_text().splitlines())) == 2
        print("Linux update: old v1.1.2 exited, new v1.1.10 answered /ping, and user data survived")
    finally:
        if old.poll() is None:
            old.terminate()
            old.wait(timeout=10)
        if pids.exists():
            for pid in {int(line) for line in pids.read_text().splitlines()} - {old.pid}:
                try:
                    os.kill(pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
        feed.shutdown()
        feed.server_close()
