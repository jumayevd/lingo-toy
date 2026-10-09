import asyncio
import json
import logging

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from . import audio, protocol
from .config import REPO_DIR, get_settings
from .engines import create_engine
from .session import DeviceSession
from .web import router as web_router

log = logging.getLogger("toy_server")

app = FastAPI(title="Toy voice server")
app.include_router(web_router)
# The Android app (Capacitor) serves its screens from https://localhost and calls this API.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["https://localhost", "http://localhost", "capacitor://localhost"],
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type", "X-Access-Code"],
    max_age=86400,
)

WEB_DIR = REPO_DIR / "web"

HELLO_TIMEOUT_S = 10


@app.get("/health")
async def health() -> dict:
    s = get_settings()
    return {"ok": True, "engine": s.engine, "protocol": protocol.PROTOCOL_VERSION}


@app.websocket("/ws")
async def device_socket(ws: WebSocket) -> None:
    settings = get_settings()
    await ws.accept()

    try:
        hello = json.loads(await asyncio.wait_for(ws.receive_text(), HELLO_TIMEOUT_S))
    except Exception:
        await ws.close(code=1002, reason="expected hello")
        return
    if hello.get("type") != protocol.HELLO:
        await ws.close(code=1002, reason="expected hello")
        return

    tokens = settings.allowed_tokens
    if tokens and hello.get("token") not in tokens:
        await ws.close(code=1008, reason="unauthorised")
        return

    input_rate = int(hello.get("input_rate", audio.INPUT_RATE))
    output_rate = int(hello.get("output_rate", audio.OUTPUT_RATE))
    session = DeviceSession(ws, str(hello.get("device_id", "unknown")), input_rate, output_rate)
    session.start()

    try:
        engine = create_engine(settings, session)
        await engine.start()
    except Exception as exc:
        log.exception("engine failed to start")
        await ws.send_json({"type": protocol.ERROR, "message": f"engine failed to start: {exc}"[:200]})
        await session.close()
        await ws.close(code=1011)
        return

    log.info("[%s] device %s connected (engine=%s)", session.session_id, session.device_id, engine.name)
    await session.send_json({
        "type": protocol.READY,
        "session_id": session.session_id,
        "engine": engine.name,
        "output_rate": output_rate,
    })

    try:
        while True:
            message = await ws.receive()
            if message["type"] == "websocket.disconnect":
                break
            if message.get("bytes") is not None:
                pcm = audio.resample(message["bytes"], input_rate, audio.INPUT_RATE)
                await engine.push_audio(pcm)
                continue
            data = json.loads(message.get("text") or "{}")
            kind = data.get("type")
            if kind == protocol.START:
                await engine.begin_turn()
            elif kind == protocol.STOP:
                await engine.end_turn()
            elif kind == protocol.PING:
                await session.send_json({"type": protocol.PONG})
    except WebSocketDisconnect:
        pass
    finally:
        log.info("[%s] device %s disconnected", session.session_id, session.device_id)
        await engine.close()
        await session.close()


# The web UI. Declared last so /api, /ws and /health take precedence (on Vercel these files are
# served from the CDN).
if WEB_DIR.is_dir():
    app.mount("/", StaticFiles(directory=WEB_DIR, html=True), name="web")
