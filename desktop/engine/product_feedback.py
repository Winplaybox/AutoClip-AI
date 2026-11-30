import json
import re
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from fastapi import HTTPException
from fastapi.responses import FileResponse, JSONResponse
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request as LocalRequest

ROOT = Path(__file__).resolve().parent
UPSTREAM = "https://api.winplaybox.in/api/autoclip/feedback"
MAX_BYTES = 64 * 1024


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def forward_feedback(body):
    request = Request(UPSTREAM, body, {"Content-Type": "application/json", "Origin": "http://127.0.0.1:8770"})
    try:
        response = build_opener(NoRedirect()).open(request, timeout=14)
    except HTTPError as error:
        response = error
    with response:
        return JSONResponse(json.loads(response.read(8192)), status_code=response.code,
                            headers={"Cache-Control": "no-store"})


def attach_product_feedback(app):
    @app.get("/feedback-assets/{name}")
    def feedback_asset(name: str):
        if name not in {"feedback.js", "feedback.css"}:
            raise HTTPException(404)
        bundled = ROOT / name
        return FileResponse(bundled if bundled.is_file() else ROOT.parent.parent / "web" / name)

    @app.post("/product-feedback")
    async def product_feedback(request: LocalRequest):
        origin = request.headers.get("origin", "")
        host = request.headers.get("host", "")
        if not re.fullmatch(r"(127\.0\.0\.1|localhost|\[::1\])(?::[0-9]+)?", host) or origin != f"{request.url.scheme}://{host}":
            raise HTTPException(403, "Submit feedback from the local AutoClip page.")
        if request.headers.get("content-type", "").split(";", 1)[0].lower() != "application/json":
            raise HTTPException(415, "Send feedback as JSON.")
        body = bytearray()
        async for chunk in request.stream():
            if len(body) + len(chunk) > MAX_BYTES:
                raise HTTPException(413, "Feedback is too large.")
            body.extend(chunk)
        try:
            return await run_in_threadpool(forward_feedback, bytes(body))
        except (OSError, URLError, ValueError):
            return JSONResponse({"error": "Could not confirm submission. Check GitHub issues before trying again."},
                                status_code=502, headers={"Cache-Control": "no-store"})
