"""Public, read-only Modal web view of the training monitor.

Serves modal-monitor.html and the latest snapshot that training/modal_monitor.py pushes to the trojenv-dashboard
Dict. Only progress, timing and cost numbers leave the cluster; nothing under runs/ is served.
Deploy: modal deploy training/modal_dashboard.py
"""

from __future__ import annotations

from pathlib import Path

import modal

PAGE = Path(__file__).resolve().parents[1] / "modal-monitor.html"

app = modal.App("trojenv-dashboard")
snapshot = modal.Dict.from_name("trojenv-dashboard", create_if_missing=True)
image = (
    modal.Image.debian_slim(python_version="3.12")
    .pip_install("fastapi[standard]")
    .add_local_file(PAGE, "/root/modal-monitor.html")
)


@app.function(image=image, max_containers=1, scaledown_window=300)
@modal.concurrent(max_inputs=100)
@modal.asgi_app()
def web():
    from fastapi import FastAPI  # noqa: PLC0415 - installed only in the web image
    from fastapi.responses import HTMLResponse, JSONResponse  # noqa: PLC0415

    api = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    page = Path("/root/modal-monitor.html").read_text(encoding="utf-8")

    @api.get("/", response_class=HTMLResponse)
    def index() -> str:
        return page

    @api.get("/data")
    def data() -> JSONResponse:
        value = snapshot.get("snapshot")
        if value is None:
            return JSONResponse({"error": "collector has not pushed a snapshot yet"}, status_code=503)
        return JSONResponse(value, headers={"Cache-Control": "no-store"})

    return api
