from fastapi import FastAPI
from fastapi.testclient import TestClient
from fastapi.responses import JSONResponse

import product_feedback


def test_feedback_assets_and_local_submission(monkeypatch):
    app = FastAPI()
    product_feedback.attach_product_feedback(app)
    calls = []

    def forward(body):
        calls.append(body)
        return JSONResponse({"url": "https://github.com/winplaybox-YT/AutoClip-AI/issues/42"}, status_code=201)

    monkeypatch.setattr(product_feedback, "forward_feedback", forward)
    local = "http://127.0.0.1:8770"
    with TestClient(app, base_url=local) as client:
        assert client.get("/feedback-assets/feedback.js").status_code == 200
        assert client.get("/feedback-assets/feedback.css").status_code == 200
        assert client.get("/feedback-assets/app.py").status_code == 404
        assert client.post("/product-feedback", json={}, headers={"Origin": "https://example.org"}).status_code == 403
        assert client.post("/product-feedback", json={"text": "x" * 65536},
                           headers={"Origin": local}).status_code == 413
        response = client.post("/product-feedback", json={"type": "bug"}, headers={"Origin": local})
        assert response.status_code == 201
        assert response.json()["url"].endswith("/issues/42")
        assert calls == [b'{"type":"bug"}']
