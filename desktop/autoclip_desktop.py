"""AutoClip Desktop launcher: runs the full clip engine on THIS PC (no upload, no limits) and opens it in the browser."""
import os, platform, shutil, socket, sys, threading, time, webbrowser
from pathlib import Path

FFMPEG_URL = "https://github.com/yt-dlp/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-win64-gpl.zip"
UNIX_FFMPEG_URL = "https://github.com/eugeneware/ffmpeg-static/releases/download/b6.1.1"
PORT = int(os.environ.get("AUTOCLIP_PORT", "8770"))


def base_dir() -> Path:
    if sys.platform == "win32":
        root = os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local"
    elif sys.platform == "darwin":
        root = Path.home() / "Library" / "Application Support"
    else:
        root = os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share"
    d = Path(root) / "AutoClipDesktop"
    d.mkdir(parents=True, exist_ok=True)
    return d


def download_ffmpeg(destination: Path, names: tuple[str, str]) -> None:
    import tempfile, urllib.request, zipfile

    arch = {"x86_64": "x64", "amd64": "x64", "arm64": "arm64", "aarch64": "arm64"}.get(platform.machine().lower())
    with tempfile.TemporaryDirectory(dir=destination) as directory:
        staged = Path(directory)
        if sys.platform == "win32" and arch == "x64":
            archive = staged / "ffmpeg.zip"
            urllib.request.urlretrieve(FFMPEG_URL, archive)
            with zipfile.ZipFile(archive) as z:
                for name in names:
                    member = next(n for n in z.namelist() if n.endswith("/bin/" + name))
                    with z.open(member) as source, (staged / name).open("wb") as target:
                        shutil.copyfileobj(source, target)
        elif sys.platform in ("darwin", "linux") and arch:
            for name in names:
                urllib.request.urlretrieve(f"{UNIX_FFMPEG_URL}/{name}-{sys.platform}-{arch}", staged / name)
                (staged / name).chmod(0o755)
        else:
            raise ValueError("No FFmpeg download is available for this platform.")
        for name in names:
            (staged / name).replace(destination / name)


def ensure_ffmpeg(d: Path) -> None:
    suffix = ".exe" if sys.platform == "win32" else ""
    names = ("ffmpeg" + suffix, "ffprobe" + suffix)

    def use_pair(directory):
        if all(shutil.which(str(directory / name)) for name in names):
            os.environ["PATH"] = str(directory) + os.pathsep + os.environ.get("PATH", "")
            return True
        return False

    bundled = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent)) / "ffmpeg"
    if use_pair(bundled) or use_pair(d) or all(shutil.which(name) for name in names):
        return
    print("First run: downloading FFmpeg and FFprobe (one time)...", flush=True)
    try:
        download_ffmpeg(d, names)
        if use_pair(d):
            return
    except Exception as error:
        print(f"Could not download FFmpeg: {error}", flush=True)
    print("Install FFmpeg with libass and FFprobe on PATH, then start AutoClip again.", flush=True)
    sys.exit(2)


def port_open(p: int) -> bool:
    with socket.socket() as s:
        s.settimeout(0.3)
        return s.connect_ex(("127.0.0.1", p)) == 0


def main(*, install=None, manifest_url=None) -> None:
    if "--phone" in sys.argv:  # control AutoClip from a phone on the same Wi-Fi (PIN protected)
        os.environ["NEONCLIPPING_LAN"] = "1"
    d = base_dir().resolve()
    os.environ.setdefault("NEONCLIPPING_DATA_DIR", str(d / "data"))
    os.environ.setdefault("NEONCLIPPING_PORT", str(PORT))
    here = Path(getattr(sys, "_MEIPASS", Path(__file__).parent / "engine"))
    sys.path.insert(0, str(here))
    url = f"http://127.0.0.1:{PORT}"
    if port_open(PORT):
        print("AutoClip is already running. Opening it...", flush=True)
        if os.environ.get("AUTOCLIP_NO_BROWSER") != "1":
            webbrowser.open(url)
        return
    ensure_ffmpeg(d)
    print(f"AutoClip Desktop is starting at {url}  (close this window to stop)", flush=True)
    if os.environ.get("AUTOCLIP_NO_BROWSER") != "1":
        threading.Thread(target=lambda: (time.sleep(2.5), webbrowser.open(url)), daemon=True).start()
    import uvicorn
    import app as engine  # noqa: E402  (engine/app.py)
    os.environ["NEONCLIPPING_DATA_DIR"] = str(engine.DATA)
    from updates import EXE, HELPER, MANIFEST_URL, UpdateManager, attach
    server = uvicorn.Server(uvicorn.Config(
        engine.app, host="0.0.0.0" if os.environ.get("NEONCLIPPING_LAN") == "1" else "127.0.0.1",
        port=PORT, log_level="warning",
    ))
    if install is None and getattr(sys, "frozen", False):
        exe = Path(sys.executable).resolve()
        if exe.name == EXE and (exe.parent / HELPER).is_file() and here.resolve() == exe.parent / "_internal":
            install = exe.parent
    if install and (d.resolve().is_relative_to(install) or engine.DATA.is_relative_to(install)):
        install = None
    def busy():
        active = ("running", "starting", "recording")
        return (any(row.get("status") in active for row in engine.state.copy().values()) or
                any(session.state.get("status") in active for session in engine.LIVE.copy().values()))
    if install and Path.cwd().resolve().is_relative_to(install):
        os.chdir(d)
    updater = UpdateManager(install, d, PORT, sys.argv[1:], lambda: setattr(server, "should_exit", True),
                            busy, manifest_url=manifest_url or MANIFEST_URL)
    attach(engine.app, updater)
    updater.start()
    try:
        server.run()
    finally:
        updater.stop.set()


if __name__ == "__main__":
    main()
