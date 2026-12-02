"""Single-Origin Cloud Gateway for Render / Docker Deployment.

Runs the full dual-backend stack (MQTT Broker :1883, Owner Backend :8000,
Driver Backend :8002, ML Worker, and Highway Simulator) inside the container
while exposing a unified HTTP + WebSocket entrypoint on 0.0.0.0:$PORT.
"""

from __future__ import annotations

import asyncio
import os
import signal
import socket
import subprocess
import sys
import time
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import uvicorn
import websockets
from fastapi import FastAPI, Request, Response, WebSocket, WebSocketDisconnect

ROOT_DIR = Path(__file__).resolve().parent
OWNER_INTERNAL = "http://127.0.0.1:8000"
DRIVER_INTERNAL = "http://127.0.0.1:8002"
OWNER_WS_INTERNAL = "ws://127.0.0.1:8000/ws/owner"
DRIVER_WS_INTERNAL = "ws://127.0.0.1:8002/ws/driver"

_stack_proc: subprocess.Popen | None = None
_http_client: httpx.AsyncClient | None = None


def _port_open(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.3)
        return s.connect_ex((host, port)) == 0


@asynccontextmanager
async def lifespan(_app: FastAPI):
    global _stack_proc, _http_client
    _http_client = httpx.AsyncClient(timeout=20.0, follow_redirects=False)

    # Start full dual-backend + MQTT/ML stack if not already running locally
    if not (_port_open("127.0.0.1", 8000) and _port_open("127.0.0.1", 8002)):
        env = os.environ.copy()
        env["PYTHONPATH"] = str(ROOT_DIR)
        _stack_proc = subprocess.Popen([sys.executable, str(ROOT_DIR / "start_all.py"), "--reset-db"], env=env)
        for _ in range(60):
            if _port_open("127.0.0.1", 8000) and _port_open("127.0.0.1", 8002):
                break
            await asyncio.sleep(0.4)

    try:
        yield
    finally:
        if _http_client:
            await _http_client.aclose()
        if _stack_proc and _stack_proc.poll() is None:
            try:
                _stack_proc.send_signal(signal.SIGTERM)
                _stack_proc.wait(timeout=5)
            except Exception:
                _stack_proc.kill()


gateway = FastAPI(title="FleetGuard AI Cloud Gateway", lifespan=lifespan)


async def _relay_ws(client_ws: WebSocket, upstream_url: str) -> None:
    await client_ws.accept()
    try:
        async with websockets.connect(upstream_url) as upstream:
            async def c2u():
                try:
                    while True:
                        msg = await client_ws.receive_text()
                        await upstream.send(msg)
                except WebSocketDisconnect:
                    pass

            async def u2c():
                try:
                    async for msg in upstream:
                        await client_ws.send_text(str(msg))
                except Exception:
                    pass

            done, pending = await asyncio.wait(
                [asyncio.create_task(c2u()), asyncio.create_task(u2c())],
                return_when=asyncio.FIRST_COMPLETED,
            )
            for t in pending:
                t.cancel()
    except Exception:
        try:
            await client_ws.close()
        except Exception:
            pass


@gateway.websocket("/ws/owner")
async def proxy_owner_ws(ws: WebSocket) -> None:
    await _relay_ws(ws, OWNER_WS_INTERNAL)


@gateway.websocket("/ws/driver")
async def proxy_driver_ws(ws: WebSocket) -> None:
    await _relay_ws(ws, DRIVER_WS_INTERNAL)


@gateway.api_route("/{full_path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"])
async def proxy_http(full_path: str, request: Request) -> Response:
    assert _http_client is not None
    target_base = DRIVER_INTERNAL if full_path.startswith("api/driver") else OWNER_INTERNAL
    query = f"?{request.url.query}" if request.url.query else ""
    target_url = f"{target_base}/{full_path}{query}"

    fwd_headers = {
        k: v
        for k, v in request.headers.items()
        if k.lower() not in ("host", "content-length", "connection")
    }
    body = await request.body()
    resp = await _http_client.request(
        method=request.method,
        url=target_url,
        headers=fwd_headers,
        content=body,
    )
    excluded = {"content-encoding", "transfer-encoding", "content-length", "connection"}
    resp_headers = {k: v for k, v in resp.headers.items() if k.lower() not in excluded}
    return Response(content=resp.content, status_code=resp.status_code, headers=resp_headers)


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "10000"))
    uvicorn.run(gateway, host="0.0.0.0", port=port, log_level="info")
