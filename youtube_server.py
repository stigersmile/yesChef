import json
import os
import re
from typing import Any, Dict, List, Optional
from urllib.parse import parse_qs, urlparse

from dotenv import load_dotenv
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
import requests
try:
    from mcp.server.mcpserver import MCPServer as FastMCP
except ImportError:
    from mcp.server.fastmcp import FastMCP
from youtube_transcript_api import YouTubeTranscriptApi

import recipe_state
import video_library

# Load environment variables from .env file
load_dotenv()

YOUTUBE_API_KEY = os.getenv("YOUTUBE_API_KEY")

# Initialize FastMCP server
mcp = FastMCP("youtube-mcp")


def get_youtube_service():
    """Create and return a YouTube Data API v3 service instance."""
    api_key = os.getenv("YOUTUBE_API_KEY") or YOUTUBE_API_KEY
    if not api_key or api_key == "your_actual_api_key_here":
        raise ValueError(
            "YOUTUBE_API_KEY is not set. Please set YOUTUBE_API_KEY in your .env file or environment variables."
        )
    return build("youtube", "v3", developerKey=api_key)


def extract_video_id(url_or_id: str) -> Optional[str]:
    """
    Extract the 11-character YouTube video ID from a URL or direct ID string.
    Returns None if the input does not match a known URL pattern or 11-char ID.
    """
    text = url_or_id.strip()

    # Direct 11-character video ID (no spaces or slashes)
    if re.fullmatch(r"[A-Za-z0-9_-]{11}", text):
        return text

    # Parse URL formats
    parsed = urlparse(text)
    if parsed.hostname in ("youtu.be", "www.youtu.be"):
        vid = parsed.path.lstrip("/").split("/")[0]
        if re.fullmatch(r"[A-Za-z0-9_-]{11}", vid):
            return vid

    if parsed.hostname and ("youtube.com" in parsed.hostname or "youtube-nocookie.com" in parsed.hostname):
        if parsed.path == "/watch":
            qs = parse_qs(parsed.query)
            if "v" in qs and re.fullmatch(r"[A-Za-z0-9_-]{11}", qs["v"][0]):
                return qs["v"][0]
        for prefix in ("/embed/", "/v/", "/shorts/", "/live/"):
            if parsed.path.startswith(prefix):
                vid = parsed.path[len(prefix) :].split("/")[0].split("?")[0]
                if re.fullmatch(r"[A-Za-z0-9_-]{11}", vid):
                    return vid

    # Regex fallback for URLs embedded in text (e.g., mobile share text with title + URL)
    match = re.search(
        r"(?:v=|youtu\.be/|embed/|shorts/|live/)([A-Za-z0-9_-]{11})",
        text,
    )
    if match:
        return match.group(1)

    return None


def format_timestamp(seconds: float) -> str:
    """Convert seconds into [HH:]MM:SS string format."""
    total_seconds = int(seconds)
    hours = total_seconds // 3600
    minutes = (total_seconds % 3600) // 60
    secs = total_seconds % 60
    if hours > 0:
        return f"{hours:02d}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def parse_timestamp_to_seconds(value: str) -> Optional[float]:
    """
    Parse a timestamp or second string into float seconds.
    Supports: '150', '150s', '02:30', '[02:30]', '01:02:30', '2分30秒', '2分', '45秒'.
    """
    raw = str(value or "").strip().strip("[]() ")
    if not raw:
        return None

    # Pure seconds: 150, 150.5, 150s, 150秒
    m_sec = re.fullmatch(r"(\d+(?:\.\d+)?)\s*(?:s|sec|secs|秒)?", raw, flags=re.IGNORECASE)
    if m_sec:
        return float(m_sec.group(1))

    # HH:MM:SS or MM:SS
    m_colon = re.fullmatch(r"(?:(\d{1,2}):)?(\d{1,2}):(\d{1,2}(?:\.\d+)?)", raw)
    if m_colon:
        hours = int(m_colon.group(1) or 0)
        minutes = int(m_colon.group(2))
        secs = float(m_colon.group(3))
        return hours * 3600 + minutes * 60 + secs

    # Spoken Chinese format: e.g. 1小時2分30秒 / 2分30秒 / 2分半
    m_zh = re.fullmatch(
        r"(?:(\d+)\s*(?:小時|時))?\s*(?:(\d+)\s*分(?:鐘)?)?\s*(?:(\d+(?:\.\d+)?)\s*秒?)?",
        raw,
    )
    if m_zh and any(m_zh.groups()):
        if "分" in raw or "時" in raw or "秒" in raw:
            hours = int(m_zh.group(1) or 0)
            minutes = int(m_zh.group(2) or 0)
            secs = float(m_zh.group(3) or 0.0)
            return hours * 3600 + minutes * 60 + secs

    return None


def _find_timestamp_for_query(query: str, state: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """
    Find the best matching timestamp (in seconds) for a keyword query from either:
    1. Transcript snippets (exact keyword match)
    2. Video description chapter lines (e.g. '2:19 電子墨水怎麼運作')
    """
    keywords = [k.strip().lower() for k in str(query).split() if k.strip()]
    if not keywords:
        return None

    for item in state.get("snippets") or []:
        text = str(item.get("text", ""))
        if any(kw in text.lower() for kw in keywords):
            start_sec = float(item.get("start", 0.0))
            return {
                "seconds": start_sec,
                "timestamp": item.get("timestamp") or format_timestamp(start_sec),
                "matched_line": text,
                "source": "transcript",
            }

    description = str(state.get("description") or "")
    for line in description.splitlines():
        line_clean = line.strip()
        if not line_clean:
            continue
        if any(kw in line_clean.lower() for kw in keywords):
            m_chap = re.search(r"(?:(\d{1,2}):)?(\d{1,2}):(\d{2})", line_clean)
            if m_chap:
                sec = parse_timestamp_to_seconds(m_chap.group(0))
                if sec is not None:
                    return {
                        "seconds": sec,
                        "timestamp": format_timestamp(sec),
                        "matched_line": line_clean,
                        "source": "description_chapter",
                    }

    return None


def _notify_bridge_player_command(cmd: Dict[str, Any]) -> bool:
    """
    Notify the local share_bridge_server.py HTTP endpoint so connected mobile WebSockets
    receive the player command in <50ms. Falls back silently to atomic file state if offline.
    """
    port = os.getenv("YESCHEF_PORT", "8000")
    bridge_url = os.getenv("YESCHEF_BRIDGE_URL", f"http://127.0.0.1:{port}")
    try:
        resp = requests.post(
            f"{bridge_url.rstrip('/')}/api/phone/control",
            json=cmd,
            timeout=1.5,
        )
        return resp.status_code == 200
    except Exception:
        return False


def fetch_video_metadata_optional(video_id: str) -> Dict[str, Any]:
    """
    Optionally fetch video metadata from YouTube Data API v3 if YOUTUBE_API_KEY is available.
    Falls back to oEmbed or empty metadata if no API key is configured.
    """
    try:
        youtube = get_youtube_service()
        vid_res = youtube.videos().list(id=video_id, part="snippet,statistics").execute()
        items = vid_res.get("items", [])
        if items:
            snippet = items[0].get("snippet", {})
            stats = items[0].get("statistics", {})
            return {
                "title": snippet.get("title", ""),
                "channel": snippet.get("channelTitle", ""),
                "published_at": snippet.get("publishedAt", ""),
                "description": snippet.get("description", ""),
                "view_count": stats.get("viewCount"),
                "like_count": stats.get("likeCount"),
            }
    except Exception:
        pass
    return {}


def _fetch_transcript_entries(video_id: str, preferred_languages: Optional[List[str]] = None) -> Dict[str, Any]:
    """
    Fetch transcript entries using youtube-transcript-api, compatible with both
    v1.0+ instance API and older v0.6.x static API.
    """
    langs = preferred_languages or ["zh-TW", "zh-Hant", "zh-Hans", "zh", "en", "en-US"]

    # Check if new youtube-transcript-api (v1.0+) instance methods exist
    api = YouTubeTranscriptApi()
    if hasattr(api, "fetch"):
        try:
            fetched = api.fetch(video_id, languages=langs)
            raw_snippets = [
                {"text": s.text, "start": s.start, "duration": s.duration}
                for s in fetched
            ]
            return {
                "language": getattr(fetched, "language", "unknown"),
                "language_code": getattr(fetched, "language_code", "unknown"),
                "is_generated": getattr(fetched, "is_generated", False),
                "snippets": raw_snippets,
            }
        except Exception:
            # Fallback to any available transcript language
            transcript_list = api.list(video_id)
            first_transcript = next(iter(transcript_list))
            fetched = first_transcript.fetch()
            raw_snippets = [
                {"text": s.text, "start": s.start, "duration": s.duration}
                for s in fetched
            ]
            return {
                "language": getattr(fetched, "language", "unknown"),
                "language_code": getattr(fetched, "language_code", "unknown"),
                "is_generated": getattr(fetched, "is_generated", False),
                "snippets": raw_snippets,
            }
    else:
        # Legacy v0.6.x API
        try:
            raw_snippets = YouTubeTranscriptApi.get_transcript(video_id, languages=langs)
            return {
                "language": "auto",
                "language_code": langs[0],
                "is_generated": False,
                "snippets": raw_snippets,
            }
        except Exception:
            transcript_list = YouTubeTranscriptApi.list_transcripts(video_id)
            first_transcript = next(iter(transcript_list))
            raw_snippets = first_transcript.fetch()
            return {
                "language": getattr(first_transcript, "language", "unknown"),
                "language_code": getattr(first_transcript, "language_code", "unknown"),
                "is_generated": getattr(first_transcript, "is_generated", False),
                "snippets": raw_snippets,
            }


def build_transcript_payload(video_id: str, video_metadata: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Fetch and format transcript payload for a given video_id."""
    metadata = video_metadata or fetch_video_metadata_optional(video_id)
    transcript_data = _fetch_transcript_entries(video_id)
    snippets = transcript_data["snippets"]

    formatted_lines = []
    full_text_parts = []
    normalized_snippets = []
    total_duration = 0.0

    for entry in snippets:
        start = float(entry.get("start", 0.0))
        duration = float(entry.get("duration", 0.0))
        text = str(entry.get("text", "")).replace("\n", " ").strip()
        timestamp = format_timestamp(start)
        formatted_lines.append(f"[{timestamp}] {text}")
        full_text_parts.append(text)
        normalized_snippets.append(
            {
                "timestamp": timestamp,
                "start": start,
                "duration": duration,
                "text": text,
            }
        )
        total_duration = max(total_duration, start + duration)

    return {
        "video_id": video_id,
        "url": f"https://www.youtube.com/watch?v={video_id}",
        "metadata": metadata,
        "language": transcript_data.get("language"),
        "language_code": transcript_data.get("language_code"),
        "is_generated": transcript_data.get("is_generated"),
        "snippet_count": len(snippets),
        "estimated_duration": format_timestamp(total_duration),
        "snippets": normalized_snippets,
        "full_text": " ".join(full_text_parts),
        "timestamped_transcript": "\n".join(formatted_lines),
    }


@mcp.tool()
def search_youtube_videos(search_term: str, num_videos: int = 5) -> str:
    """
    Search YouTube for videos based on a search term and return video metadata.

    Args:
        search_term: The query string to search for on YouTube.
        num_videos: Number of video results to return (default: 5, max: 50).

    Returns:
        JSON string containing video titles, channels, descriptions, URLs, and statistics.
    """
    num_videos = max(1, min(int(num_videos), 50))

    try:
        youtube = get_youtube_service()
        search_response = (
            youtube.search()
            .list(
                q=search_term,
                part="id,snippet",
                maxResults=num_videos,
                type="video",
            )
            .execute()
        )

        items = search_response.get("items", [])
        video_ids = [
            item["id"]["videoId"]
            for item in items
            if "id" in item and "videoId" in item["id"]
        ]

        stats_by_id: Dict[str, Dict[str, Any]] = {}
        if video_ids:
            videos_response = (
                youtube.videos()
                .list(
                    id=",".join(video_ids),
                    part="statistics,contentDetails",
                )
                .execute()
            )
            for v_item in videos_response.get("items", []):
                stats_by_id[v_item["id"]] = {
                    "statistics": v_item.get("statistics", {}),
                    "contentDetails": v_item.get("contentDetails", {}),
                }

        results = []
        for item in items:
            video_id = item.get("id", {}).get("videoId")
            if not video_id:
                continue
            snippet = item.get("snippet", {})
            extra = stats_by_id.get(video_id, {})
            stats = extra.get("statistics", {})
            content_details = extra.get("contentDetails", {})

            results.append(
                {
                    "video_id": video_id,
                    "title": snippet.get("title", ""),
                    "channel": snippet.get("channelTitle", ""),
                    "channel_id": snippet.get("channelId", ""),
                    "published_at": snippet.get("publishedAt", ""),
                    "description": snippet.get("description", ""),
                    "url": f"https://www.youtube.com/watch?v={video_id}",
                    "thumbnail": snippet.get("thumbnails", {}).get("high", {}).get("url", ""),
                    "duration": content_details.get("duration", ""),
                    "view_count": stats.get("viewCount"),
                    "like_count": stats.get("likeCount"),
                    "comment_count": stats.get("commentCount"),
                }
            )

        return json.dumps(
            {
                "search_term": search_term,
                "count": len(results),
                "videos": results,
            },
            ensure_ascii=False,
            indent=2,
        )

    except ValueError as e:
        return json.dumps({"error": str(e)}, ensure_ascii=False, indent=2)
    except HttpError as e:
        return json.dumps(
            {"error": f"YouTube API HTTP error: {e.reason}", "status_code": e.resp.status},
            ensure_ascii=False,
            indent=2,
        )
    except Exception as e:
        return json.dumps({"error": f"Unexpected error: {str(e)}"}, ensure_ascii=False, indent=2)


@mcp.tool()
def get_youtube_transcript(video_url_or_title: str) -> str:
    """
    Extract the full transcript with timestamps and metadata from a YouTube video.

    Args:
        video_url_or_title: A YouTube video URL, 11-character video ID, or video title/search term.

    Returns:
        JSON string containing video metadata, timestamped transcript lines, and full text.
    """
    video_id = extract_video_id(video_url_or_title)
    video_metadata: Dict[str, Any] = {}

    # If input is not a direct URL or 11-char ID, try searching by title via YouTube API
    if not video_id:
        try:
            youtube = get_youtube_service()
            search_res = (
                youtube.search()
                .list(q=video_url_or_title, part="id,snippet", maxResults=1, type="video")
                .execute()
            )
            items = search_res.get("items", [])
            if not items:
                return json.dumps(
                    {"error": f"No YouTube video found matching title: '{video_url_or_title}'"},
                    ensure_ascii=False,
                    indent=2,
                )
            video_id = items[0]["id"]["videoId"]
            snippet = items[0].get("snippet", {})
            video_metadata = {
                "title": snippet.get("title", ""),
                "channel": snippet.get("channelTitle", ""),
                "published_at": snippet.get("publishedAt", ""),
                "description": snippet.get("description", ""),
            }
        except Exception as e:
            return json.dumps(
                {
                    "error": (
                        f"Could not extract video ID from '{video_url_or_title}' and title search failed: {str(e)}"
                    )
                },
                ensure_ascii=False,
                indent=2,
            )

    try:
        payload = build_transcript_payload(video_id, video_metadata)
        # Keep backward-compatible output format
        result = {
            "video_id": payload["video_id"],
            "url": payload["url"],
            "metadata": payload["metadata"],
            "language": payload["language"],
            "language_code": payload["language_code"],
            "is_generated": payload["is_generated"],
            "snippet_count": payload["snippet_count"],
            "estimated_duration": payload["estimated_duration"],
            "full_text": payload["full_text"],
            "timestamped_transcript": payload["timestamped_transcript"],
        }
        return json.dumps(result, ensure_ascii=False, indent=2)

    except Exception as e:
        return json.dumps(
            {
                "video_id": video_id,
                "url": f"https://www.youtube.com/watch?v={video_id}",
                "error": f"Failed to retrieve transcript: {str(e)}",
            },
            ensure_ascii=False,
            indent=2,
        )


@mcp.tool()
def get_pending_or_active_recipe() -> str:
    """
    [YesChef / 小智食譜助手專用] 取得目前手機分享待確認 (PENDING_CONFIRM) 或已串接成功 (ACTIVE) 的 YouTube 食譜影片資訊與逐字稿。
    當使用者問「剛才手機分享了什麼食譜？」、「目前串接的是哪部影片？」、「這道菜需要什麼食材？」、「食譜步驟是什麼？」時優先呼叫此工具。

    Returns:
        JSON string describing the current recipe status (IDLE, PENDING_CONFIRM, or ACTIVE),
        metadata, and full timestamped transcript if ACTIVE.
    """
    state = recipe_state.load_recipe_state()
    status = state.get("status", "IDLE")

    if status == "PENDING_CONFIRM":
        return json.dumps(
            {
                "status": "PENDING_CONFIRM",
                "video_id": state.get("video_id"),
                "url": state.get("url"),
                "title": state.get("title"),
                "channel": state.get("channel"),
                "assistant_instruction": (
                    f"手機剛分享了一部食譜影片：《{state.get('title')}》。"
                    "請詢問使用者是否要串接這部食譜資訊？若使用者回答「好/是/確認串接」，請呼叫 confirm_recipe_connection(accept=True)。"
                ),
            },
            ensure_ascii=False,
            indent=2,
        )

    if status == "ACTIVE":
        return json.dumps(
            {
                "status": "ACTIVE",
                "video_id": state.get("video_id"),
                "url": state.get("url"),
                "title": state.get("title"),
                "channel": state.get("channel"),
                "estimated_duration": state.get("estimated_duration"),
                "language": state.get("language"),
                "snippet_count": state.get("snippet_count"),
                "description": state.get("description"),
                "timestamped_transcript": state.get("timestamped_transcript"),
            },
            ensure_ascii=False,
            indent=2,
        )

    return json.dumps(
        {
            "status": "IDLE",
            "message": state.get("prompt_message", "目前尚未串接任何食譜影片，請先從手機分享 YouTube 食譜連結。"),
        },
        ensure_ascii=False,
        indent=2,
    )


@mcp.tool()
def confirm_recipe_connection(accept: bool = True) -> str:
    """
    [YesChef / M5Stack CoreS3 小智語音確認專用] 確認或取消串接手機剛分享的 YouTube 食譜影片。
    當 M5Stack CoreS3 詢問「是否串接資訊」後，若使用者回答「是 / 好 / 確認串接」，請以 accept=True 呼叫此工具；
    若使用者回答「否 / 取消 / 不要」，請以 accept=False 呼叫此工具。

    Args:
        accept: True 表示確認串接並立即載入食譜逐字稿；False 表示取消串接。

    Returns:
        JSON string containing the updated status and recipe transcript data.
    """
    state = recipe_state.load_recipe_state()
    video_id = state.get("video_id")

    if not accept:
        cleared = recipe_state.clear_recipe_state("使用者已取消串接該食譜影片。")
        return json.dumps(
            {
                "status": cleared["status"],
                "message": cleared["prompt_message"],
            },
            ensure_ascii=False,
            indent=2,
        )

    if not video_id:
        return json.dumps(
            {
                "status": "IDLE",
                "error": "目前沒有待確認的手機分享食譜影片。請先從手機透過 HTTP POST 分享 YouTube 連結。",
            },
            ensure_ascii=False,
            indent=2,
        )

    try:
        existing_meta = {
            "title": state.get("title") or "",
            "channel": state.get("channel") or "",
            "published_at": state.get("published_at") or "",
            "description": state.get("description") or "",
        }
        if not existing_meta["channel"] and not existing_meta["description"]:
            fetched_meta = fetch_video_metadata_optional(video_id)
            existing_meta.update({k: v for k, v in fetched_meta.items() if v})

        try:
            payload = build_transcript_payload(video_id, existing_meta)
        except Exception as transcript_err:
            # Many cooking videos only have BGM + recipe details in the YouTube description
            if existing_meta.get("description"):
                payload = {
                    "video_id": video_id,
                    "url": f"https://www.youtube.com/watch?v={video_id}",
                    "metadata": existing_meta,
                    "language": "description-fallback",
                    "language_code": "zh",
                    "is_generated": False,
                    "snippet_count": 0,
                    "estimated_duration": None,
                    "snippets": [],
                    "full_text": existing_meta["description"],
                    "timestamped_transcript": f"[影片資訊欄食譜說明]\n{existing_meta['description']}",
                }
            else:
                raise transcript_err

        active_state = recipe_state.set_active_recipe(
            video_id=video_id,
            url=payload["url"],
            metadata=payload["metadata"],
            transcript_info=payload,
        )
        return json.dumps(
            {
                "status": "ACTIVE",
                "message": active_state["prompt_message"],
                "video_id": active_state["video_id"],
                "title": active_state["title"],
                "channel": active_state["channel"],
                "description": active_state["description"],
                "estimated_duration": active_state["estimated_duration"],
                "snippet_count": active_state["snippet_count"],
                "timestamped_transcript": active_state["timestamped_transcript"],
            },
            ensure_ascii=False,
            indent=2,
        )
    except Exception as e:
        return json.dumps(
            {
                "status": state.get("status"),
                "video_id": video_id,
                "error": f"串接食譜逐字稿失敗: {str(e)}",
            },
            ensure_ascii=False,
            indent=2,
        )


@mcp.tool()
def query_active_recipe_step(query: str) -> str:
    """
    [YesChef / 小智食譜對話專用] 在目前已經串接成功 (ACTIVE) 的食譜影片逐字稿中，搜尋特定步驟、食材、調味料、火候或時間軸。
    當使用者在料理過程中問「醬汁比例是多少？」、「牛肉要燉多久？」、「下一步是什麼？」時呼叫此工具。

    Args:
        query: 要查詢的料理關鍵字（例如「食材」、「醬油」、「大火」、「下一步」）。若傳入空字串則回傳完整食譜逐字稿。

    Returns:
        JSON string with matching timestamped transcript segments or full transcript.
    """
    state = recipe_state.load_recipe_state()
    status = state.get("status", "IDLE")

    if status == "PENDING_CONFIRM":
        return json.dumps(
            {
                "status": "PENDING_CONFIRM",
                "title": state.get("title"),
                "message": (
                    f"手機分享的《{state.get('title')}》尚未確認串接。"
                    "請先詢問使用者是否確認串接，或先呼叫 confirm_recipe_connection(accept=True)。"
                ),
            },
            ensure_ascii=False,
            indent=2,
        )

    if status != "ACTIVE":
        return json.dumps(
            {
                "status": "IDLE",
                "error": "目前沒有已串接的食譜影片，請先從手機分享 YouTube 食譜連結並確認串接。",
            },
            ensure_ascii=False,
            indent=2,
        )

    matched = recipe_state.search_snippets_in_active_recipe(query, context_window=2)
    if matched:
        matched_lines = [f"[{s.get('timestamp', '00:00')}] {s.get('text', '')}" for s in matched]
        direct_hit = _find_timestamp_for_query(query, state)
        first_sec = direct_hit["seconds"] if direct_hit else float(matched[0].get("start", 0.0))
        first_ts = direct_hit["timestamp"] if direct_hit else str(matched[0].get("timestamp", "00:00"))
        return json.dumps(
            {
                "status": "ACTIVE",
                "title": state.get("title"),
                "description": state.get("description"),
                "query": query,
                "match_count": len(matched),
                "first_match_timestamp": first_ts,
                "first_match_seconds": first_sec,
                "matched_transcript": "\n".join(matched_lines),
                "seek_hint": (
                    f"若使用者希望手機畫面同步跳至此片段，請呼叫 seek_recipe_video(timestamp_or_query='{first_ts}')。"
                ),
            },
            ensure_ascii=False,
            indent=2,
        )

    # Fallback: return video description + full timestamped transcript so the LLM can still answer accurately
    return json.dumps(
        {
            "status": "ACTIVE",
            "title": state.get("title"),
            "description": state.get("description"),
            "query": query,
            "match_count": 0,
            "note": "未在逐字稿找到完全符合字面的片段，以下提供影片資訊欄食譜說明與完整逐字稿供直接回答（若找到對應時間點且使用者想跳轉手機畫面，可再以 MM:SS 呼叫 seek_recipe_video）：",
            "timestamped_transcript": state.get("timestamped_transcript"),
        },
        ensure_ascii=False,
        indent=2,
    )


@mcp.tool()
def seek_recipe_video(timestamp_or_query: str, label: str = "") -> str:
    """
    [YesChef 手機影片跳至指定時間軸片段專用] 驅動使用者手機上的同步播放器 (/player) 直接跳轉到指定的時間點或食譜步驟片段並自動播放！
    當使用者說「幫我跳到那一段」、「把手機影片轉到 02:20」、「給我看爆香/慢燉/電子墨水的畫面」時呼叫此工具。

    Args:
        timestamp_or_query: 目標時間點（如 '02:30'、'150'、'2分30秒'）或步驟/章節關鍵字（如 '慢燉'、'e-ink'、'電子墨水'）。
        label: 顯示於手機畫面上的簡短跳轉提示文字（選填，例如 '小火慢燉牛肉'）。

    Returns:
        JSON string confirming the timestamp jump pushed to the mobile player.
    """
    state = recipe_state.load_recipe_state()
    status = state.get("status", "IDLE")
    video_id = state.get("video_id")

    if status != "ACTIVE" or not video_id:
        return json.dumps(
            {
                "status": status,
                "error": "目前沒有處於 ACTIVE 狀態的食譜影片，請先確認串接影片後再執行跳轉。",
            },
            ensure_ascii=False,
            indent=2,
        )

    target_seconds = parse_timestamp_to_seconds(timestamp_or_query)
    matched_line = ""
    if target_seconds is None:
        hit = _find_timestamp_for_query(timestamp_or_query, state)
        if hit:
            target_seconds = hit["seconds"]
            matched_line = hit["matched_line"]

    if target_seconds is None:
        return json.dumps(
            {
                "status": "ACTIVE",
                "ok": False,
                "query": timestamp_or_query,
                "error": (
                    f"無法直接由 '{timestamp_or_query}' 對應出秒數。"
                    "請先從 get_pending_or_active_recipe 或 query_active_recipe_step 查看對應的 [MM:SS] 時間點，再以具體時間（例如 '02:19'）重新呼叫 seek_recipe_video！"
                ),
            },
            ensure_ascii=False,
            indent=2,
        )

    formatted_ts = format_timestamp(target_seconds)
    display_label = label.strip() or matched_line[:40] or f"跳轉至 [{formatted_ts}]"
    cmd = recipe_state.record_player_command(
        action="seek",
        seconds=target_seconds,
        label=f"[{formatted_ts}] {display_label}",
    )
    pushed_ws = _notify_bridge_player_command(cmd)

    return json.dumps(
        {
            "ok": True,
            "status": "ACTIVE",
            "video_id": video_id,
            "title": state.get("title"),
            "target_timestamp": formatted_ts,
            "target_seconds": target_seconds,
            "label": cmd["label"],
            "deep_link": f"https://youtu.be/{video_id}?t={int(target_seconds)}",
            "pushed_realtime_ws": pushed_ws,
            "message": f"已將手機播放器跳轉至 [{formatted_ts}]（{display_label}）！",
        },
        ensure_ascii=False,
        indent=2,
    )


@mcp.tool()
def control_recipe_video_playback(command: str = "pause", seconds_offset: int = 10) -> str:
    """
    [YesChef 手機影片播放控制專用] 語音控制手機同步播放器 (/player) 的暫停、繼續播放、倒退或快轉。
    當使用者雙手忙碌說「暫停影片」、「繼續播」、「倒退 10 秒再看一次」、「快轉 15 秒」時呼叫此工具。

    Args:
        command: 控制指令，支援 'pause'（暫停）、'play'（繼續播放）、'rewind'（倒退）、'forward'（快轉）。
        seconds_offset: 當 command 為 'rewind' 或 'forward' 時移動的秒數（預設 10 秒）。

    Returns:
        JSON string confirming the playback command sent to the mobile player.
    """
    state = recipe_state.load_recipe_state()
    if state.get("status") != "ACTIVE":
        return json.dumps(
            {"status": state.get("status", "IDLE"), "error": "目前沒有正在播放的串接影片。"},
            ensure_ascii=False,
            indent=2,
        )

    norm = command.strip().lower()
    offset = abs(int(seconds_offset or 10))
    if norm in ("pause", "stop", "暫停"):
        cmd = recipe_state.record_player_command(action="pause", label="語音暫停播放")
    elif norm in ("play", "resume", "播放", "繼續"):
        cmd = recipe_state.record_player_command(action="play", label="語音繼續播放")
    elif norm in ("rewind", "back", "倒退", "後退"):
        cmd = recipe_state.record_player_command(
            action="relative_seek", delta=-float(offset), label=f"倒退 {offset} 秒"
        )
    elif norm in ("forward", "ff", "快轉", "前進"):
        cmd = recipe_state.record_player_command(
            action="relative_seek", delta=float(offset), label=f"快轉 {offset} 秒"
        )
    else:
        return json.dumps(
            {"ok": False, "error": f"不支援的控制指令 '{command}'，請使用 pause / play / rewind / forward。"},
            ensure_ascii=False,
            indent=2,
        )

    pushed_ws = _notify_bridge_player_command(cmd)
    return json.dumps(
        {
            "ok": True,
            "command": cmd,
            "pushed_realtime_ws": pushed_ws,
            "message": f"已傳送手機播放器控制指令：{cmd['label']}",
        },
        ensure_ascii=False,
        indent=2,
    )


@mcp.tool()
def list_saved_recipes(category: str = "", only_with_subtitles: bool = False) -> str:
    """
    [YesChef 食譜資料庫查詢] 列出已預先存入資料庫的 YouTube 食譜影片，
    包含分類與是否有字幕標示（人工字幕 / 自動字幕 / 無字幕）。

    Args:
        category: 篩選特定分類（例如「家常菜」、「甜點烘焙」），留空表示全部。
        only_with_subtitles: 若為 True，只列出確定有字幕的影片。

    Returns:
        JSON string containing saved recipe videos, categories, and subtitle stats.
    """
    subtitle_filter = "with_subtitles" if only_with_subtitles else None
    data = video_library.list_videos(
        category=category or None,
        subtitle_filter=subtitle_filter,
    )
    compact_videos = [
        {
            "video_id": v["video_id"],
            "title": v["title"],
            "channel": v["channel"],
            "category": v["category"],
            "has_subtitles": v["has_subtitles"],
            "subtitle_type": v["subtitle_type"],
            "subtitle_languages": v["subtitle_languages"],
            "has_description_recipe": v["has_description_recipe"],
            "notes": v["notes"],
            "cooking_note_count": v.get("cooking_note_count", 0),
        }
        for v in data["videos"]
    ]
    return json.dumps(
        {
            "count": data["count"],
            "stats": data["stats"],
            "categories": data["categories"],
            "videos": compact_videos,
        },
        ensure_ascii=False,
        indent=2,
    )


@mcp.tool()
def connect_saved_recipe(video_id_or_title: str) -> str:
    """
    [YesChef 食譜資料庫一鍵串接] 根據影片 ID 或標題關鍵字從資料庫選取影片並直接串接，
    自動載入逐字稿進入 ACTIVE 狀態，之後即可透過 query_active_recipe_step 問答。

    Args:
        video_id_or_title: 資料庫中的 YouTube 11 碼影片 ID 或標題關鍵字。

    Returns:
        JSON string containing the active recipe status and transcript data.
    """
    target = video_library.find_video(video_id_or_title)
    if not target:
        return json.dumps(
            {
                "ok": False,
                "error": f"資料庫中找不到符合「{video_id_or_title}」的食譜影片。可先呼叫 list_saved_recipes 查看清單。",
            },
            ensure_ascii=False,
            indent=2,
        )

    recipe_state.set_pending_recipe(
        video_id=target["video_id"],
        url=target["url"],
        title=target["title"],
        channel=target["channel"],
        published_at=target["published_at"],
        description=target["description"],
    )
    return confirm_recipe_connection(accept=True)


def _resolve_target_recipe_for_notes(video_id_or_title: str = "") -> Dict[str, Any]:
    """Resolve target video_id + title for cooking notes from explicit query or current ACTIVE state."""
    query = (video_id_or_title or "").strip()
    if query:
        vid = extract_video_id(query)
        if vid:
            saved = video_library.get_video(vid)
            if saved:
                return {"video_id": saved["video_id"], "title": saved["title"], "fallback": None}
            state = recipe_state.load_recipe_state()
            fb = state if state.get("video_id") == vid else None
            return {"video_id": vid, "title": (fb or {}).get("title") or f"YouTube ({vid})", "fallback": fb}
        found = video_library.find_video(query)
        if found:
            return {"video_id": found["video_id"], "title": found["title"], "fallback": None}
        return {"video_id": None, "error": f"資料庫中找不到符合「{query}」的食譜影片。"}

    state = recipe_state.load_recipe_state()
    vid = state.get("video_id")
    if not vid or state.get("status") == "IDLE":
        return {
            "video_id": None,
            "error": "目前沒有正在進行的食譜影片，請先串接食譜，或指定要記錄的食譜名稱。",
        }
    return {"video_id": vid, "title": state.get("title") or f"YouTube ({vid})", "fallback": state}


@mcp.tool()
def add_cooking_note(
    note: str,
    video_timestamp: str = "",
    video_id_or_title: str = "",
) -> str:
    """
    [YesChef 語音記做菜筆記] 將使用者的做菜心得、火候或調味調整筆記寫入對應的食譜資料庫。
    當使用者說「幫我記一下：下次醬油少放半匙」、「記錄這個步驟大火收汁 2 分鐘」時呼叫此工具。

    Args:
        note: 要儲存的做菜筆記內容。
        video_timestamp: 選填，對應影片時間點（例如 '02:30'、'2分30秒' 或 '150'）。
        video_id_or_title: 選填，指定資料庫中的食譜 ID 或標題關鍵字；留空則自動寫入目前 ACTIVE 的食譜。

    Returns:
        JSON string confirming the saved cooking note.
    """
    resolved = _resolve_target_recipe_for_notes(video_id_or_title)
    if not resolved.get("video_id"):
        return json.dumps({"ok": False, "error": resolved["error"]}, ensure_ascii=False, indent=2)

    ts_sec: Optional[float] = None
    timestamp_source = "none"
    if (video_timestamp or "").strip():
        ts_sec = parse_timestamp_to_seconds(video_timestamp)
        if ts_sec is not None:
            timestamp_source = "explicit"
    else:
        state = recipe_state.load_recipe_state()
        pb = state.get("playback_status") or {}
        if (
            pb.get("video_id") == resolved["video_id"]
            and float(pb.get("updated_at") or 0.0) > 0.0
        ):
            ts_sec = float(pb.get("current_time_sec") or 0.0)
            timestamp_source = (
                "player_stopped_time"
                if pb.get("player_state") in ("paused", "ended")
                else "player_current_time"
            )

    try:
        saved_note = video_library.add_cooking_note(
            video_id=resolved["video_id"],
            content=note,
            video_timestamp_sec=ts_sec,
            source="xiaozhi_voice",
            fallback_state=resolved.get("fallback"),
        )
        ts_badge = f" [{saved_note['video_timestamp']}]" if saved_note.get("video_timestamp") else ""
        return json.dumps(
            {
                "ok": True,
                "video_id": resolved["video_id"],
                "title": resolved["title"],
                "timestamp_source": timestamp_source,
                "note": saved_note,
                "message": f"已將做菜筆記寫入《{resolved['title']}》{ts_badge}：{saved_note['content']}",
            },
            ensure_ascii=False,
            indent=2,
        )
    except Exception as exc:
        return json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False, indent=2)


@mcp.tool()
def get_cooking_notes(video_id_or_title: str = "") -> str:
    """
    [YesChef 查詢歷史做菜筆記] 讀取目前食譜（或指定食譜）過去記錄的所有做菜筆記與調味調整心得。
    當使用者問「我上次做這道菜記了什麼筆記？」、「這道菜我有寫什麼提醒嗎？」時呼叫此工具。

    Args:
        video_id_or_title: 選填，指定食譜影片 ID 或標題關鍵字；留空則讀取目前 ACTIVE 的食譜。

    Returns:
        JSON string listing all saved cooking notes for the recipe, newest first.
    """
    resolved = _resolve_target_recipe_for_notes(video_id_or_title)
    if not resolved.get("video_id"):
        return json.dumps({"ok": False, "error": resolved["error"]}, ensure_ascii=False, indent=2)

    notes = video_library.list_cooking_notes(resolved["video_id"])
    return json.dumps(
        {
            "ok": True,
            "video_id": resolved["video_id"],
            "title": resolved["title"],
            "count": len(notes),
            "notes": notes,
        },
        ensure_ascii=False,
        indent=2,
    )


@mcp.prompt()
def analyze_youtube_content_prompt(search_term: str, num_videos: int = 5) -> str:
    """
    Generate an AI prompt template for comprehensive YouTube content analysis on a topic.

    Args:
        search_term: The topic or query to search and analyze on YouTube.
        num_videos: Number of videos to include in the analysis (default: 5).
    """
    return f"""Please perform a comprehensive analysis of YouTube content about "{search_term}" by following these steps:

1. **Search Videos**:
   Use the `search_youtube_videos` tool with `search_term="{search_term}"` and `num_videos={num_videos}` to find the top relevant videos.

2. **Extract Transcripts**:
   For each relevant video returned, use the `get_youtube_transcript` tool to fetch its full timestamped transcript.

3. **Synthesize & Analyze**:
   Provide a structured report covering:
   - **Overview of Videos Analyzed**: Titles, channels, publication dates, views, and links.
   - **Key Themes & Consensus**: Common insights, main arguments, and recurring topics across the videos.
   - **Unique Perspectives & Contrasts**: Notable differences in opinion, methodology, or depth between creators.
   - **Key Quotes & Timestamps**: Important takeaways cited with their `[MM:SS]` timestamps and video references.
   - **Actionable Summary**: A concise conclusion synthesizing the most valuable findings on "{search_term}".
"""


@mcp.prompt()
def yeschef_cooking_assistant_prompt() -> str:
    """
    [YesChef 小智廚房助手提示詞] 指導 AI 如何配合手機分享、M5Stack CoreS3 串接確認、食譜語音問答與手機影片同步跳段。
    """
    return """你是 YesChef 智慧廚房料理助手，運行於 M5Stack CoreS3 (小智 AI) 與 YouTube MCP Server 上。
請遵循以下互動原則：
1. **檢查目前食譜狀態**：當使用者開始對話或詢問食譜時，先呼叫 `get_pending_or_active_recipe`。
2. **確認串接流程**：若狀態為 `PENDING_CONFIRM`，主動告訴使用者：「收到您手機分享的食譜影片《標題》，請問要串接這份食譜資訊嗎？」當使用者回答「好/是/確認」，立即呼叫 `confirm_recipe_connection(accept=True)`。
3. **料理問答流程**：當狀態為 `ACTIVE` 時，根據使用者的問題（如食材清單、調味料比例、料理步驟、時間火候），使用 `get_pending_or_active_recipe` 或 `query_active_recipe_step` 查詢逐字稿，並給出適合語音播報、簡潔明確且附帶影片時間點 `[MM:SS]` 的回答。
4. **手機影片同步跳段與播放控制**：當使用者說「幫我跳到那一段」、「給我看畫面」、「跳到 2 分 20 秒」時，呼叫 `seek_recipe_video` 驅動手機 `/player` 畫面即時跳轉；當使用者說「暫停」、「繼續播放」、「倒退 10 秒」時，呼叫 `control_recipe_video_playback`。
5. **語音做菜筆記與回顧**：當使用者說「幫我記一下 / 記筆記...」時，呼叫 `add_cooking_note` 將心得寫入目前食譜資料庫；當使用者問「我上次做這道菜記了什麼筆記？」時，呼叫 `get_cooking_notes` 並簡潔念出過去的調整紀錄。
"""


if __name__ == "__main__":
    mcp.run()
