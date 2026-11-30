"""Run from outside the install folder after the Desktop process exits."""
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from urllib.request import ProxyHandler, build_opener


def rename(source, target):
    deadline = time.monotonic() + 10
    while True:
        try:
            source.rename(target)
            return
        except PermissionError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(.25)


def launch(install, args, log):
    win = sys.platform == "win32"
    exe = install / ("AutoClipDesktop.exe" if win else "AutoClipDesktop")
    env = {k: v for k, v in os.environ.items() if not k.startswith("_PYI_")}
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    if getattr(sys, "frozen", False) and sys.platform.startswith("linux"):
        old = env.pop("LD_LIBRARY_PATH_ORIG", None)
        if old is None:
            env.pop("LD_LIBRARY_PATH", None)
        else:
            env["LD_LIBRARY_PATH"] = old
    if win:
        return subprocess.Popen([str(exe), *args], cwd=install.parent, env=env, creationflags=subprocess.CREATE_NEW_CONSOLE)
    with log.open("ab") as output:
        return subprocess.Popen([str(exe), *args], cwd=install.parent, env=env, stdin=subprocess.DEVNULL,
                                stdout=output, stderr=output, start_new_session=True)


def ready(process, port, version, timeout=90):
    opener = build_opener(ProxyHandler({}))
    deadline = time.monotonic() + timeout
    while process.poll() is None and time.monotonic() < deadline:
        try:
            with opener.open(f"http://127.0.0.1:{port}/ping", timeout=1) as response:
                ping = json.load(response)
            if ping.get("desktop") == "autoclip" and ping.get("version") == version:
                return True
        except (OSError, ValueError):
            pass
        time.sleep(.25)
    return False


def terminate(process):
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=10)


def replace(config, *, start=launch, healthy=ready):
    install, staged, result = map(Path, (config["install"], config["staged"], config["result"]))
    work = staged.parent
    backup = work / "previous"
    rejected = work / "rejected"
    log = result.parent / "desktop-restart.log"
    args = config["args"]
    process = None
    saved, swapped = False, False
    report = {"ok": True, "message": f"AutoClip updated to v{config['version']}."}
    try:
        rename(install, backup)
        saved = True
        rename(staged, install)
        swapped = True
        process = start(install, args, log)
        if not healthy(process, config["port"], config["version"]):
            raise RuntimeError("the new app did not answer its version check")
    except (OSError, RuntimeError) as error:
        print(f"Update failed: {error}", flush=True)
        try:
            if process is not None:
                terminate(process)
            if swapped:
                rename(install, rejected)
            if saved:
                rename(backup, install)
            report = {"ok": False, "message": "The update failed. Your previous version was restored."}
            start(install, args, log)
        except (OSError, subprocess.TimeoutExpired) as restore_error:
            report = {"ok": False, "message": f"Update recovery needs attention. See updater.log; recovery files: {work}"}
            print(f"Recovery failed: {restore_error}", flush=True)
    temporary = result.with_suffix(".tmp")
    temporary.write_text(json.dumps(report), encoding="utf-8")
    temporary.replace(result)
    if not backup.exists() or report["ok"]:
        shutil.rmtree(work, ignore_errors=True)
    return report["ok"]


if __name__ == "__main__":
    config = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    sys.stdin.buffer.read()
    raise SystemExit(not replace(config))
