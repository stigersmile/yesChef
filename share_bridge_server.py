import asyncio
import json
import os
from typing import Any, Dict, Set
from urllib.parse import parse_qs

import requests
import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse
from starlette.routing import Route, WebSocketRoute
from starlette.websockets import WebSocket, WebSocketDisconnect

import recipe_state
import youtube_server

# Active M5Stack CoreS3 WebSocket clients for instant push notifications
connected_m5_clients: Set[WebSocket] = set()


def _fetch_oembed_title(video_id: str) -> Dict[str, str]:
    """
    Fallback metadata lookup via YouTube oEmbed endpoint when YOUTUBE_API_KEY is not set.
    Does not require an API key.
    """
    url = f"https://www.youtube.com/oembed?url=https://www.youtube.com/watch?v={video_id}&format=json"
    try:
        resp = requests.get(url, timeout=4)
        if resp.status_code == 200:
            data = resp.json()
            return {
                "title": data.get("title", ""),
                "channel": data.get("author_name", ""),
            }
    except Exception:
        pass
    return {}


async def broadcast_to_m5(event_type: str, state: Dict[str, Any]) -> None:
    """Push real-time event payload to all connected M5Stack CoreS3 WebSocket clients."""
    if not connected_m5_clients:
        return
    payload = json.dumps(
        {
            "event": event_type,
            "status": state.get("status"),
            "video_id": state.get("video_id"),
            "url": state.get("url"),
            "title": state.get("title"),
            "channel": state.get("channel"),
            "prompt_message": state.get("prompt_message"),
            "updated_at": state.get("updated_at"),
        },
        ensure_ascii=False,
    )
    stale_clients = set()
    for ws in list(connected_m5_clients):
        try:
            await ws.send_text(payload)
        except Exception:
            stale_clients.add(ws)
    connected_m5_clients.difference_update(stale_clients)


async def _parse_incoming_share_request(request: Request) -> Dict[str, str]:
    """
    Support multiple mobile share formats:
    1. JSON body: {"url": "https://youtu.be/...", "title": "..."}
    2. Form data: url=https://youtu.be/...
    3. Plain text body from iOS Shortcuts / Android Share Sheet (e.g. "看這部食譜 https://youtu.be/xxx")
    4. Query parameters: /api/share?url=https://youtu.be/...
    """
    url_or_text = request.query_params.get("url", "")
    title = request.query_params.get("title", "")

    raw_body = (await request.body()).decode("utf-8", errors="ignore").strip()
    if raw_body:
        content_type = request.headers.get("content-type", "").lower()
        if "application/json" in content_type or raw_body.startswith("{"):
            try:
                body_json = json.loads(raw_body)
                url_or_text = (
                    body_json.get("url")
                    or body_json.get("video_url")
                    or body_json.get("text")
                    or url_or_text
                )
                title = body_json.get("title") or title
            except Exception:
                url_or_text = url_or_text or raw_body
        elif "application/x-www-form-urlencoded" in content_type:
            qs = parse_qs(raw_body)
            if "url" in qs:
                url_or_text = qs["url"][0]
            elif "text" in qs:
                url_or_text = qs["text"][0]
            if "title" in qs:
                title = qs["title"][0]
        else:
            url_or_text = url_or_text or raw_body

    return {"url_or_text": str(url_or_text).strip(), "title": str(title).strip()}


async def handle_share_recipe(request: Request) -> JSONResponse:
    """
    Step 1: Mobile phone sends HTTP POST with a YouTube recipe video link.
    Extracts video_id and metadata, sets state to PENDING_CONFIRM, and triggers M5Stack CoreS3.
    """
    parsed = await _parse_incoming_share_request(request)
    url_or_text = parsed["url_or_text"]
    provided_title = parsed["title"]

    if not url_or_text:
        return JSONResponse(
            {"error": "Missing YouTube URL in request. Send JSON {'url': 'https://youtu.be/...'}."},
            status_code=400,
        )

    video_id = youtube_server.extract_video_id(url_or_text)
    if not video_id:
        return JSONResponse(
            {"error": f"Could not extract a valid YouTube video ID from: '{url_or_text}'"},
            status_code=400,
        )

    canonical_url = f"https://www.youtube.com/watch?v={video_id}"
    meta = youtube_server.fetch_video_metadata_optional(video_id)
    if not meta.get("title"):
        oembed_meta = _fetch_oembed_title(video_id)
        meta.update({k: v for k, v in oembed_meta.items() if v})

    final_title = provided_title or meta.get("title") or f"YouTube 食譜影片 ({video_id})"
    final_channel = meta.get("channel") or ""

    state = recipe_state.set_pending_recipe(
        video_id=video_id,
        url=canonical_url,
        title=final_title,
        channel=final_channel,
        published_at=meta.get("published_at", ""),
        description=meta.get("description", ""),
    )

    # Step 2: Immediately notify M5Stack CoreS3 over WebSocket (and update polling endpoint)
    await broadcast_to_m5("ask_confirm", state)

    return JSONResponse(
        {
            "ok": True,
            "status": state["status"],
            "video_id": video_id,
            "url": canonical_url,
            "title": state["title"],
            "channel": state["channel"],
            "m5_prompt": state["prompt_message"],
            "connected_m5_devices": len(connected_m5_clients),
        }
    )


async def handle_m5_poll(request: Request) -> JSONResponse:
    """
    Step 2 (Polling mode): M5Stack CoreS3 polls current state to check if a recipe is PENDING_CONFIRM
    or ACTIVE.
    """
    state = recipe_state.load_recipe_state()
    return JSONResponse(
        {
            "status": state.get("status"),
            "video_id": state.get("video_id"),
            "url": state.get("url"),
            "title": state.get("title"),
            "channel": state.get("channel"),
            "estimated_duration": state.get("estimated_duration"),
            "snippet_count": state.get("snippet_count"),
            "prompt_message": state.get("prompt_message"),
            "updated_at": state.get("updated_at"),
        }
    )


async def handle_m5_confirm(request: Request) -> JSONResponse:
    """
    Step 2 (Confirmation): M5Stack CoreS3 touch button (or Xiaozhi voice) confirms or rejects
    connecting the shared recipe video.
    POST /api/m5/confirm {"accept": true}
    """
    accept = True
    try:
        raw_body = (await request.body()).decode("utf-8", errors="ignore").strip()
        if raw_body:
            body_json = json.loads(raw_body)
            if "accept" in body_json:
                accept = bool(body_json["accept"])
    except Exception:
        pass

    if "accept" in request.query_params:
        accept = request.query_params["accept"].lower() not in ("false", "0", "no")

    res_str = youtube_server.confirm_recipe_connection(accept=accept)
    res_data = json.loads(res_str)
    current_state = recipe_state.load_recipe_state()

    event_name = "recipe_connected" if current_state.get("status") == "ACTIVE" else "recipe_cancelled"
    await broadcast_to_m5(event_name, current_state)

    status_code = 200 if "error" not in res_data else 400
    return JSONResponse(res_data, status_code=status_code)


async def handle_m5_websocket(websocket: WebSocket) -> None:
    """
    Real-time WebSocket endpoint (/api/m5/ws) for M5Stack CoreS3.
    - Immediately pushes current state on connection.
    - Pushes 'ask_confirm' whenever the mobile phone shares a YouTube recipe link.
    - Accepts '{"action": "confirm", "accept": true}' directly from CoreS3 over WebSocket.
    """
    await websocket.accept()
    connected_m5_clients.add(websocket)
    try:
        initial_state = recipe_state.load_recipe_state()
        await websocket.send_text(
            json.dumps(
                {
                    "event": "init",
                    "status": initial_state.get("status"),
                    "video_id": initial_state.get("video_id"),
                    "url": initial_state.get("url"),
                    "title": initial_state.get("title"),
                    "channel": initial_state.get("channel"),
                    "prompt_message": initial_state.get("prompt_message"),
                    "updated_at": initial_state.get("updated_at"),
                },
                ensure_ascii=False,
            )
        )
        while True:
            msg_text = await websocket.receive_text()
            try:
                msg = json.loads(msg_text)
                if msg.get("action") == "confirm":
                    accept = bool(msg.get("accept", True))
                    youtube_server.confirm_recipe_connection(accept=accept)
                    updated = recipe_state.load_recipe_state()
                    event_name = (
                        "recipe_connected"
                        if updated.get("status") == "ACTIVE"
                        else "recipe_cancelled"
                    )
                    await broadcast_to_m5(event_name, updated)
            except Exception:
                pass
    except WebSocketDisconnect:
        pass
    finally:
        connected_m5_clients.discard(websocket)


async def handle_index_page(request: Request) -> HTMLResponse:
    """
    Built-in mobile share & M5Stack CoreS3 web test panel so the user can test from any phone browser.
    """
    html = """<!DOCTYPE html>
<html lang="zh-Hant">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>YesChef — 手機食譜分享 & M5Stack CoreS3 控制台</title>
  <style>
    body { font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; max-width: 640px; margin: 24px auto; padding: 0 16px; background: #f8fafc; color: #0f172a; }
    .card { background: #fff; border-radius: 12px; padding: 20px; margin-bottom: 16px; box-shadow: 0 2px 8px rgba(0,0,0,0.06); }
    h1 { font-size: 1.35rem; margin-top: 0; }
    input[type="text"] { width: 100%; padding: 10px 12px; border: 1px solid #cbd5e1; border-radius: 8px; font-size: 1rem; box-sizing: border-box; margin-bottom: 12px; }
    button { padding: 10px 16px; border: none; border-radius: 8px; font-size: 0.95rem; font-weight: 600; cursor: pointer; margin-right: 8px; }
    .btn-primary { background: #ef4444; color: white; }
    .btn-yes { background: #10b981; color: white; }
    .btn-no { background: #64748b; color: white; }
    pre { background: #1e293b; color: #f8fafc; padding: 12px; border-radius: 8px; overflow-x: auto; font-size: 0.85rem; }
  </style>
</head>
<body>
  <div class="card">
    <h1>1. 手機分享食譜影片連結 (HTTP POST /api/share)</h1>
    <input id="ytUrl" type="text" placeholder="貼上 YouTube 食譜連結 (例如 https://youtu.be/...)" />
    <button class="btn-primary" onclick="shareUrl()">分享傳送給後端 & 觸發 M5Stack CoreS3</button>
  </div>
  <div class="card">
    <h1>2. M5Stack CoreS3 狀態與串接確認</h1>
    <div id="statusBox">讀取中...</div>
    <div style="margin-top: 12px;">
      <button class="btn-yes" onclick="confirmRecipe(true)">[CoreS3 確認] 是，串接資訊</button>
      <button class="btn-no" onclick="confirmRecipe(false)">[CoreS3 取消] 否</button>
    </div>
  </div>
  <div class="card">
    <h1>伺服器回應紀錄</h1>
    <pre id="logBox">等待操作...</pre>
  </div>
  <script>
    async function refreshStatus() {
      const res = await fetch('/api/m5/poll');
      const data = await res.json();
      document.getElementById('statusBox').innerHTML =
        `<b>目前狀態：</b> ${data.status}<br/>` +
        `<b>食譜標題：</b> ${data.title || '無'}<br/>` +
        `<b>提示訊息：</b> ${data.prompt_message || ''}`;
    }
    async function shareUrl() {
      const url = document.getElementById('ytUrl').value;
      const res = await fetch('/api/share', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({url})
      });
      const data = await res.json();
      document.getElementById('logBox').textContent = JSON.stringify(data, null, 2);
      refreshStatus();
    }
    async function confirmRecipe(accept) {
      const res = await fetch('/api/m5/confirm', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({accept})
      });
      const data = await res.json();
      document.getElementById('logBox').textContent = JSON.stringify(data, null, 2);
      refreshStatus();
    }
    refreshStatus();
    setInterval(refreshStatus, 3000);
  </script>
</body>
</html>"""
    return HTMLResponse(html)


routes = [
    Route("/", endpoint=handle_index_page, methods=["GET"]),
    Route("/api/share", endpoint=handle_share_recipe, methods=["POST"]),
    Route("/api/m5/poll", endpoint=handle_m5_poll, methods=["GET"]),
    Route("/api/m5/confirm", endpoint=handle_m5_confirm, methods=["POST"]),
    WebSocketRoute("/api/m5/ws", endpoint=handle_m5_websocket),
]

app = Starlette(debug=False, routes=routes)


if __name__ == "__main__":
    host = os.getenv("YESCHEF_HOST", "0.0.0.0")
    port = int(os.getenv("YESCHEF_PORT", "8000"))
    print(f"🍳 YesChef Share & M5Stack CoreS3 Bridge Server starting on http://{host}:{port}")
    uvicorn.run(app, host=host, port=port)
