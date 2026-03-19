import asyncio
import json
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.staticfiles import StaticFiles
from fastapi.responses import HTMLResponse
from pydantic import BaseModel
from agent import agent

app = FastAPI(title="Browser RPA")
app.mount("/static", StaticFiles(directory="static"), name="static")

active_connections: list[WebSocket] = []


async def broadcast(message: dict):
    data = json.dumps(message, ensure_ascii=False)
    for ws in list(active_connections):
        try:
            await ws.send_text(data)
        except Exception:
            if ws in active_connections:
                active_connections.remove(ws)


class StartRequest(BaseModel):
    objetivo: str


@app.get("/", response_class=HTMLResponse)
async def root():
    with open("static/index.html", encoding="utf-8") as f:
        return f.read()


@app.post("/start")
async def start(req: StartRequest):
    if agent.running:
        return {"ok": False, "message": "Agente já está rodando"}
    asyncio.create_task(agent.run(req.objetivo, broadcast))
    return {"ok": True}


@app.post("/stop")
async def stop():
    agent.stop()
    return {"ok": True}


@app.post("/pause")
async def pause():
    if agent.paused:
        agent.resume()
        return {"ok": True, "paused": False}
    else:
        agent.pause()
        return {"ok": True, "paused": True}


@app.get("/status")
async def status():
    return {"running": agent.running, "paused": agent.paused}


@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    await websocket.accept()
    active_connections.append(websocket)
    try:
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        if websocket in active_connections:
            active_connections.remove(websocket)
