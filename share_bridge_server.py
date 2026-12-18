import asyncio
import json
import os
import struct
from typing import Any, Dict, Set
from urllib.parse import parse_qs
import zlib

import requests
import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, Response
from starlette.routing import Route, WebSocketRoute
from starlette.websockets import WebSocket, WebSocketDisconnect

import recipe_state
import video_library
import youtube_server

# Active M5Stack CoreS3 WebSocket clients for instant push notifications
connected_m5_clients: Set[WebSocket] = set()

# Active Mobile Companion Player (/player) WebSocket clients for instant video seek/control
connected_phone_clients: Set[WebSocket] = set()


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


async def broadcast_to_phones(payload_dict: Dict[str, Any]) -> None:
    """Push real-time video seek / playback / recipe load events to mobile /player clients."""
    if not connected_phone_clients:
        return
    payload = json.dumps(payload_dict, ensure_ascii=False)
    stale_clients = set()
    for ws in list(connected_phone_clients):
        try:
            await ws.send_text(payload)
        except Exception:
            stale_clients.add(ws)
    connected_phone_clients.difference_update(stale_clients)


def _build_phone_state_payload(state: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "status": state.get("status"),
        "video_id": state.get("video_id"),
        "url": state.get("url"),
        "title": state.get("title"),
        "channel": state.get("channel"),
        "estimated_duration": state.get("estimated_duration"),
        "snippet_count": state.get("snippet_count"),
        "snippets": state.get("snippets") or [],
        "description": state.get("description") or "",
        "prompt_message": state.get("prompt_message"),
        "player_command": state.get("player_command") or {"seq": 0, "action": "none"},
        "updated_at": state.get("updated_at"),
    }


def _render_nav_drawer(active_path: str, dark: bool = False) -> str:
    """Render shared slide-out hamburger drawer navigation across /, /library, and /player."""
    items = [
        ("/", "🏠 控制台"),
        ("/library", "📚 YouTube 影片資料庫"),
        ("/player", "📱 手機同步播放器"),
    ]
    links_html = "\n".join(
        f'<a href="{path}" class="yc-nav-link{" active" if path == active_path else ""}">{label}</a>'
        for path, label in items
    )
    bg = "#0f172a" if dark else "#ffffff"
    fg = "#f1f5f9" if dark else "#0f172a"
    border = "#1e293b" if dark else "#e2e8f0"
    hover_bg = "#1e293b" if dark else "#f1f5f9"
    btn_bg = "#1e293b" if dark else "#ffffff"
    btn_fg = "#f8fafc" if dark else "#0f172a"
    btn_border = "#334155" if dark else "#cbd5e1"

    return f"""
<style>
  .yc-menu-btn {{
    display: inline-flex; align-items: center; justify-content: center;
    width: 38px; height: 38px; padding: 0; border-radius: 9px;
    border: 1px solid {btn_border}; background: {btn_bg}; color: {btn_fg};
    font-size: 1.2rem; line-height: 1; cursor: pointer; flex-shrink: 0;
  }}
  .yc-topbar {{
    display: flex; align-items: center; gap: 10px; margin-bottom: 14px;
  }}
  .yc-topbar-title {{ font-weight: 700; font-size: 1.05rem; }}
  .yc-backdrop {{
    position: fixed; inset: 0; background: rgba(15, 23, 42, 0.5);
    z-index: 90; display: none;
  }}
  .yc-backdrop.open {{ display: block; }}
  .yc-drawer {{
    position: fixed; top: 0; left: 0; bottom: 0; width: 264px; max-width: 82vw;
    background: {bg}; color: {fg}; border-right: 1px solid {border};
    z-index: 100; padding: 16px; display: flex; flex-direction: column; gap: 8px;
    transform: translateX(-105%); transition: transform 0.22s ease;
    box-shadow: 6px 0 24px rgba(0, 0, 0, 0.22);
  }}
  .yc-drawer.open {{ transform: translateX(0); }}
  .yc-drawer-head {{
    display: flex; align-items: center; justify-content: space-between;
    padding-bottom: 12px; margin-bottom: 6px; border-bottom: 1px solid {border};
    font-weight: 700; font-size: 1rem;
  }}
  .yc-nav-link {{
    display: block; padding: 11px 14px; border-radius: 9px;
    text-decoration: none; color: {fg}; font-weight: 600; font-size: 0.94rem;
  }}
  .yc-nav-link:hover {{ background: {hover_bg}; }}
  .yc-nav-link.active {{ background: #2563eb; color: #ffffff; }}
</style>
<div id="ycBackdrop" class="yc-backdrop" onclick="ycToggleDrawer(false)"></div>
<aside id="ycDrawer" class="yc-drawer" aria-label="導覽選單">
  <div class="yc-drawer-head">
    <span>🍳 YesChef 選單</span>
    <button class="yc-menu-btn" onclick="ycToggleDrawer(false)" aria-label="關閉選單">✕</button>
  </div>
  {links_html}
  <button id="ycPwaInstallBtn" class="yc-nav-link" style="display:none;margin-top:auto;text-align:left;background:#10b981;color:#ffffff;border:none;cursor:pointer;" onclick="ycInstallPwa()">📲 安裝成 App (PWA)</button>
</aside>
<script>
  function ycToggleDrawer(forceState) {{
    const drawer = document.getElementById('ycDrawer');
    const backdrop = document.getElementById('ycBackdrop');
    const open = typeof forceState === 'boolean' ? forceState : !drawer.classList.contains('open');
    drawer.classList.toggle('open', open);
    backdrop.classList.toggle('open', open);
  }}
  document.addEventListener('keydown', (e) => {{
    if (e.key === 'Escape') ycToggleDrawer(false);
  }});
  if ('serviceWorker' in navigator) {{
    window.addEventListener('load', () => {{
      navigator.serviceWorker.register('/sw.js', {{ scope: '/' }}).catch(() => {{}});
    }});
  }}
  let _ycDeferredPrompt = null;
  window.addEventListener('beforeinstallprompt', (e) => {{
    e.preventDefault();
    _ycDeferredPrompt = e;
    const btn = document.getElementById('ycPwaInstallBtn');
    if (btn) btn.style.display = 'block';
  }});
  async function ycInstallPwa() {{
    if (!_ycDeferredPrompt) return;
    _ycDeferredPrompt.prompt();
    await _ycDeferredPrompt.userChoice;
    _ycDeferredPrompt = null;
    const btn = document.getElementById('ycPwaInstallBtn');
    if (btn) btn.style.display = 'none';
  }}
</script>
"""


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

    # Step 2: Immediately notify M5Stack CoreS3 and Phone Companion Player over WebSocket
    await broadcast_to_m5("ask_confirm", state)
    await broadcast_to_phones(
        {
            "event": "state_sync",
            **_build_phone_state_payload(state),
        }
    )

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
            "connected_phone_players": len(connected_phone_clients),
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
    await broadcast_to_phones(
        {
            "event": "state_sync",
            **_build_phone_state_payload(current_state),
        }
    )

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
                    await broadcast_to_phones(
                        {
                            "event": "state_sync",
                            **_build_phone_state_payload(updated),
                        }
                    )
            except Exception:
                pass
    except WebSocketDisconnect:
        pass
    finally:
        connected_m5_clients.discard(websocket)


async def handle_phone_state(request: Request) -> JSONResponse:
    """Return full active recipe state + latest player_command seq for mobile /player sync."""
    state = recipe_state.load_recipe_state()
    return JSONResponse(_build_phone_state_payload(state))


async def handle_phone_control(request: Request) -> JSONResponse:
    """
    Receive a video control command (seek / pause / play / relative_seek / load) from
    youtube_server.py (MCP subprocess) or web dashboard, and broadcast it immediately
    over WebSocket to all connected mobile /player browsers.
    """
    try:
        body = json.loads((await request.body()).decode("utf-8", errors="ignore") or "{}")
    except Exception:
        return JSONResponse({"error": "Invalid JSON body"}, status_code=400)

    action = str(body.get("action", "seek")).strip().lower()
    seconds = float(body.get("seconds", 0.0) or 0.0)
    delta = float(body.get("delta", 0.0) or 0.0)
    label = str(body.get("label", "")).strip()

    # Avoid double-recording if youtube_server.py already persisted the command with 'seq'
    if "seq" in body and body.get("seq"):
        cmd = {
            "seq": int(body["seq"]),
            "action": action,
            "seconds": seconds,
            "delta": delta,
            "label": label,
            "video_id": body.get("video_id") or recipe_state.load_recipe_state().get("video_id"),
            "issued_at": body.get("issued_at"),
        }
    else:
        cmd = recipe_state.record_player_command(
            action=action,
            seconds=seconds,
            delta=delta,
            label=label,
        )

    await broadcast_to_phones(
        {
            "event": "player_command",
            "command": cmd,
        }
    )

    return JSONResponse(
        {
            "ok": True,
            "command": cmd,
            "connected_phone_players": len(connected_phone_clients),
        }
    )


async def handle_phone_playback(request: Request) -> JSONResponse:
    """
    Receive current/paused/stopped timestamp from the mobile /player browser so Xiaozhi
    voice notes can automatically bind to the video's stopped time.
    """
    try:
        body = json.loads((await request.body()).decode("utf-8", errors="ignore") or "{}")
    except Exception:
        return JSONResponse({"error": "Invalid JSON body"}, status_code=400)

    current_time_sec = float(body.get("current_time_sec", 0.0) or 0.0)
    player_state = str(body.get("player_state", "paused")).strip().lower() or "paused"
    video_id = body.get("video_id")
    playback = recipe_state.update_playback_status(
        current_time_sec=current_time_sec,
        player_state=player_state,
        video_id=str(video_id).strip() if video_id else None,
    )
    return JSONResponse({"ok": True, "playback_status": playback})


async def handle_phone_websocket(websocket: WebSocket) -> None:
    """
    Real-time WebSocket endpoint (/api/phone/ws) for the Mobile Companion Player (/player).
    Pushes initial recipe state on connect and immediately relays 'player_command' events.
    """
    await websocket.accept()
    connected_phone_clients.add(websocket)
    try:
        initial_state = recipe_state.load_recipe_state()
        await websocket.send_text(
            json.dumps(
                {
                    "event": "init",
                    **_build_phone_state_payload(initial_state),
                },
                ensure_ascii=False,
            )
        )
        while True:
            msg_text = await websocket.receive_text()
            if msg_text.strip() == "ping":
                await websocket.send_text(json.dumps({"event": "pong"}))
    except WebSocketDisconnect:
        pass
    finally:
        connected_phone_clients.discard(websocket)


async def handle_player_page(request: Request) -> HTMLResponse:
    """
    Mobile Companion Video Player (/player):
    Embeds YouTube IFrame Player API + WebSocket + polling fallback so Xiaozhi voice commands
    can jump straight to any recipe timestamp hands-free.
    """
    html = """<!DOCTYPE html>
<html lang="zh-Hant">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0, user-scalable=no" />
  <meta name="referrer" content="strict-origin-when-cross-origin" />
  <meta name="theme-color" content="#2563eb" />
  <link rel="manifest" href="/manifest.webmanifest" />
  <link rel="icon" type="image/png" href="/icons/icon-192.png" />
  <link rel="apple-touch-icon" href="/icons/icon-192.png" />
  <title>YesChef 手機同步食譜播放器</title>
  <style>
    :root { color-scheme: dark; }
    * { box-sizing: border-box; }
    body {
      margin: 0; padding: 0;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      background: #090d16; color: #f1f5f9;
      display: flex; flex-direction: column; min-height: 100dvh;
    }
    header {
      padding: 10px 14px; background: #111827; border-bottom: 1px solid #1f2937;
      display: flex; align-items: center; justify-content: space-between; gap: 8px;
    }
    .brand { font-weight: 700; font-size: 0.98rem; display: flex; align-items: center; gap: 6px; }
    .badge {
      font-size: 0.75rem; padding: 4px 10px; border-radius: 999px; font-weight: 600;
      background: #1e293b; color: #94a3b8; white-space: nowrap;
    }
    .badge.online { background: rgba(16, 185, 129, 0.18); color: #34d399; border: 1px solid rgba(52, 211, 153, 0.35); }
    .video-wrap {
      position: sticky; top: 0; z-index: 20; background: #000; width: 100%;
      aspect-ratio: 16 / 9; border-bottom: 1px solid #1f2937;
    }
    #yt-player { width: 100%; height: 100%; }
    .toast {
      margin: 10px 12px 0; padding: 10px 14px; border-radius: 10px;
      background: linear-gradient(90deg, #1d4ed8, #2563eb); color: #fff;
      font-size: 0.9rem; font-weight: 600; display: none;
      box-shadow: 0 4px 14px rgba(37, 99, 235, 0.4);
    }
    .unlock-banner {
      margin: 10px 12px 0; padding: 11px 14px; border-radius: 10px;
      background: #f59e0b; color: #0f172a; font-weight: 700; font-size: 0.9rem;
      text-align: center; cursor: pointer;
    }
    .info-bar {
      padding: 12px 14px 8px; border-bottom: 1px solid #1e293b;
    }
    .video-title { font-size: 1rem; font-weight: 700; line-height: 1.4; margin-bottom: 8px; }
    .controls-row { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
    .btn {
      padding: 7px 12px; border-radius: 8px; border: 1px solid #334155;
      background: #1e293b; color: #f8fafc; font-size: 0.82rem; font-weight: 600;
      text-decoration: none; cursor: pointer;
    }
    .btn-yt { background: #dc2626; border-color: #ef4444; color: #fff; }
    .btn-confirm { background: #10b981; border-color: #059669; color: #fff; }
    .transcript-list {
      flex: 1; overflow-y: auto; padding: 10px 12px 28px;
    }
    .snippet-item {
      padding: 9px 11px; border-radius: 8px; margin-bottom: 6px;
      background: #111827; border: 1px solid #1f2937;
      display: flex; gap: 10px; align-items: flex-start; cursor: pointer;
      transition: background 0.15s, border-color 0.15s;
    }
    .snippet-item:hover { background: #1e293b; }
    .snippet-item.active {
      background: rgba(37, 99, 235, 0.22); border-color: #3b82f6;
    }
    .ts {
      font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
      color: #60a5fa; font-weight: 700; font-size: 0.82rem; flex-shrink: 0;
      background: rgba(59, 130, 246, 0.14); padding: 2px 6px; border-radius: 5px;
    }
    .txt { font-size: 0.9rem; line-height: 1.45; color: #e2e8f0; }
    .empty-hint { padding: 24px 14px; text-align: center; color: #94a3b8; font-size: 0.92rem; line-height: 1.6; }
  </style>
</head>
<body>
  <header>
    <div class="brand">
      <button class="yc-menu-btn" onclick="ycToggleDrawer(true)" aria-label="開啟選單">☰</button>
      <span>🍳 YesChef 語音同步播放器</span>
    </div>
    <div id="wsBadge" class="badge">連線中...</div>
  </header>
  __YC_NAV_DRAWER__

  <div class="video-wrap">
    <div id="yt-player"></div>
  </div>

  <div id="unlockBanner" class="unlock-banner" onclick="unlockAudioAndPlay()">
    👆 點此一下啟用手機自動播放與語音跳段音效
  </div>

  <div id="seekToast" class="toast"></div>

  <div class="info-bar">
    <div id="videoTitle" class="video-title">等待食譜影片載入...</div>
    <div class="controls-row">
      <button id="confirmBtn" class="btn btn-confirm" style="display:none;" onclick="confirmPending()">✅ 確認串接此食譜</button>
      <button class="btn" onclick="localRelativeSeek(-10)">⏪ -10s</button>
      <button class="btn" onclick="localTogglePlay()">⏯ 播放/暫停</button>
      <button class="btn" onclick="localRelativeSeek(10)">⏩ +10s</button>
      <a id="openYtAppBtn" class="btn btn-yt" href="https://www.youtube.com" target="_blank" rel="noopener">↗ 在 YouTube App 開啟此秒數</a>
      <button class="btn btn-confirm" onclick="toggleNoteBox()">📝 記筆記</button>
    </div>
    <div id="notePanel" style="display:none;margin-top:10px;padding-top:10px;border-top:1px solid #1e293b;">
      <div id="noteTsHint" style="font-size:0.8rem;color:#60a5fa;margin-bottom:6px;font-weight:600;">⏱ 將自動對應影片停止時間</div>
      <div style="display:flex;gap:8px;align-items:center;">
        <input id="playerNoteInput" type="text" placeholder="輸入做菜筆記（自動記錄目前暫停/停止秒數）..." style="flex:1;padding:9px 12px;border-radius:8px;border:1px solid #334155;background:#0f172a;color:#f8fafc;font-size:0.9rem;" />
        <button class="btn btn-confirm" onclick="savePlayerNote()">💾 儲存</button>
      </div>
    </div>
  </div>

  <div id="transcriptBox" class="transcript-list">
    <div class="empty-hint">對著 M5Stack（小智）說：<br/><b>「幫我把手機影片跳到電子墨水 / 慢燉那一段！」</b><br/>或點擊下方任意時間軸直接跳轉。</div>
  </div>

  <script src="https://www.youtube.com/iframe_api"></script>
  <script>
    let player = null;
    let playerReady = false;
    let currentVideoId = null;
    let snippets = [];
    let lastExecutedSeq = 0;
    let initializedSeq = false;
    let pendingSeekSeconds = (() => {
      const t = new URLSearchParams(window.location.search).get('t');
      return t !== null && !isNaN(Number(t)) ? Math.max(0, Number(t)) : null;
    })();
    let lastReportedState = '';
    let lastReportTimeMs = 0;

    async function reportPlaybackStatus(stateName, explicitSec = null) {
      if (!currentVideoId) return;
      const sec = explicitSec !== null
        ? Math.max(0, Number(explicitSec) || 0)
        : (player && playerReady && typeof player.getCurrentTime === 'function'
            ? Math.max(0, Number(player.getCurrentTime() || 0))
            : 0);
      lastReportedState = stateName;
      lastReportTimeMs = Date.now();
      try {
        await fetch('/api/phone/playback', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', 'ngrok-skip-browser-warning': 'true' },
          body: JSON.stringify({
            video_id: currentVideoId,
            current_time_sec: sec,
            player_state: stateName
          })
        });
      } catch (e) {}
    }

    function updateNoteTsHint(stateLabel = '') {
      const hint = document.getElementById('noteTsHint');
      if (!hint) return;
      const sec = (player && playerReady && typeof player.getCurrentTime === 'function')
        ? Math.max(0, Number(player.getCurrentTime() || 0))
        : 0;
      const suffix = stateLabel ? ` (${stateLabel})` : '';
      hint.textContent = `⏱ 將自動對應影片時間：${formatMMSS(sec)}${suffix}`;
    }

    function formatMMSS(sec) {
      const s = Math.max(0, Math.floor(sec || 0));
      const h = Math.floor(s / 3600);
      const m = Math.floor((s % 3600) / 60);
      const r = s % 60;
      if (h > 0) return `${String(h).padStart(2,'0')}:${String(m).padStart(2,'0')}:${String(r).padStart(2,'0')}`;
      return `${String(m).padStart(2,'0')}:${String(r).padStart(2,'0')}`;
    }

    function showToast(msg) {
      const el = document.getElementById('seekToast');
      el.textContent = msg;
      el.style.display = 'block';
      clearTimeout(window._toastTimer);
      window._toastTimer = setTimeout(() => { el.style.display = 'none'; }, 5500);
    }

    function updateDeepLink(seconds) {
      if (!currentVideoId) return;
      const t = Math.max(0, Math.floor(seconds || 0));
      const btn = document.getElementById('openYtAppBtn');
      btn.href = `https://youtu.be/${currentVideoId}?t=${t}`;
      btn.textContent = `↗ YouTube App (${formatMMSS(t)})`;
    }

    function onYouTubeIframeAPIReady() {
      player = new YT.Player('yt-player', {
        width: '100%',
        height: '100%',
        videoId: currentVideoId || '',
        playerVars: {
          playsinline: 1,
          autoplay: 1,
          rel: 0,
          modestbranding: 1,
          enablejsapi: 1,
          origin: window.location.origin
        },
        events: {
          onReady: () => {
            playerReady = true;
            if (currentVideoId) {
              player.cueVideoById({ videoId: currentVideoId, startSeconds: pendingSeekSeconds || 0 });
              if (pendingSeekSeconds !== null) {
                player.seekTo(pendingSeekSeconds, true);
                player.playVideo();
                pendingSeekSeconds = null;
              }
            }
          },
          onStateChange: (e) => {
            if (e.data === YT.PlayerState.PLAYING) {
              document.getElementById('unlockBanner').style.display = 'none';
              reportPlaybackStatus('playing');
              updateNoteTsHint('播放中');
            } else if (e.data === YT.PlayerState.PAUSED) {
              reportPlaybackStatus('paused');
              updateNoteTsHint('已暫停');
            } else if (e.data === YT.PlayerState.ENDED) {
              reportPlaybackStatus('ended');
              updateNoteTsHint('已結束');
            }
          }
        }
      });
    }

    function unlockAudioAndPlay() {
      document.getElementById('unlockBanner').style.display = 'none';
      if (player && playerReady) {
        player.unMute();
        player.playVideo();
      }
    }

    function localRelativeSeek(delta) {
      if (!player || !playerReady) return;
      const target = Math.max(0, (player.getCurrentTime() || 0) + delta);
      player.seekTo(target, true);
      player.playVideo();
      updateDeepLink(target);
    }

    function localTogglePlay() {
      if (!player || !playerReady) return;
      const st = player.getPlayerState();
      if (st === YT.PlayerState.PLAYING) player.pauseVideo();
      else player.playVideo();
    }

    async function confirmPending() {
      await fetch('/api/m5/confirm', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'ngrok-skip-browser-warning': 'true' },
        body: JSON.stringify({ accept: true })
      });
    }

    function toggleNoteBox() {
      const panel = document.getElementById('notePanel');
      panel.style.display = panel.style.display === 'none' ? 'block' : 'none';
      if (panel.style.display === 'block') {
        const st = (player && playerReady && typeof player.getPlayerState === 'function')
          ? player.getPlayerState()
          : -1;
        const label = st === YT.PlayerState.PAUSED ? '已暫停' : (st === YT.PlayerState.PLAYING ? '播放中' : '目前位置');
        updateNoteTsHint(label);
        document.getElementById('playerNoteInput').focus();
      }
    }

    async function savePlayerNote() {
      if (!currentVideoId) {
        showToast('⚠️ 目前尚未載入食譜影片');
        return;
      }
      const input = document.getElementById('playerNoteInput');
      const content = input.value.trim();
      if (!content) {
        showToast('⚠️ 請先輸入筆記內容');
        return;
      }
      const currentSec = (player && playerReady && typeof player.getCurrentTime === 'function')
        ? Math.floor(player.getCurrentTime() || 0)
        : null;
      const res = await fetch(`/api/library/${encodeURIComponent(currentVideoId)}/notes`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'ngrok-skip-browser-warning': 'true' },
        body: JSON.stringify({
          content,
          video_timestamp_sec: currentSec,
          source: 'phone_player'
        })
      });
      const data = await res.json();
      if (data.ok) {
        input.value = '';
        document.getElementById('notePanel').style.display = 'none';
        const tsLabel = data.note && data.note.video_timestamp ? ` [${data.note.video_timestamp}]` : '';
        showToast(`📝 已存入食譜筆記${tsLabel}：${content}`);
      } else {
        showToast('❌ 儲存筆記失敗：' + (data.error || '未知錯誤'));
      }
    }

    function renderSnippets(list, description) {
      const box = document.getElementById('transcriptBox');
      if (!list || list.length === 0) {
        if (description) {
          box.innerHTML = `<div class="snippet-item"><div class="txt" style="white-space:pre-wrap;">${description}</div></div>`;
        }
        return;
      }
      box.innerHTML = list.map((item, idx) => `
        <div class="snippet-item" id="snip-${idx}" onclick="jumpFromTap(${item.start}, '${item.timestamp}')">
          <span class="ts">${item.timestamp}</span>
          <span class="txt">${item.text}</span>
        </div>
      `).join('');
    }

    function jumpFromTap(sec, ts) {
      document.getElementById('unlockBanner').style.display = 'none';
      executeSeek(sec, `手動跳轉至 [${ts}]`);
    }

    function highlightNearestSnippet(seconds) {
      if (!snippets || snippets.length === 0) return;
      let bestIdx = 0;
      for (let i = 0; i < snippets.length; i++) {
        if (snippets[i].start <= seconds + 0.5) bestIdx = i;
        else break;
      }
      document.querySelectorAll('.snippet-item.active').forEach(el => el.classList.remove('active'));
      const targetEl = document.getElementById(`snip-${bestIdx}`);
      if (targetEl) {
        targetEl.classList.add('active');
        targetEl.scrollIntoView({ behavior: 'smooth', block: 'center' });
      }
    }

    function executeSeek(seconds, label) {
      const sec = Math.max(0, Number(seconds) || 0);
      updateDeepLink(sec);
      highlightNearestSnippet(sec);
      showToast(`⏩ ${label || ('已跳轉至 ' + formatMMSS(sec))}`);
      if (player && playerReady) {
        player.seekTo(sec, true);
        player.playVideo();
      } else {
        pendingSeekSeconds = sec;
      }
      reportPlaybackStatus('playing', sec);
    }

    function handlePlayerCommand(cmd) {
      if (!cmd || !cmd.seq) return;
      if (!initializedSeq) {
        lastExecutedSeq = cmd.seq;
        initializedSeq = true;
        return;
      }
      if (cmd.seq <= lastExecutedSeq) return;
      lastExecutedSeq = cmd.seq;

      if (cmd.video_id && cmd.video_id !== currentVideoId) {
        currentVideoId = cmd.video_id;
        if (player && playerReady) {
          player.loadVideoById(currentVideoId, cmd.seconds || 0);
        }
      }

      if (cmd.action === 'seek') {
        executeSeek(cmd.seconds, cmd.label || `小智語音跳轉至 [${formatMMSS(cmd.seconds)}]`);
      } else if (cmd.action === 'pause') {
        if (player && playerReady) player.pauseVideo();
        showToast('⏸ 小智已暫停影片');
      } else if (cmd.action === 'play') {
        if (player && playerReady) player.playVideo();
        showToast('▶️ 小智已繼續播放影片');
      } else if (cmd.action === 'relative_seek') {
        if (player && playerReady) {
          const target = Math.max(0, (player.getCurrentTime() || 0) + Number(cmd.delta || 0));
          executeSeek(target, cmd.label || `已調整時間至 [${formatMMSS(target)}]`);
        }
      } else if (cmd.action === 'load' && cmd.video_id) {
        showToast(`🎬 ${cmd.label || '已載入新食譜影片'}`);
      }
    }

    function applyStatePayload(data) {
      const titleEl = document.getElementById('videoTitle');
      const confirmBtn = document.getElementById('confirmBtn');

      if (data.status === 'PENDING_CONFIRM') {
        titleEl.textContent = `⏳ 待確認串接：${data.title || data.video_id}`;
        confirmBtn.style.display = 'inline-block';
      } else if (data.status === 'ACTIVE') {
        titleEl.textContent = data.title || `YouTube (${data.video_id})`;
        confirmBtn.style.display = 'none';
      } else {
        titleEl.textContent = '目前尚無串接食譜，請先從手機分享 YouTube 連結';
        confirmBtn.style.display = 'none';
      }

      if (data.video_id && data.video_id !== currentVideoId) {
        currentVideoId = data.video_id;
        updateDeepLink(0);
        if (player && playerReady) {
          player.cueVideoById(currentVideoId);
        }
      }

      if (Array.isArray(data.snippets) && data.snippets.length !== snippets.length) {
        snippets = data.snippets;
        renderSnippets(snippets, data.description || '');
      } else if ((!data.snippets || data.snippets.length === 0) && data.description && snippets.length === 0) {
        renderSnippets([], data.description);
      }

      if (data.player_command) {
        handlePlayerCommand(data.player_command);
      }
    }

    let ws = null;
    function connectWebSocket() {
      const proto = location.protocol === 'https:' ? 'wss:' : 'ws:';
      const wsUrl = `${proto}//${location.host}/api/phone/ws`;
      const badge = document.getElementById('wsBadge');
      ws = new WebSocket(wsUrl);

      ws.onopen = () => {
        badge.textContent = '🟢 小智同步連線中';
        badge.className = 'badge online';
      };

      ws.onmessage = (ev) => {
        try {
          const msg = JSON.parse(ev.data);
          if (msg.event === 'init' || msg.event === 'state_sync') {
            applyStatePayload(msg);
          } else if (msg.event === 'player_command' && msg.command) {
            if (!initializedSeq) initializedSeq = true;
            handlePlayerCommand(msg.command);
          }
        } catch (e) {}
      };

      ws.onclose = () => {
        badge.textContent = '🟠 重新連線中...';
        badge.className = 'badge';
        setTimeout(connectWebSocket, 2000);
      };
    }

    // Backup polling only when WebSocket is disconnected and tab is visible
    async function pollBackupState() {
      if (document.hidden) return;
      if (ws && ws.readyState === WebSocket.OPEN) return;
      try {
        const res = await fetch('/api/phone/state', {
          headers: { 'ngrok-skip-browser-warning': 'true' }
        });
        if (res.ok) {
          const data = await res.json();
          applyStatePayload(data);
        }
      } catch (e) {}
    }

    // Highlight active transcript line and keep backend playback_status fresh
    setInterval(() => {
      if (player && playerReady && typeof player.getPlayerState === 'function') {
        if (player.getPlayerState() === YT.PlayerState.PLAYING) {
          const cur = player.getCurrentTime() || 0;
          updateDeepLink(cur);
          if (Date.now() - lastReportTimeMs >= 4500) {
            reportPlaybackStatus('playing', cur);
          }
        }
      }
    }, 1500);

    connectWebSocket();
    setInterval(pollBackupState, 5000);
  </script>
</body>
</html>"""
    return HTMLResponse(html.replace("__YC_NAV_DRAWER__", _render_nav_drawer("/player", dark=True)))


async def handle_library_list(request: Request) -> JSONResponse:
    """List saved YouTube recipe videos with optional category, subtitle, and search filters."""
    category = request.query_params.get("category")
    subtitle_filter = request.query_params.get("subtitle")
    search = request.query_params.get("q")
    data = video_library.list_videos(
        category=category,
        subtitle_filter=subtitle_filter,
        search=search,
    )
    return JSONResponse({"ok": True, **data})


async def handle_library_add(request: Request) -> JSONResponse:
    """Save a YouTube video into the library, classify it, and probe subtitle availability."""
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"ok": False, "error": "Invalid JSON body."}, status_code=400)

    url_or_id = str(body.get("url") or body.get("video_id") or "").strip()
    category = str(body.get("category") or "未分類").strip() or "未分類"
    notes = str(body.get("notes") or "").strip()
    title = str(body.get("title") or "").strip()
    check_subtitles = bool(body.get("check_subtitles", True))

    if not url_or_id:
        return JSONResponse(
            {"ok": False, "error": "請提供 YouTube 影片網址或 ID (url / video_id)。"},
            status_code=400,
        )

    try:
        video = video_library.add_or_update_video(
            url_or_id=url_or_id,
            category=category,
            notes=notes,
            title=title,
            check_subtitles=check_subtitles,
        )
        return JSONResponse({"ok": True, "video": video}, status_code=201)
    except ValueError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    except Exception as exc:
        return JSONResponse({"ok": False, "error": f"儲存影片失敗: {exc}"}, status_code=500)


async def handle_library_update(request: Request) -> JSONResponse:
    """Update a saved video's category or notes."""
    video_id = request.path_params["video_id"]
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"ok": False, "error": "Invalid JSON body."}, status_code=400)

    category = body.get("category")
    notes = body.get("notes")
    updated = video_library.update_video(
        video_id,
        category=str(category) if category is not None else None,
        notes=str(notes) if notes is not None else None,
    )
    if not updated:
        return JSONResponse({"ok": False, "error": "找不到該影片。"}, status_code=404)
    return JSONResponse({"ok": True, "video": updated})


async def handle_library_check_subtitles(request: Request) -> JSONResponse:
    """Re-probe subtitle availability for a saved video."""
    video_id = request.path_params["video_id"]
    updated = video_library.refresh_video_subtitles(video_id)
    if not updated:
        return JSONResponse({"ok": False, "error": "找不到該影片。"}, status_code=404)
    return JSONResponse({"ok": True, "video": updated})


async def handle_library_delete(request: Request) -> JSONResponse:
    """Delete a video from the library."""
    video_id = request.path_params["video_id"]
    deleted = video_library.delete_video(video_id)
    if not deleted:
        return JSONResponse({"ok": False, "error": "找不到該影片。"}, status_code=404)
    return JSONResponse({"ok": True, "video_id": video_id})


async def handle_library_notes_list(request: Request) -> JSONResponse:
    """List all cooking notes for a specific recipe video."""
    video_id = request.path_params["video_id"]
    notes = video_library.list_cooking_notes(video_id)
    return JSONResponse({"ok": True, "video_id": video_id, "count": len(notes), "notes": notes})


async def handle_library_notes_add(request: Request) -> JSONResponse:
    """Add a cooking note linked to a specific recipe video (auto-enrolls active recipe if missing)."""
    video_id = request.path_params["video_id"]
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"ok": False, "error": "Invalid JSON body."}, status_code=400)

    content = str(body.get("content") or body.get("note") or "").strip()
    if not content:
        return JSONResponse({"ok": False, "error": "請輸入做菜筆記內容 (content)。"}, status_code=400)

    raw_ts = body.get("video_timestamp_sec")
    ts_sec = None
    if raw_ts is not None and str(raw_ts).strip() != "":
        try:
            ts_sec = float(raw_ts)
        except ValueError:
            ts_sec = youtube_server.parse_timestamp_to_seconds(str(raw_ts))
    elif body.get("video_timestamp"):
        ts_sec = youtube_server.parse_timestamp_to_seconds(str(body.get("video_timestamp")))

    source = str(body.get("source") or "library_web").strip() or "library_web"
    state = recipe_state.load_recipe_state()
    fallback = state if state.get("video_id") == video_id else None

    try:
        note = video_library.add_cooking_note(
            video_id=video_id,
            content=content,
            video_timestamp_sec=ts_sec,
            source=source,
            fallback_state=fallback,
        )
        return JSONResponse({"ok": True, "note": note}, status_code=201)
    except ValueError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)


async def handle_library_notes_delete(request: Request) -> JSONResponse:
    """Delete a cooking note by its id."""
    video_id = request.path_params["video_id"]
    try:
        note_id = int(request.path_params["note_id"])
    except ValueError:
        return JSONResponse({"ok": False, "error": "Invalid note_id."}, status_code=400)

    deleted = video_library.delete_cooking_note(note_id, video_id=video_id)
    if not deleted:
        return JSONResponse({"ok": False, "error": "找不到該筆做菜筆記。"}, status_code=404)
    return JSONResponse({"ok": True, "note_id": note_id})


async def handle_library_connect(request: Request) -> JSONResponse:
    """
    Select a video from the saved library and connect it.
    mode='direct' (default, Mode B): immediately loads transcript and sets ACTIVE.
    mode='core_s3': sets PENDING_CONFIRM and notifies M5Stack CoreS3.
    """
    video_id = request.path_params["video_id"]
    video = video_library.get_video(video_id)
    if not video:
        return JSONResponse({"ok": False, "error": "找不到該影片。"}, status_code=404)

    mode = "direct"
    try:
        raw_body = (await request.body()).decode("utf-8", errors="ignore").strip()
        if raw_body:
            body = json.loads(raw_body)
            if body.get("mode") in ("core_s3", "direct"):
                mode = body["mode"]
    except Exception:
        pass

    state = recipe_state.set_pending_recipe(
        video_id=video["video_id"],
        url=video["url"],
        title=video["title"],
        channel=video["channel"],
        published_at=video["published_at"],
        description=video["description"],
    )

    if mode == "direct":
        res_str = youtube_server.confirm_recipe_connection(accept=True)
        res_data = json.loads(res_str)
        current_state = recipe_state.load_recipe_state()
        event_name = "recipe_connected" if current_state.get("status") == "ACTIVE" else "recipe_cancelled"
        await broadcast_to_m5(event_name, current_state)
        await broadcast_to_phones(
            {
                "event": "state_sync",
                **_build_phone_state_payload(current_state),
            }
        )
        status_code = 200 if "error" not in res_data else 400
        return JSONResponse(
            {
                "ok": "error" not in res_data,
                "mode": "direct",
                **res_data,
            },
            status_code=status_code,
        )

    await broadcast_to_m5("ask_confirm", state)
    await broadcast_to_phones(
        {
            "event": "state_sync",
            **_build_phone_state_payload(state),
        }
    )
    return JSONResponse(
        {
            "ok": True,
            "mode": "core_s3",
            "status": state["status"],
            "video_id": state["video_id"],
            "title": state["title"],
            "m5_prompt": state["prompt_message"],
            "connected_m5_devices": len(connected_m5_clients),
            "connected_phone_players": len(connected_phone_clients),
        }
    )


async def handle_library_page(request: Request) -> HTMLResponse:
    """Web UI for managing the saved YouTube recipe library, categories, subtitle status, and connecting videos."""
    html = """<!DOCTYPE html>
<html lang="zh-Hant">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <meta name="theme-color" content="#2563eb" />
  <link rel="manifest" href="/manifest.webmanifest" />
  <link rel="icon" type="image/png" href="/icons/icon-192.png" />
  <link rel="apple-touch-icon" href="/icons/icon-192.png" />
  <title>YesChef — YouTube 食譜影片資料庫</title>
  <style>
    :root { --bg: #f8fafc; --card: #ffffff; --text: #0f172a; --muted: #64748b; --border: #e2e8f0; --primary: #2563eb; --accent: #ef4444; --green: #10b981; --amber: #f59e0b; }
    * { box-sizing: border-box; }
    body { font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; max-width: 960px; margin: 0 auto; padding: 16px; background: var(--bg); color: var(--text); }
    .card { background: var(--card); border-radius: 12px; padding: 18px; margin-bottom: 16px; box-shadow: 0 2px 8px rgba(0,0,0,0.05); border: 1px solid var(--border); }
    h1 { font-size: 1.3rem; margin: 0 0 8px 0; }
    h2 { font-size: 1.05rem; margin: 0 0 12px 0; }
    .form-grid { display: grid; grid-template-columns: 1fr 180px; gap: 10px; }
    @media (max-width: 640px) { .form-grid { grid-template-columns: 1fr; } }
    input[type="text"], select { width: 100%; padding: 10px 12px; border: 1px solid #cbd5e1; border-radius: 8px; font-size: 0.95rem; background: #fff; }
    button { padding: 9px 14px; border: none; border-radius: 8px; font-size: 0.9rem; font-weight: 600; cursor: pointer; }
    .btn-primary { background: var(--primary); color: #fff; }
    .btn-core { background: var(--accent); color: #fff; }
    .btn-direct { background: var(--green); color: #fff; }
    .btn-ghost { background: #f1f5f9; color: var(--text); }
    .btn-danger { background: #fee2e2; color: #b91c1c; }
    .filters { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; margin-bottom: 12px; }
    .pill { padding: 6px 12px; border-radius: 999px; background: #f1f5f9; color: var(--text); font-size: 0.85rem; font-weight: 600; cursor: pointer; border: 1px solid transparent; }
    .pill.active { background: #dbeafe; color: #1d4ed8; border-color: #93c5fd; }
    .video-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(280px, 1fr)); gap: 14px; }
    .video-card { background: #fff; border: 1px solid var(--border); border-radius: 12px; display: flex; flex-direction: column; position: relative; }
    .thumb { width: 100%; aspect-ratio: 16/9; object-fit: cover; background: #0f172a; border-radius: 11px 11px 0 0; }
    .video-body { padding: 14px; flex: 1; display: flex; flex-direction: column; gap: 8px; }
    .video-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 8px; }
    .video-title { font-weight: 700; font-size: 0.98rem; line-height: 1.35; flex: 1; }
    .card-menu-wrap { position: relative; flex-shrink: 0; }
    .card-menu-btn { width: 30px; height: 30px; padding: 0; border-radius: 8px; background: #f1f5f9; color: #334155; font-size: 1.1rem; line-height: 1; display: inline-flex; align-items: center; justify-content: center; }
    .card-menu-btn:hover { background: #e2e8f0; }
    .card-menu-pop { position: absolute; right: 0; top: 34px; min-width: 152px; background: #fff; border: 1px solid var(--border); border-radius: 10px; box-shadow: 0 10px 25px rgba(15,23,42,0.16); padding: 6px; display: none; z-index: 40; }
    .card-menu-pop.open { display: flex; flex-direction: column; gap: 2px; }
    .card-menu-item { width: 100%; text-align: left; background: transparent; color: var(--text); padding: 8px 10px; border-radius: 7px; font-size: 0.84rem; font-weight: 600; }
    .card-menu-item:hover { background: #f1f5f9; }
    .card-menu-item.danger { color: #b91c1c; }
    .card-menu-item.danger:hover { background: #fee2e2; }
    .video-title a { color: inherit; text-decoration: none; }
    .video-title a:hover { text-decoration: underline; }
    .meta { font-size: 0.82rem; color: var(--muted); }
    .badges { display: flex; flex-wrap: wrap; gap: 6px; }
    .badge { display: inline-flex; align-items: center; gap: 4px; padding: 3px 8px; border-radius: 6px; font-size: 0.78rem; font-weight: 600; }
    .badge-cat { background: #e0e7ff; color: #3730a3; }
    .badge-manual { background: #dcfce7; color: #166534; }
    .badge-auto { background: #fef3c7; color: #92400e; }
    .badge-none { background: #fee2e2; color: #991b1b; }
    .badge-desc { background: #f1f5f9; color: #334155; }
    .actions { display: flex; flex-wrap: wrap; gap: 6px; margin-top: auto; padding-top: 8px; border-top: 1px solid #f1f5f9; }
    .actions button { font-size: 0.8rem; padding: 7px 10px; }
    .status-bar { display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 8px; font-size: 0.9rem; }
    .toast { position: fixed; bottom: 18px; right: 18px; background: #0f172a; color: #fff; padding: 10px 16px; border-radius: 10px; font-size: 0.9rem; display: none; z-index: 50; box-shadow: 0 8px 20px rgba(0,0,0,0.2); }
  </style>
</head>
<body>
  <div class="yc-topbar">
    <button class="yc-menu-btn" onclick="ycToggleDrawer(true)" aria-label="開啟選單">☰</button>
    <span class="yc-topbar-title">📚 YouTube 食譜影片資料庫</span>
  </div>
  __YC_NAV_DRAWER__

  <div class="card status-bar" id="activeStatus">
    <span>目前串接狀態：讀取中...</span>
  </div>

  <div class="card">
    <h2>➕ 預先存入 YouTube 食譜影片（自動偵測字幕）</h2>
    <div class="form-grid" style="margin-bottom: 10px;">
      <input id="newUrl" type="text" placeholder="貼上 YouTube 連結或 11 碼影片 ID..." />
      <select id="newCategory">
        <option value="家常菜">家常菜</option>
        <option value="肉類料理">肉類料理</option>
        <option value="海鮮料理">海鮮料理</option>
        <option value="湯品">湯品</option>
        <option value="麵飯主食">麵飯主食</option>
        <option value="甜點烘焙">甜點烘焙</option>
        <option value="異國料理">異國料理</option>
        <option value="快速料理">快速料理</option>
        <option value="未分類">未分類</option>
        <option value="__custom__">＋ 自訂分類...</option>
      </select>
    </div>
    <div class="form-grid" style="margin-bottom: 10px;">
      <input id="newNotes" type="text" placeholder="備註（選填，例如：免烤箱、20 分鐘上桌）" />
      <input id="customCategory" type="text" placeholder="輸入自訂分類名稱" style="display:none;" />
    </div>
    <button class="btn-primary" id="addBtn" onclick="addVideo()">存入資料庫並檢查字幕</button>
  </div>

  <div class="card">
    <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:10px; margin-bottom:10px;">
      <h2 style="margin:0;">📂 影片清單與篩選 <span id="statsLabel" style="font-size:0.85rem;color:var(--muted);font-weight:500;"></span></h2>
      <input id="searchInput" type="text" placeholder="搜尋標題、頻道、備註..." style="max-width:240px;" oninput="debouncedLoad()" />
    </div>
    <div class="filters" id="categoryFilters"></div>
    <div class="filters">
      <span style="font-size:0.85rem;color:var(--muted);font-weight:600;">字幕狀態：</span>
      <span class="pill active" data-sub="all" onclick="setSubFilter('all', this)">全部</span>
      <span class="pill" data-sub="with_subtitles" onclick="setSubFilter('with_subtitles', this)">✅ 有字幕</span>
      <span class="pill" data-sub="manual_only" onclick="setSubFilter('manual_only', this)">🧑 人工字幕</span>
      <span class="pill" data-sub="auto_only" onclick="setSubFilter('auto_only', this)">🤖 自動字幕</span>
      <span class="pill" data-sub="no_subtitles" onclick="setSubFilter('no_subtitles', this)">❌ 無字幕</span>
    </div>
    <div class="video-grid" id="videoGrid">讀取中...</div>
  </div>

  <div class="toast" id="toast"></div>

  <!-- Cooking Notes Modal -->
  <div id="notesModal" style="display:none;position:fixed;inset:0;background:rgba(15,23,42,0.55);z-index:60;align-items:center;justify-content:center;padding:16px;">
    <div style="background:#fff;border-radius:14px;max-width:560px;width:100%;max-height:86vh;display:flex;flex-direction:column;overflow:hidden;box-shadow:0 20px 45px rgba(0,0,0,0.25);">
      <div style="padding:14px 18px;border-bottom:1px solid #e2e8f0;display:flex;justify-content:space-between;align-items:center;gap:10px;">
        <div id="notesModalTitle" style="font-weight:700;font-size:1rem;">📝 做菜筆記</div>
        <button class="btn-ghost" onclick="closeNotesModal()" style="padding:5px 10px;">✕</button>
      </div>
      <div style="padding:14px 18px;border-bottom:1px solid #f1f5f9;background:#f8fafc;">
        <div style="display:flex;gap:8px;margin-bottom:8px;">
          <input id="noteContentInput" type="text" placeholder="寫下這次做的心得、火候或調味調整..." style="flex:1;" />
          <input id="noteTsInput" type="text" placeholder="時間 (如 02:30)" style="width:120px;" />
        </div>
        <button class="btn-primary" onclick="submitLibraryNote()">➕ 新增筆記到此食譜</button>
      </div>
      <div id="notesListBox" style="padding:14px 18px;overflow-y:auto;flex:1;display:flex;flex-direction:column;gap:8px;">讀取中...</div>
    </div>
  </div>

  <script>
    const baseHeaders = {'Content-Type': 'application/json', 'ngrok-skip-browser-warning': 'true'};
    let currentCategory = 'all';
    let currentSubFilter = 'all';
    let searchTimer = null;

    document.getElementById('newCategory').addEventListener('change', (e) => {
      document.getElementById('customCategory').style.display = e.target.value === '__custom__' ? 'block' : 'none';
    });

    function showToast(msg) {
      const el = document.getElementById('toast');
      el.textContent = msg;
      el.style.display = 'block';
      setTimeout(() => { el.style.display = 'none'; }, 3200);
    }

    function escapeHtml(str) {
      return String(str || '').replace(/[&<>"']/g, s => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[s]));
    }

    function subtitleBadge(v) {
      const langs = (v.subtitle_languages || []).slice(0, 3).join(', ');
      const langTxt = langs ? ` (${escapeHtml(langs)})` : '';
      if (v.subtitle_type === 'manual') return `<span class="badge badge-manual">✅ 人工字幕${langTxt}</span>`;
      if (v.subtitle_type === 'auto') return `<span class="badge badge-auto">🤖 自動字幕${langTxt}</span>`;
      return `<span class="badge badge-none">❌ 無字幕</span>`;
    }

    function setCatFilter(cat) {
      currentCategory = cat;
      loadLibrary();
    }

    function setSubFilter(sub, el) {
      currentSubFilter = sub;
      document.querySelectorAll('[data-sub]').forEach(p => p.classList.remove('active'));
      if (el) el.classList.add('active');
      loadLibrary();
    }

    function debouncedLoad() {
      clearTimeout(searchTimer);
      searchTimer = setTimeout(loadLibrary, 250);
    }

    async function refreshActiveStatus() {
      if (document.hidden) return;
      try {
        const res = await fetch('/api/m5/poll', {headers: baseHeaders});
        const data = await res.json();
        document.getElementById('activeStatus').innerHTML =
          `<div><b>目前串接狀態：</b> ${escapeHtml(data.status)} — ${escapeHtml(data.title || '尚未選擇食譜')}</div>` +
          `<div style="font-size:0.82rem;color:var(--muted);">${escapeHtml(data.prompt_message || '')}</div>`;
      } catch (e) {}
    }

    async function loadLibrary() {
      const q = document.getElementById('searchInput').value.trim();
      const params = new URLSearchParams();
      if (currentCategory && currentCategory !== 'all') params.set('category', currentCategory);
      if (currentSubFilter && currentSubFilter !== 'all') params.set('subtitle', currentSubFilter);
      if (q) params.set('q', q);

      const res = await fetch('/api/library?' + params.toString(), {headers: baseHeaders});
      const data = await res.json();

      const stats = data.stats || {};
      document.getElementById('statsLabel').textContent =
        `(共 ${stats.total || 0} 部 ｜ ✅ 有字幕 ${stats.with_subtitles || 0} ｜ ❌ 無字幕 ${stats.no_subtitles || 0})`;

      const catBox = document.getElementById('categoryFilters');
      let catHtml = `<span style="font-size:0.85rem;color:var(--muted);font-weight:600;">分類：</span>`;
      catHtml += `<span class="pill ${currentCategory === 'all' ? 'active' : ''}" onclick="setCatFilter('all')">全部 (${stats.total || 0})</span>`;
      (data.categories || []).forEach(c => {
        const active = currentCategory === c.category ? 'active' : '';
        catHtml += `<span class="pill ${active}" onclick="setCatFilter('${escapeHtml(c.category)}')">${escapeHtml(c.category)} (${c.count})</span>`;
      });
      catBox.innerHTML = catHtml;

      const grid = document.getElementById('videoGrid');
      const videos = data.videos || [];
      if (!videos.length) {
        grid.innerHTML = `<div style="color:var(--muted);padding:12px 0;">目前沒有符合條件的影片，請在上方貼上 YouTube 連結加入資料庫。</div>`;
        return;
      }

      grid.innerHTML = videos.map(v => `
        <div class="video-card">
          <img class="thumb" src="${escapeHtml(v.thumbnail_url)}" alt="${escapeHtml(v.title)}" loading="lazy" />
          <div class="video-body">
            <div class="video-head">
              <div class="video-title"><a href="${escapeHtml(v.url)}" target="_blank">${escapeHtml(v.title)}</a></div>
              <div class="card-menu-wrap" onclick="event.stopPropagation()">
                <button class="card-menu-btn" onclick="toggleCardMenu('${escapeHtml(v.video_id)}')" title="影片選項" aria-label="影片選項">⋯</button>
                <div class="card-menu-pop" id="cmenu-${escapeHtml(v.video_id)}">
                  <button class="card-menu-item" onclick="closeAllCardMenus(); recheckSubtitles('${escapeHtml(v.video_id)}')">🔄 重新偵測字幕</button>
                  <button class="card-menu-item" onclick="closeAllCardMenus(); editCategory('${escapeHtml(v.video_id)}', '${escapeHtml(v.category)}')">🏷️ 修改分類</button>
                  <button class="card-menu-item danger" onclick="closeAllCardMenus(); deleteVideo('${escapeHtml(v.video_id)}')">🗑️ 刪除影片</button>
                </div>
              </div>
            </div>
            <div class="meta">${escapeHtml(v.channel || '未知頻道')} · ${escapeHtml(v.video_id)}</div>
            <div class="badges">
              <span class="badge badge-cat">🏷️ ${escapeHtml(v.category)}</span>
              ${subtitleBadge(v)}
              <span class="badge badge-desc">📝 ${v.cooking_note_count || 0} 則筆記</span>
              ${v.has_description_recipe ? '<span class="badge badge-desc">📄 資訊欄有說明</span>' : ''}
            </div>
            ${v.notes ? `<div class="meta">📌 ${escapeHtml(v.notes)}</div>` : ''}
            <div class="actions">
              <button class="btn-direct" style="flex:1;padding:10px 14px;font-size:0.9rem;" onclick="connectVideo('${escapeHtml(v.video_id)}', 'direct')">⚡ 直接串接</button>
              <button class="btn-ghost" style="padding:10px 14px;font-size:0.88rem;" onclick="openNotesModal('${escapeHtml(v.video_id)}', '${escapeHtml(v.title)}')" title="做菜筆記">📝 筆記</button>
            </div>
          </div>
        </div>
      `).join('');
    }

    async function addVideo() {
      const url = document.getElementById('newUrl').value.trim();
      const selCat = document.getElementById('newCategory').value;
      const category = selCat === '__custom__'
        ? (document.getElementById('customCategory').value.trim() || '未分類')
        : selCat;
      const notes = document.getElementById('newNotes').value.trim();
      if (!url) { showToast('請先輸入 YouTube 連結'); return; }

      const btn = document.getElementById('addBtn');
      btn.disabled = true;
      btn.textContent = '儲存與偵測字幕中...';
      try {
        const res = await fetch('/api/library', {
          method: 'POST',
          headers: baseHeaders,
          body: JSON.stringify({url, category, notes})
        });
        const data = await res.json();
        if (!data.ok) {
          showToast('❌ ' + (data.error || '存入失敗'));
        } else {
          document.getElementById('newUrl').value = '';
          document.getElementById('newNotes').value = '';
          const subText = data.video.has_subtitles ? '有字幕' : '無字幕';
          showToast(`✅ 已存入《${data.video.title}》（${subText}）`);
          loadLibrary();
        }
      } finally {
        btn.disabled = false;
        btn.textContent = '存入資料庫並檢查字幕';
      }
    }

    async function connectVideo(videoId, mode) {
      showToast(mode === 'direct' ? '⚡ 正在直接串接食譜...' : '📺 正在傳送至 M5Stack CoreS3...');
      const res = await fetch(`/api/library/${encodeURIComponent(videoId)}/connect`, {
        method: 'POST',
        headers: baseHeaders,
        body: JSON.stringify({mode})
      });
      const data = await res.json();
      if (data.ok) {
        showToast(mode === 'direct' ? '✅ 已直接串接完成！' : '✅ 已推播至 CoreS3 等待確認！');
      } else {
        showToast('❌ 串接失敗：' + (data.error || '未知錯誤'));
      }
      function closeAllCardMenus() {
      document.querySelectorAll('.card-menu-pop.open').forEach(el => el.classList.remove('open'));
    }

    function toggleCardMenu(videoId) {
      const target = document.getElementById('cmenu-' + videoId);
      if (!target) return;
      const isOpen = target.classList.contains('open');
      closeAllCardMenus();
      if (!isOpen) target.classList.add('open');
    }

    document.addEventListener('click', closeAllCardMenus);

    refreshActiveStatus();
    }

    async function recheckSubtitles(videoId) {
      showToast('🔄 重新檢查字幕中...');
      const res = await fetch(`/api/library/${encodeURIComponent(videoId)}/check-subtitles`, {
        method: 'POST',
        headers: baseHeaders
      });
      const data = await res.json();
      if (data.ok) {
        showToast(data.video.has_subtitles ? '✅ 偵測到字幕！' : '❌ 此影片目前無字幕');
        loadLibrary();
      }
    }

    async function editCategory(videoId, currentCat) {
      const nextCat = prompt('請輸入新的分類名稱：', currentCat);
      if (nextCat === null) return;
      const res = await fetch(`/api/library/${encodeURIComponent(videoId)}`, {
        method: 'PATCH',
        headers: baseHeaders,
        body: JSON.stringify({category: nextCat})
      });
      const data = await res.json();
      if (data.ok) {
        showToast(`🏷️ 已更新分類為「${data.video.category}」`);
        loadLibrary();
      }
    }

    async function deleteVideo(videoId) {
      if (!confirm('確定要從資料庫移除這部影片嗎？')) return;
      const res = await fetch(`/api/library/${encodeURIComponent(videoId)}`, {
        method: 'DELETE',
        headers: baseHeaders
      });
      const data = await res.json();
      if (data.ok) {
        showToast('🗑️ 已移除影片');
        loadLibrary();
      }
    }

    let activeNotesVideoId = null;

    function sourceLabel(src) {
      if (src === 'xiaozhi_voice') return '🗣️ 小智語音';
      if (src === 'phone_player') return '📱 播放器';
      return '💻 網頁';
    }

    async function openNotesModal(videoId, title) {
      activeNotesVideoId = videoId;
      document.getElementById('notesModalTitle').textContent = `📝 做菜筆記 — ${title}`;
      document.getElementById('notesModal').style.display = 'flex';
      await loadVideoNotes();
    }

    function closeNotesModal() {
      document.getElementById('notesModal').style.display = 'none';
      activeNotesVideoId = null;
    }

    async function loadVideoNotes() {
      if (!activeNotesVideoId) return;
      const box = document.getElementById('notesListBox');
      const res = await fetch(`/api/library/${encodeURIComponent(activeNotesVideoId)}/notes`, {headers: baseHeaders});
      const data = await res.json();
      const notes = data.notes || [];
      if (!notes.length) {
        box.innerHTML = `<div style="color:var(--muted);text-align:center;padding:18px 0;">這道食譜還沒有做菜筆記。可在上方輸入，或直接對小智說「幫我記筆記...」。</div>`;
        return;
      }
      box.innerHTML = notes.map(n => `
        <div style="border:1px solid #e2e8f0;border-radius:10px;padding:10px 12px;background:#fff;">
          <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;margin-bottom:6px;font-size:0.78rem;color:#64748b;">
            <div>
              <span>${sourceLabel(n.source)}</span>
              ${n.video_timestamp ? `<a href="/player?t=${Math.floor(n.video_timestamp_sec || 0)}" style="margin-left:6px;background:#dbeafe;color:#1d4ed8;padding:2px 6px;border-radius:4px;font-weight:700;text-decoration:none;" title="在播放器跳至此時間點">⏱ ${escapeHtml(n.video_timestamp)}</a>` : ''}
              <span style="margin-left:6px;">${escapeHtml(n.created_at_display || '')}</span>
            </div>
            <button class="btn-danger" onclick="deleteLibraryNote(${n.id})" style="padding:3px 8px;font-size:0.75rem;">刪除</button>
          </div>
          <div style="font-size:0.93rem;line-height:1.45;color:#0f172a;">${escapeHtml(n.content)}</div>
        </div>
      `).join('');
    }

    async function submitLibraryNote() {
      if (!activeNotesVideoId) return;
      const content = document.getElementById('noteContentInput').value.trim();
      const ts = document.getElementById('noteTsInput').value.trim();
      if (!content) { showToast('請先輸入筆記內容'); return; }
      const res = await fetch(`/api/library/${encodeURIComponent(activeNotesVideoId)}/notes`, {
        method: 'POST',
        headers: baseHeaders,
        body: JSON.stringify({content, video_timestamp: ts, source: 'library_web'})
      });
      const data = await res.json();
      if (data.ok) {
        document.getElementById('noteContentInput').value = '';
        document.getElementById('noteTsInput').value = '';
        showToast('✅ 已新增做菜筆記');
        await loadVideoNotes();
        loadLibrary();
      } else {
        showToast('❌ ' + (data.error || '新增失敗'));
      }
    }

    async function deleteLibraryNote(noteId) {
      if (!activeNotesVideoId) return;
      const res = await fetch(`/api/library/${encodeURIComponent(activeNotesVideoId)}/notes/${noteId}`, {
        method: 'DELETE',
        headers: baseHeaders
      });
      const data = await res.json();
      if (data.ok) {
        showToast('🗑️ 已刪除筆記');
        await loadVideoNotes();
        loadLibrary();
      }
    }

    function closeAllCardMenus() {
      document.querySelectorAll('.card-menu-pop.open').forEach(el => el.classList.remove('open'));
    }

    function toggleCardMenu(videoId) {
      const target = document.getElementById('cmenu-' + videoId);
      if (!target) return;
      const isOpen = target.classList.contains('open');
      closeAllCardMenus();
      if (!isOpen) target.classList.add('open');
    }

    document.addEventListener('click', closeAllCardMenus);

    refreshActiveStatus();
    loadLibrary();
    setInterval(refreshActiveStatus, 15000);
  </script>
</body>
</html>"""
    return HTMLResponse(html.replace("__YC_NAV_DRAWER__", _render_nav_drawer("/library", dark=False)))


async def handle_index_page(request: Request) -> HTMLResponse:
    """
    Built-in mobile share & M5Stack CoreS3 web test panel so the user can test from any phone browser.
    """
    html = """<!DOCTYPE html>
<html lang="zh-Hant">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <meta name="theme-color" content="#2563eb" />
  <link rel="manifest" href="/manifest.webmanifest" />
  <link rel="icon" type="image/png" href="/icons/icon-192.png" />
  <link rel="apple-touch-icon" href="/icons/icon-192.png" />
  <title>YesChef — 手機食譜分享 & M5Stack CoreS3 控制台</title>
  <style>
    body { font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; max-width: 640px; margin: 24px auto; padding: 0 16px; background: #f8fafc; color: #0f172a; }
    .card { background: #fff; border-radius: 12px; padding: 20px; margin-bottom: 16px; box-shadow: 0 2px 8px rgba(0,0,0,0.06); }
    h1 { font-size: 1.25rem; margin-top: 0; }
    input[type="text"] { width: 100%; padding: 10px 12px; border: 1px solid #cbd5e1; border-radius: 8px; font-size: 1rem; box-sizing: border-box; margin-bottom: 12px; }
    button, .btn-link { display: inline-block; text-decoration: none; padding: 10px 16px; border: none; border-radius: 8px; font-size: 0.95rem; font-weight: 600; cursor: pointer; margin-right: 8px; margin-bottom: 6px; }
    .btn-primary { background: #ef4444; color: white; }
    .btn-player { background: #2563eb; color: white; }
    .btn-yes { background: #10b981; color: white; }
    .btn-no { background: #64748b; color: white; }
    pre { background: #1e293b; color: #f8fafc; padding: 12px; border-radius: 8px; overflow-x: auto; font-size: 0.85rem; }
  </style>
</head>
<body>
  <div class="yc-topbar">
    <button class="yc-menu-btn" onclick="ycToggleDrawer(true)" aria-label="開啟選單">☰</button>
    <span class="yc-topbar-title">🏠 YesChef 控制台</span>
  </div>
  __YC_NAV_DRAWER__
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
    <h1>3. 測試驅動手機影片跳至指定秒數</h1>
    <input id="seekSec" type="text" placeholder="輸入秒數 (例如 139)" value="139" />
    <button class="btn-player" onclick="testSeek()">⏩ 推播跳轉至手機 (/api/phone/control)</button>
  </div>
  <div class="card">
    <h1>伺服器回應紀錄</h1>
    <pre id="logBox">等待操作...</pre>
  </div>
  <script>
    const baseHeaders = {'Content-Type': 'application/json', 'ngrok-skip-browser-warning': 'true'};
    async function refreshStatus() {
      if (document.hidden) return;
      const res = await fetch('/api/m5/poll', {headers: baseHeaders});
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
        headers: baseHeaders,
        body: JSON.stringify({url})
      });
      const data = await res.json();
      document.getElementById('logBox').textContent = JSON.stringify(data, null, 2);
      refreshStatus();
    }
    async function confirmRecipe(accept) {
      const res = await fetch('/api/m5/confirm', {
        method: 'POST',
        headers: baseHeaders,
        body: JSON.stringify({accept})
      });
      const data = await res.json();
      document.getElementById('logBox').textContent = JSON.stringify(data, null, 2);
      refreshStatus();
    }
    async function testSeek() {
      const seconds = Number(document.getElementById('seekSec').value || 0);
      const res = await fetch('/api/phone/control', {
        method: 'POST',
        headers: baseHeaders,
        body: JSON.stringify({action: 'seek', seconds, label: `控制台測試跳轉 (${seconds}s)`})
      });
      const data = await res.json();
      document.getElementById('logBox').textContent = JSON.stringify(data, null, 2);
    }
    refreshStatus();
    setInterval(refreshStatus, 15000);
  </script>
</body>
</html>"""
    return HTMLResponse(html.replace("__YC_NAV_DRAWER__", _render_nav_drawer("/", dark=False)))


_PWA_ICON_CACHE: Dict[int, bytes] = {}


def _generate_yeschef_png(size: int) -> bytes:
    """Generate a crisp YesChef PNG icon (192x192 / 512x512) using stdlib zlib + struct."""
    if size in _PWA_ICON_CACHE:
        return _PWA_ICON_CACHE[size]

    def _chunk(chunk_type: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(chunk_type + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + chunk_type + data + struct.pack(">I", crc)

    raw_rows = bytearray()
    radius = size * 0.22
    cx, cy = size * 0.5, size * 0.5
    play_left = size * 0.38
    play_right = size * 0.68
    play_top = size * 0.32
    play_bottom = size * 0.68

    for y in range(size):
        raw_rows.append(0)  # filter type 0
        for x in range(size):
            # Rounded square mask
            dx = max(0.0, abs(x - cx) - (cx - radius))
            dy = max(0.0, abs(y - cy) - (cy - radius))
            in_badge = (dx * dx + dy * dy) <= (radius * radius)
            if not in_badge:
                raw_rows.extend((0, 0, 0, 0))
                continue

            # White play triangle inside badge
            in_triangle = False
            if play_left <= x <= play_right:
                progress = (x - play_left) / (play_right - play_left)
                half_h = (play_bottom - play_top) * 0.5 * (1.0 - progress)
                if abs(y - cy) <= half_h:
                    in_triangle = True

            if in_triangle:
                raw_rows.extend((255, 255, 255, 255))
            else:
                # Smooth blue-to-indigo gradient (#2563eb -> #1d4ed8)
                t = (x + y) / (2.0 * size)
                r = int(37 * (1 - t) + 29 * t)
                g = int(99 * (1 - t) + 78 * t)
                b = int(235 * (1 - t) + 216 * t)
                raw_rows.extend((r, g, b, 255))

    ihdr = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    idat = zlib.compress(bytes(raw_rows), level=6)
    png_bytes = b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", idat) + _chunk(b"IEND", b"")
    _PWA_ICON_CACHE[size] = png_bytes
    return png_bytes


async def handle_pwa_manifest(request: Request) -> Response:
    """Serve Web App Manifest so Chrome can install YesChef (/library) as a standalone PWA."""
    manifest = {
        "id": "/library",
        "name": "YesChef 食譜影片資料庫",
        "short_name": "YesChef",
        "description": "YouTube 食譜影片資料庫、做菜筆記與小智語音同步播放器",
        "start_url": "/library",
        "scope": "/",
        "display": "standalone",
        "orientation": "any",
        "background_color": "#f8fafc",
        "theme_color": "#2563eb",
        "icons": [
            {
                "src": "/icons/icon-192.png",
                "sizes": "192x192",
                "type": "image/png",
                "purpose": "any maskable",
            },
            {
                "src": "/icons/icon-512.png",
                "sizes": "512x512",
                "type": "image/png",
                "purpose": "any maskable",
            },
        ],
    }
    return Response(
        content=json.dumps(manifest, ensure_ascii=False, indent=2),
        media_type="application/manifest+json",
    )


async def handle_pwa_sw(request: Request) -> Response:
    """Serve minimal Service Worker required for Chrome PWA installability."""
    sw_js = """const CACHE_NAME = 'yeschef-pwa-v1';

self.addEventListener('install', (event) => {
  self.skipWaiting();
});

self.addEventListener('activate', (event) => {
  event.waitUntil(self.clients.claim());
});

self.addEventListener('fetch', (event) => {
  if (event.request.method !== 'GET') return;
  event.respondWith(
    fetch(event.request).catch(() => caches.match(event.request))
  );
});
"""
    return Response(
        content=sw_js,
        media_type="application/javascript",
        headers={"Service-Worker-Allowed": "/"},
    )


async def handle_pwa_icon_192(request: Request) -> Response:
    return Response(
        content=_generate_yeschef_png(192),
        media_type="image/png",
        headers={"Cache-Control": "public, max-age=86400"},
    )


async def handle_pwa_icon_512(request: Request) -> Response:
    return Response(
        content=_generate_yeschef_png(512),
        media_type="image/png",
        headers={"Cache-Control": "public, max-age=86400"},
    )


routes = [
    Route("/", endpoint=handle_index_page, methods=["GET"]),
    Route("/library", endpoint=handle_library_page, methods=["GET"]),
    Route("/player", endpoint=handle_player_page, methods=["GET"]),
    Route("/manifest.webmanifest", endpoint=handle_pwa_manifest, methods=["GET"]),
    Route("/sw.js", endpoint=handle_pwa_sw, methods=["GET"]),
    Route("/icons/icon-192.png", endpoint=handle_pwa_icon_192, methods=["GET"]),
    Route("/icons/icon-512.png", endpoint=handle_pwa_icon_512, methods=["GET"]),
    Route("/api/share", endpoint=handle_share_recipe, methods=["POST"]),
    Route("/api/library", endpoint=handle_library_list, methods=["GET"]),
    Route("/api/library", endpoint=handle_library_add, methods=["POST"]),
    Route("/api/library/{video_id}", endpoint=handle_library_update, methods=["PATCH"]),
    Route("/api/library/{video_id}", endpoint=handle_library_delete, methods=["DELETE"]),
    Route("/api/library/{video_id}/check-subtitles", endpoint=handle_library_check_subtitles, methods=["POST"]),
    Route("/api/library/{video_id}/connect", endpoint=handle_library_connect, methods=["POST"]),
    Route("/api/library/{video_id}/notes", endpoint=handle_library_notes_list, methods=["GET"]),
    Route("/api/library/{video_id}/notes", endpoint=handle_library_notes_add, methods=["POST"]),
    Route("/api/library/{video_id}/notes/{note_id}", endpoint=handle_library_notes_delete, methods=["DELETE"]),
    Route("/api/m5/poll", endpoint=handle_m5_poll, methods=["GET"]),
    Route("/api/m5/confirm", endpoint=handle_m5_confirm, methods=["POST"]),
    WebSocketRoute("/api/m5/ws", endpoint=handle_m5_websocket),
    Route("/api/phone/state", endpoint=handle_phone_state, methods=["GET"]),
    Route("/api/phone/control", endpoint=handle_phone_control, methods=["POST"]),
    Route("/api/phone/playback", endpoint=handle_phone_playback, methods=["POST"]),
    WebSocketRoute("/api/phone/ws", endpoint=handle_phone_websocket),
]

app = Starlette(debug=False, routes=routes)


if __name__ == "__main__":
    host = os.getenv("YESCHEF_HOST", "0.0.0.0")
    port = int(os.getenv("YESCHEF_PORT", "8000"))
    print(f"🍳 YesChef Share & M5Stack CoreS3 Bridge Server starting on http://{host}:{port}")
    uvicorn.run(app, host=host, port=port)
