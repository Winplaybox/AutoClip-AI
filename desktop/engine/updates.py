"""Fetch and stage an update without modifying the running installation."""
import hashlib
import ipaddress
import json
import os
import platform
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import zipfile
from pathlib import Path, PurePosixPath
from urllib.parse import urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, build_opener

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse

from version import VERSION

MANIFEST_URL = "https://github.com/winplaybox-YT/AutoClip-AI/releases/download/desktop-latest/latest.json"
ASSETS = {target: "AutoClipDesktop-" + target + suffix for target, suffix in (
    ("win64", ".zip"), ("mac-arm64", ".zip"), ("mac-x64", ".zip"), ("linux-x64", ".tar.gz"),
)}
MAX_ARCHIVE = 2 * 1024 ** 3
CHECK_INTERVAL = 4 * 60 * 60
EXE = "AutoClipDesktop.exe" if sys.platform == "win32" else "AutoClipDesktop"
HELPER = "AutoClipUpdater.exe" if sys.platform == "win32" else "AutoClipUpdater"


def version_parts(value):
    if not isinstance(value, str) or not re.fullmatch(r"(?:0|[1-9][0-9]{0,8})(?:\.(?:0|[1-9][0-9]{0,8})){2}", value):
        raise ValueError("Invalid release version.")
    return tuple(map(int, value.split(".")))


def asset_target():
    arch = {"x86_64": "x64", "amd64": "x64", "aarch64": "arm64", "arm64": "arm64"}.get(platform.machine().lower())
    return {
        ("win32", "x64"): "win64", ("linux", "x64"): "linux-x64",
        ("darwin", "x64"): "mac-x64", ("darwin", "arm64"): "mac-arm64",
    }.get((sys.platform, arch))


def parse_manifest(value):
    if not isinstance(value, dict) or not isinstance(value.get("assets"), dict):
        raise ValueError("Invalid update manifest.")
    version_parts(value.get("version"))
    if set(value["assets"]) != set(ASSETS):
        raise ValueError("Incomplete update manifest.")
    for target, asset in value["assets"].items():
        if (not isinstance(asset, dict) or asset.get("name") != ASSETS[target]
                or not isinstance(asset.get("sha256"), str) or not re.fullmatch(r"[0-9a-f]{64}", asset["sha256"])):
            raise ValueError("Invalid update asset.")
    return value


class SecureRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if urlsplit(newurl).scheme != "https":
            raise ValueError("The release redirected to an insecure URL.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def read_manifest(open_url, url):
    with open_url(url, timeout=10) as response:
        raw = response.read(65537)
    if len(raw) > 65536:
        raise ValueError("Update manifest is too large.")
    return parse_manifest(json.loads(raw))


def download(open_url, url, destination, checksum, progress):
    digest = hashlib.sha256()
    size = 0
    deadline = time.monotonic() + 1800
    with open_url(url, timeout=30) as response, destination.open("xb") as file:
        total = int(response.headers.get("Content-Length") or 0)
        if not 0 <= total <= MAX_ARCHIVE:
            raise ValueError("Update archive is too large.")
        for chunk in iter(lambda: response.read(1024 * 1024), b""):
            size += len(chunk)
            if size > MAX_ARCHIVE or time.monotonic() > deadline:
                raise ValueError("Update download exceeded its size or time limit.")
            file.write(chunk)
            digest.update(chunk)
            progress(size, total)
    if digest.hexdigest() != checksum:
        raise ValueError("Update checksum did not match. Nothing was installed.")


def archive_path(root, name):
    parts = name.rstrip("/").split("/")
    if (parts[0] != "AutoClipDesktop" or any(p in ("", ".", "..") or ":" in p or "\\" in p for p in parts)):
        raise ValueError("Invalid path in update archive.")
    if sys.platform == "win32" and any(
        p.endswith((".", " ")) or re.fullmatch(r"CON|PRN|AUX|NUL|COM[0-9¹²³]|LPT[0-9¹²³]", p.split(".")[0], re.I)
        for p in parts
    ):
        raise ValueError("Invalid Windows path in update archive.")
    return root.joinpath(*parts)


def extract(archive, root):
    root = root.resolve()
    install = root / "AutoClipDesktop"
    links = []
    def entry(name, mode, directory, open_entry, link=None):
        path = archive_path(root, name)
        if directory:
            path.mkdir(parents=True, exist_ok=True)
        elif link is not None:
            raw = PurePosixPath(link)
            if raw.is_absolute() or "\\" in link or ":" in link or not (path.parent / link).resolve().is_relative_to(install):
                raise ValueError("Unsafe update archive symlink.")
            links.append((path, link))
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            with open_entry() as src, path.open("xb") as dst:
                shutil.copyfileobj(src, dst)
            if mode and sys.platform != "win32":
                path.chmod(mode & 0o777)

    if archive.name.endswith(".zip"):
        with zipfile.ZipFile(archive) as z:
            for item in z.infolist():
                mode = item.external_attr >> 16
                link = z.read(item).decode("utf-8") if stat.S_ISLNK(mode) else None
                entry(item.filename, mode, item.is_dir(), lambda: z.open(item), link)
    else:
        with tarfile.open(archive, "r:gz") as tar:
            for item in tar:
                if not (item.isfile() or item.isdir() or item.issym()):
                    raise ValueError("Unsupported entry in update archive.")
                entry(item.name, item.mode, item.isdir(), lambda: tar.extractfile(item), item.linkname if item.issym() else None)
    for path, link in links:
        if path.parent.resolve() != path.parent:
            raise ValueError("Update symlink has a symlink parent.")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.symlink_to(link)
    for path, _ in links:
        if not path.resolve().is_relative_to(install):
            raise ValueError("Update archive symlink escapes the application folder.")
    for file in (install / EXE, install / HELPER):
        if file.is_symlink() or not file.is_file() or not os.access(file, os.X_OK):
            raise ValueError("Update archive is missing the launcher or updater.")
    if not (install / "_internal").is_dir():
        raise ValueError("Update archive is missing the application files.")
    return install


def process_env():
    env = {k: v for k, v in os.environ.items() if not k.startswith("_PYI_")}
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    if getattr(sys, "frozen", False) and sys.platform.startswith("linux"):
        old = env.pop("LD_LIBRARY_PATH_ORIG", None)
        if old is None:
            env.pop("LD_LIBRARY_PATH", None)
        else:
            env["LD_LIBRARY_PATH"] = old
    return env


class UpdateManager:
    def __init__(self, install, data, port, args, shutdown, busy, *, manifest_url=MANIFEST_URL, open_url=None):
        self.install = install
        self.data = data
        self.port = port
        self.args = args
        self.shutdown = shutdown
        self.busy = busy
        self.url = manifest_url
        self.open_url = open_url or build_opener(SecureRedirect()).open
        self.target = asset_target()
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.manifest = None
        self.phase = "checking"
        self.message = ""
        self.progress = None
        self.result = data / "update-result.json"
        self.handoff = None

    def start(self):
        threading.Thread(target=self.check_loop, daemon=True, name="update-check").start()

    def check_loop(self):
        while not self.stop.is_set():
            try:
                manifest = read_manifest(self.open_url, self.url)
                with self.lock:
                    if self.phase not in ("downloading", "installing", "restarting"):
                        self.manifest = manifest if version_parts(manifest["version"]) > version_parts(VERSION) else None
                        self.phase = "available" if self.manifest else "current"
            except (OSError, ValueError) as error:
                print(f"Update check failed: {error}", flush=True)
            self.stop.wait(CHECK_INTERVAL)

    def snapshot(self):
        with self.lock:
            result = None
            try:
                result = json.loads(self.result.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                pass
            return {"version": VERSION, "latest": self.manifest and self.manifest["version"], "phase": self.phase,
                    "message": self.message, "progress": self.progress, "result": result,
                    "can_install": bool(self.install and self.target)}

    def start_update(self):
        with self.lock:
            if not self.install or not self.target or not self.manifest:
                raise ValueError("No automatic update is available for this installation.")
            if self.phase in ("downloading", "installing", "restarting"):
                raise ValueError("An update is already in progress.")
            if self.busy():
                raise ValueError("Finish your active jobs or stop Live before restarting to update.")
            self.result.unlink(missing_ok=True)
            self.phase, self.message, self.progress = "downloading", "", None
            threading.Thread(target=self.stage, args=(self.manifest,), daemon=True, name="update-download").start()

    def stage(self, manifest):
        work = None
        def progress(size, total):
            with self.lock:
                self.progress = min(100, int(size * 100 / total)) if total else None
        try:
            work = Path(tempfile.mkdtemp(prefix=".autoclip-update-", dir=self.install.parent))
            asset = manifest["assets"][self.target]
            archive = work / asset["name"]
            download(self.open_url, urljoin(self.url, asset["name"]), archive, asset["sha256"], progress)
            with self.lock:
                self.phase = "installing"
            staging = extract(archive, work)
            archive.unlink()
            if self.busy():
                raise ValueError("Finish your active jobs or stop Live, then retry.")
            helper = work / HELPER
            shutil.copy2(self.install / HELPER, helper)
            config = work / "update.json"
            config.write_text(json.dumps({"install": str(self.install), "staged": str(staging), "port": self.port,
                                          "args": self.args, "result": str(self.result), "version": manifest["version"]}),
                              encoding="utf-8")
            flags = {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {"start_new_session": True}
            with (self.data / "updater.log").open("ab") as log:
                self.handoff = subprocess.Popen([str(helper), str(config)], cwd=self.install.parent, env=process_env(),
                                                stdin=subprocess.PIPE, stdout=log, stderr=log, **flags)
            with self.lock:
                self.phase = "restarting"
            self.shutdown()
        except (OSError, ValueError, RuntimeError, tarfile.TarError, zipfile.BadZipFile) as error:
            if work:
                shutil.rmtree(work, ignore_errors=True)
            with self.lock:
                self.phase, self.message = "error", str(error)


def attach(app, updater):
    def require_local(request):
        peer = request.client and request.client.host
        if (not peer or not ipaddress.ip_address(peer).is_loopback or
                request.url.hostname not in ("127.0.0.1", "localhost", "::1")):
            raise HTTPException(403, "Updates can only be managed on this computer.")

    @app.get("/api/update")
    def update_status(request: Request):
        require_local(request)
        return JSONResponse(updater.snapshot(), headers={"Cache-Control": "no-store"})

    @app.post("/api/update")
    def restart_to_update(request: Request):
        require_local(request)
        if request.headers.get("origin") != f"{request.url.scheme}://{request.url.netloc}":
            raise HTTPException(403, "Updates must be started from the local AutoClip page.")
        try:
            updater.start_update()
        except (OSError, ValueError) as error:
            raise HTTPException(409, str(error)) from error
        return JSONResponse({"started": True}, status_code=202)
