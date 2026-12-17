import json
import os
import tempfile
import time
from typing import Any, Dict, List, Optional

DEFAULT_STATE_FILE = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "active_recipe.json"
)


def _default_state() -> Dict[str, Any]:
    return {
        "status": "IDLE",  # IDLE | PENDING_CONFIRM | ACTIVE
        "video_id": None,
        "url": None,
        "title": None,
        "channel": None,
        "published_at": None,
        "description": None,
        "language": None,
        "language_code": None,
        "is_generated": None,
        "snippet_count": 0,
        "estimated_duration": None,
        "snippets": [],
        "timestamped_transcript": "",
        "full_text": "",
        "updated_at": time.time(),
        "prompt_message": "目前尚無分享的食譜影片。請先從手機分享 YouTube 食譜連結。",
        "player_command": {
            "seq": 0,
            "action": "none",
            "seconds": 0.0,
            "delta": 0.0,
            "label": "",
            "video_id": None,
            "issued_at": 0.0,
        },
        "playback_status": {
            "video_id": None,
            "current_time_sec": 0.0,
            "player_state": "idle",
            "updated_at": 0.0,
        },
    }


def get_state_file_path() -> str:
    return os.getenv("YESCHEF_STATE_FILE", DEFAULT_STATE_FILE)


def load_recipe_state() -> Dict[str, Any]:
    """Load the current shared recipe state from disk (or return default IDLE state)."""
    path = get_state_file_path()
    if not os.path.exists(path):
        return _default_state()
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
            state = _default_state()
            state.update(data)
            return state
    except Exception:
        return _default_state()


def save_recipe_state(state: Dict[str, Any]) -> Dict[str, Any]:
    """Atomically write the shared recipe state to disk so HTTP server and MCP server stay in sync."""
    path = get_state_file_path()
    state["updated_at"] = time.time()
    dir_name = os.path.dirname(path) or "."
    fd, tmp_path = tempfile.mkstemp(prefix=".active_recipe_", suffix=".json", dir=dir_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=2)
        os.replace(tmp_path, path)
    finally:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
    return state


def set_pending_recipe(
    video_id: str,
    url: str,
    title: Optional[str] = None,
    channel: Optional[str] = None,
    published_at: Optional[str] = None,
    description: Optional[str] = None,
) -> Dict[str, Any]:
    """Set state to PENDING_CONFIRM when the mobile phone shares a YouTube recipe link."""
    display_title = title or f"YouTube 影片 ({video_id})"
    state = _default_state()
    state.update(
        {
            "status": "PENDING_CONFIRM",
            "video_id": video_id,
            "url": url,
            "title": display_title,
            "channel": channel or "",
            "published_at": published_at or "",
            "description": description or "",
            "prompt_message": f"收到手機分享的食譜影片：《{display_title}》，是否串接資訊？",
        }
    )
    return save_recipe_state(state)


def set_active_recipe(
    video_id: str,
    url: str,
    metadata: Dict[str, Any],
    transcript_info: Dict[str, Any],
) -> Dict[str, Any]:
    """Set state to ACTIVE with full timestamped transcript after M5Stack CoreS3 or Xiaozhi confirms."""
    current = load_recipe_state()
    title = metadata.get("title") or current.get("title") or f"YouTube 影片 ({video_id})"
    channel = metadata.get("channel") or current.get("channel") or ""
    published_at = metadata.get("published_at") or current.get("published_at") or ""
    description = metadata.get("description") or current.get("description") or ""

    state = _default_state()
    prev_seq = int((current.get("player_command") or {}).get("seq", 0))
    state.update(
        {
            "status": "ACTIVE",
            "video_id": video_id,
            "url": url,
            "title": title,
            "channel": channel,
            "published_at": published_at,
            "description": description,
            "language": transcript_info.get("language"),
            "language_code": transcript_info.get("language_code"),
            "is_generated": transcript_info.get("is_generated"),
            "snippet_count": transcript_info.get("snippet_count", 0),
            "estimated_duration": transcript_info.get("estimated_duration"),
            "snippets": transcript_info.get("snippets", []),
            "timestamped_transcript": transcript_info.get("timestamped_transcript", ""),
            "full_text": transcript_info.get("full_text", ""),
            "prompt_message": f"已成功串接食譜影片：《{title}》，現在可以開始透過 YouTube MCP 對話詢問食譜內容！",
            "player_command": {
                "seq": prev_seq + 1,
                "action": "load",
                "seconds": 0.0,
                "delta": 0.0,
                "label": f"已載入影片：{title}",
                "video_id": video_id,
                "issued_at": time.time(),
            },
        }
    )
    return save_recipe_state(state)


def record_player_command(
    action: str,
    seconds: float = 0.0,
    delta: float = 0.0,
    label: str = "",
) -> Dict[str, Any]:
    """
    Persist a player control command (seek / pause / play / relative_seek) with an incrementing
    sequence number so mobile WebSocket and polling clients stay in sync across processes.
    """
    state = load_recipe_state()
    prev_cmd = state.get("player_command") or {}
    next_seq = int(prev_cmd.get("seq", 0)) + 1
    cmd = {
        "seq": next_seq,
        "action": action,
        "seconds": float(seconds),
        "delta": float(delta),
        "label": label,
        "video_id": state.get("video_id"),
        "issued_at": time.time(),
    }
    state["player_command"] = cmd
    save_recipe_state(state)
    return cmd


def update_playback_status(
    current_time_sec: float,
    player_state: str = "paused",
    video_id: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Persist the mobile player's current/stopped timestamp and playback state so Xiaozhi voice
    cooking notes can automatically bind to the exact paused/stopped video timestamp.
    """
    state = load_recipe_state()
    target_vid = video_id or state.get("video_id")
    playback = {
        "video_id": target_vid,
        "current_time_sec": max(0.0, float(current_time_sec or 0.0)),
        "player_state": (player_state or "paused").strip().lower(),
        "updated_at": time.time(),
    }
    state["playback_status"] = playback
    save_recipe_state(state)
    return playback


def clear_recipe_state(reason: str = "已取消串接食譜影片。") -> Dict[str, Any]:
    """Reset state back to IDLE."""
    state = _default_state()
    state["prompt_message"] = reason
    return save_recipe_state(state)


def search_snippets_in_active_recipe(query: str, context_window: int = 2) -> List[Dict[str, Any]]:
    """
    Search for keywords inside the ACTIVE recipe's transcript snippets and return matching
    timestamped segments with surrounding context lines.
    """
    state = load_recipe_state()
    snippets = state.get("snippets") or []
    if not snippets:
        return []

    keywords = [k.strip().lower() for k in query.split() if k.strip()]
    if not keywords:
        return snippets[:10]

    matched_indices = set()
    for idx, item in enumerate(snippets):
        text_lower = str(item.get("text", "")).lower()
        if any(kw in text_lower for kw in keywords):
            for offset in range(-context_window, context_window + 1):
                target = idx + offset
                if 0 <= target < len(snippets):
                    matched_indices.add(target)

    return [snippets[i] for i in sorted(matched_indices)]
