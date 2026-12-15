"""ASGI UI server serving the built React + Vite app and proxying `/api/*` to FastAPI."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
from urllib.parse import urlparse

import httpx
from fastapi import FastAPI, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

API_BASE_URL = os.getenv("API_BASE_URL", "http://127.0.0.1:8001").rstrip("/")
WEB_DIR = Path(__file__).resolve().parent / "web"
REACT_DIST_DIR = Path(__file__).resolve().parents[3] / "frontend" / "dist"

app = FastAPI(title="Research Commons for XYZ University UI", docs_url=None, redoc_url=None)


@app.middleware("http")
async def _no_cache_static(request: Request, call_next) -> Response:
    response = await call_next(request)
    if request.url.path.startswith("/static/") or request.url.path.startswith("/assets/"):
        response.headers["Cache-Control"] = "no-store, max-age=0"
    return response


@app.api_route("/api/{path:path}", methods=["GET", "POST", "DELETE", "PUT", "PATCH"])
async def proxy_api(path: str, request: Request) -> Response:
    """Forward `/api/*` requests from the browser to the FastAPI backend."""
    target_url = f"{API_BASE_URL}/{path}"
    body = await request.body()
    forward_headers = {
        k: v
        for k, v in request.headers.items()
        if k.lower() not in {"host", "content-length", "connection"}
    }
    try:
        async with httpx.AsyncClient(timeout=360.0) as client:
            upstream = await client.request(
                method=request.method,
                url=target_url,
                params=request.query_params,
                content=body,
                headers=forward_headers,
            )
    except httpx.TimeoutException:
        return JSONResponse(
            status_code=504,
            content={"detail": "The AI backend took too long to respond. Please try again."},
        )
    except httpx.RequestError as exc:
        return JSONResponse(
            status_code=502,
            content={"detail": f"Backend API is unreachable: {exc}"},
        )
    resp_headers = {
        k: v
        for k, v in upstream.headers.items()
        if k.lower() not in {"content-length", "transfer-encoding", "connection", "content-encoding"}
    }
    return Response(
        content=upstream.content,
        status_code=upstream.status_code,
        headers=resp_headers,
        media_type=upstream.headers.get("content-type"),
    )


if (REACT_DIST_DIR / "assets").is_dir():
    app.mount("/assets", StaticFiles(directory=REACT_DIST_DIR / "assets"), name="assets")

app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")


@app.get("/favicon.png")
async def favicon() -> FileResponse:
    """Serve the XYZ University seal favicon."""
    dist_fav = REACT_DIST_DIR / "favicon.png"
    target = dist_fav if dist_fav.is_file() else (WEB_DIR / "favicon.png")
    return FileResponse(target, media_type="image/png", headers={"Cache-Control": "no-store"})


@app.websocket("/api/ws/{path:path}")
async def proxy_websocket(path: str, websocket: WebSocket) -> None:
    """Proxy `/api/ws/*` WebSocket connections from browser UI to FastAPI backend."""
    import websockets

    parsed = urlparse(API_BASE_URL)
    ws_scheme = "wss" if parsed.scheme == "https" else "ws"
    query_str = f"?{websocket.url.query}" if websocket.url.query else ""
    target_ws = f"{ws_scheme}://{parsed.netloc}/ws/{path}{query_str}"

    await websocket.accept()
    try:
        async with websockets.connect(target_ws) as upstream:
            async def _client_to_upstream() -> None:
                try:
                    while True:
                        msg = await websocket.receive_text()
                        await upstream.send(msg)
                except WebSocketDisconnect:
                    await upstream.close()

            async def _upstream_to_client() -> None:
                try:
                    async for msg in upstream:
                        if isinstance(msg, bytes):
                            await websocket.send_bytes(msg)
                        else:
                            await websocket.send_text(msg)
                except Exception:
                    pass

            done, pending = await asyncio.wait(
                [asyncio.create_task(_client_to_upstream()), asyncio.create_task(_upstream_to_client())],
                return_when=asyncio.FIRST_COMPLETED,
            )
            for t in pending:
                t.cancel()
    except Exception:
        try:
            await websocket.close(code=1011)
        except Exception:
            pass


@app.get("/")
@app.get("/home")
@app.get("/login")
@app.get("/feed")
@app.get("/search")
@app.get("/researchers")
@app.get("/friends")
@app.get("/messages")
@app.get("/groups")
@app.get("/library")
@app.get("/trends")
@app.get("/analytics")
@app.get("/assistant")
@app.get("/settings")
@app.get("/profile")
@app.get("/profile/{user_id}")
async def index() -> FileResponse:
    """Serve the built React SPA when present, falling back to legacy static shell."""
    dist_index = REACT_DIST_DIR / "index.html"
    entry = dist_index if dist_index.is_file() else (WEB_DIR / "index.html")
    return FileResponse(entry, headers={"Cache-Control": "no-store"})


@app.get("/{full_path:path}")
async def spa_fallback(full_path: str) -> Response:
    """Fallback unknown non-API frontend paths to the built React SPA shell."""
    if full_path.startswith(("api/", "static/", "assets/")):
        return JSONResponse(status_code=404, content={"detail": "Not found"})
    dist_index = REACT_DIST_DIR / "index.html"
    entry = dist_index if dist_index.is_file() else (WEB_DIR / "index.html")
    return FileResponse(entry, headers={"Cache-Control": "no-store"})
