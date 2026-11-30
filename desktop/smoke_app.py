"""Verify that a desktop launcher starts and serves the local UI."""
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.error import URLError
from urllib.request import Request, urlopen


def smoke(command):
    base = "http://127.0.0.1:8799"

    def get(path, headers=None):
        with urlopen(Request(base + path, headers=headers or {}), timeout=3) as response:
            return response.read()

    with tempfile.TemporaryDirectory() as directory:
        env = dict(os.environ, AUTOCLIP_NO_BROWSER="1", AUTOCLIP_PORT="8799",
                   NEONCLIPPING_DATA_DIR=directory)
        app = subprocess.Popen(command, env=env)
        try:
            deadline = time.monotonic() + 180
            while time.monotonic() < deadline:
                if app.poll() is not None:
                    raise RuntimeError(f"Desktop launcher exited with {app.returncode}")
                try:
                    ping = json.loads(get("/ping", {"Origin": "https://winplaybox.github.io"}))
                    if ping["desktop"] == "autoclip":
                        expected = os.environ.get("EXPECTED_AUTOCLIP_VERSION")
                        if expected and ping["version"] != expected:
                            raise RuntimeError(f"Expected version {expected}, got {ping['version']}")
                        break
                except (URLError, TimeoutError):
                    pass
                time.sleep(2)
            else:
                raise RuntimeError("Desktop app never answered /ping")
            if b"AutoClip" not in get("/"):
                raise RuntimeError("UI not served")
            if json.loads(get("/api/ai"))["configured"] is not False:
                raise RuntimeError("AI settings endpoint failed")
            print("Desktop smoke passed: /ping, UI, /api/ai")
        finally:
            app.terminate()
            app.wait(timeout=10)


if __name__ == "__main__":
    exe = Path(sys.argv[1]).resolve()
    if sys.platform == "win32":
        exe = exe.with_suffix(".exe")
    smoke([str(exe)])
