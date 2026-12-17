from contextlib import contextmanager
from datetime import datetime
import json
import os
import sqlite3
import time
from typing import Any, Dict, Iterator, List, Optional

import requests
from youtube_transcript_api import YouTubeTranscriptApi

DEFAULT_LIBRARY_DB = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "video_library.db"
)

DEFAULT_CATEGORIES = [
    "未分類",
    "家常菜",
    "肉類料理",
    "海鮮料理",
    "湯品",
    "麵飯主食",
    "甜點烘焙",
    "異國料理",
    "快速料理",
]


def get_library_db_path() -> str:
    return os.getenv("YESCHEF_LIBRARY_DB", DEFAULT_LIBRARY_DB)


@contextmanager
def _get_connection() -> Iterator[sqlite3.Connection]:
    db_path = get_library_db_path()
    parent_dir = os.path.dirname(db_path)
    if parent_dir:
        os.makedirs(parent_dir, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
    finally:
        conn.close()


def init_db() -> None:
    """Initialize SQLite schema for the YouTube recipe video library and cooking notes."""
    with _get_connection() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS videos (
                video_id TEXT PRIMARY KEY,
                url TEXT NOT NULL,
                title TEXT NOT NULL,
                channel TEXT NOT NULL DEFAULT '',
                thumbnail_url TEXT NOT NULL DEFAULT '',
                description TEXT NOT NULL DEFAULT '',
                published_at TEXT NOT NULL DEFAULT '',
                category TEXT NOT NULL DEFAULT '未分類',
                has_subtitles INTEGER NOT NULL DEFAULT 0,
                subtitle_type TEXT NOT NULL DEFAULT 'none',
                subtitle_languages TEXT NOT NULL DEFAULT '[]',
                has_description_recipe INTEGER NOT NULL DEFAULT 0,
                notes TEXT NOT NULL DEFAULT '',
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL,
                last_checked_at REAL
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_videos_category ON videos(category)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_videos_subtitles ON videos(has_subtitles)")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS cooking_notes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                video_id TEXT NOT NULL,
                content TEXT NOT NULL,
                video_timestamp_sec REAL,
                source TEXT NOT NULL DEFAULT 'web',
                created_at REAL NOT NULL,
                FOREIGN KEY (video_id) REFERENCES videos(video_id) ON DELETE CASCADE
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_cooking_notes_video ON cooking_notes(video_id, created_at DESC)"
        )
        conn.commit()


def _row_to_dict(row: sqlite3.Row) -> Dict[str, Any]:
    raw_langs = row["subtitle_languages"] or "[]"
    try:
        languages = json.loads(raw_langs)
        if not isinstance(languages, list):
            languages = []
    except Exception:
        languages = []

    return {
        "video_id": row["video_id"],
        "url": row["url"],
        "title": row["title"],
        "channel": row["channel"],
        "thumbnail_url": row["thumbnail_url"],
        "description": row["description"],
        "published_at": row["published_at"],
        "category": row["category"],
        "has_subtitles": bool(row["has_subtitles"]),
        "subtitle_type": row["subtitle_type"],
        "subtitle_languages": languages,
        "has_description_recipe": bool(row["has_description_recipe"]),
        "notes": row["notes"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "last_checked_at": row["last_checked_at"],
    }


def _fetch_oembed_metadata(video_id: str) -> Dict[str, str]:
    url = f"https://www.youtube.com/oembed?url=https://www.youtube.com/watch?v={video_id}&format=json"
    try:
        resp = requests.get(url, timeout=4)
        if resp.status_code == 200:
            data = resp.json()
            return {
                "title": data.get("title", ""),
                "channel": data.get("author_name", ""),
                "thumbnail_url": data.get("thumbnail_url", ""),
            }
    except Exception:
        pass
    return {}


def resolve_video_metadata(video_id: str) -> Dict[str, Any]:
    """Fetch video metadata via YouTube Data API v3 (if configured) with oEmbed fallback."""
    import youtube_server

    meta = youtube_server.fetch_video_metadata_optional(video_id)
    if not meta.get("title"):
        oembed = _fetch_oembed_metadata(video_id)
        for key, value in oembed.items():
            if value and not meta.get(key):
                meta[key] = value
    if not meta.get("thumbnail_url"):
        meta["thumbnail_url"] = f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg"
    return meta


def probe_video_subtitles(video_id: str) -> Dict[str, Any]:
    """
    Check whether a YouTube video has subtitles without downloading full transcript text.
    Distinguishes between 'manual', 'auto' (generated), and 'none'.
    """
    try:
        api = YouTubeTranscriptApi()
        if hasattr(api, "list"):
            transcript_list = api.list(video_id)
        else:
            transcript_list = YouTubeTranscriptApi.list_transcripts(video_id)

        languages: List[str] = []
        has_manual = False
        has_auto = False

        for item in transcript_list:
            lang_code = getattr(item, "language_code", None)
            if lang_code and lang_code not in languages:
                languages.append(str(lang_code))
            is_generated = bool(getattr(item, "is_generated", False))
            if is_generated:
                has_auto = True
            else:
                has_manual = True

        if has_manual:
            subtitle_type = "manual"
        elif has_auto:
            subtitle_type = "auto"
        else:
            subtitle_type = "none"

        return {
            "has_subtitles": bool(languages) or has_manual or has_auto,
            "subtitle_type": subtitle_type,
            "subtitle_languages": languages,
            "error": None,
        }
    except Exception as exc:
        return {
            "has_subtitles": False,
            "subtitle_type": "none",
            "subtitle_languages": [],
            "error": str(exc),
        }


def add_or_update_video(
    url_or_id: str,
    category: str = "未分類",
    notes: str = "",
    title: str = "",
    check_subtitles: bool = True,
) -> Dict[str, Any]:
    """Add a YouTube video to the library (or update it if already present)."""
    import youtube_server

    video_id = youtube_server.extract_video_id(url_or_id)
    if not video_id:
        raise ValueError(f"無法從輸入內容解析有效的 YouTube 影片 ID: {url_or_id}")

    init_db()
    clean_category = (category or "").strip() or "未分類"
    clean_notes = (notes or "").strip()
    canonical_url = f"https://www.youtube.com/watch?v={video_id}"

    meta = resolve_video_metadata(video_id)
    final_title = (title or "").strip() or meta.get("title") or f"YouTube 食譜影片 ({video_id})"
    final_channel = meta.get("channel") or ""
    final_desc = meta.get("description") or ""
    final_pub = meta.get("published_at") or ""
    final_thumb = meta.get("thumbnail_url") or f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg"
    has_desc_recipe = 1 if len(final_desc.strip()) >= 20 else 0

    now = time.time()
    existing = get_video(video_id)

    if check_subtitles or existing is None:
        sub_info = probe_video_subtitles(video_id)
        has_subtitles = 1 if sub_info["has_subtitles"] else 0
        subtitle_type = sub_info["subtitle_type"]
        subtitle_languages = json.dumps(sub_info["subtitle_languages"], ensure_ascii=False)
        last_checked_at: Optional[float] = now
    else:
        has_subtitles = 1 if existing["has_subtitles"] else 0
        subtitle_type = existing["subtitle_type"]
        subtitle_languages = json.dumps(existing["subtitle_languages"], ensure_ascii=False)
        last_checked_at = existing["last_checked_at"]

    with _get_connection() as conn:
        if existing is None:
            conn.execute(
                """
                INSERT INTO videos (
                    video_id, url, title, channel, thumbnail_url, description, published_at,
                    category, has_subtitles, subtitle_type, subtitle_languages,
                    has_description_recipe, notes, created_at, updated_at, last_checked_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    video_id,
                    canonical_url,
                    final_title,
                    final_channel,
                    final_thumb,
                    final_desc,
                    final_pub,
                    clean_category,
                    has_subtitles,
                    subtitle_type,
                    subtitle_languages,
                    has_desc_recipe,
                    clean_notes,
                    now,
                    now,
                    last_checked_at,
                ),
            )
        else:
            conn.execute(
                """
                UPDATE videos
                SET url = ?,
                    title = ?,
                    channel = CASE WHEN ? != '' THEN ? ELSE channel END,
                    thumbnail_url = CASE WHEN ? != '' THEN ? ELSE thumbnail_url END,
                    description = CASE WHEN ? != '' THEN ? ELSE description END,
                    published_at = CASE WHEN ? != '' THEN ? ELSE published_at END,
                    category = ?,
                    has_subtitles = ?,
                    subtitle_type = ?,
                    subtitle_languages = ?,
                    has_description_recipe = MAX(has_description_recipe, ?),
                    notes = CASE WHEN ? != '' THEN ? ELSE notes END,
                    updated_at = ?,
                    last_checked_at = ?
                WHERE video_id = ?
                """,
                (
                    canonical_url,
                    final_title,
                    final_channel,
                    final_channel,
                    final_thumb,
                    final_thumb,
                    final_desc,
                    final_desc,
                    final_pub,
                    final_pub,
                    clean_category,
                    has_subtitles,
                    subtitle_type,
                    subtitle_languages,
                    has_desc_recipe,
                    clean_notes,
                    clean_notes,
                    now,
                    last_checked_at,
                    video_id,
                ),
            )
        conn.commit()

    saved = get_video(video_id)
    assert saved is not None
    return saved


def get_video(video_id: str) -> Optional[Dict[str, Any]]:
    init_db()
    with _get_connection() as conn:
        row = conn.execute("SELECT * FROM videos WHERE video_id = ?", (video_id,)).fetchone()
        return _row_to_dict(row) if row else None


def find_video(video_id_or_title: str) -> Optional[Dict[str, Any]]:
    """Find a saved video by exact video_id or partial title match."""
    init_db()
    query = (video_id_or_title or "").strip()
    if not query:
        return None
    exact = get_video(query)
    if exact:
        return exact
    with _get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM videos WHERE title LIKE ? OR notes LIKE ? ORDER BY updated_at DESC LIMIT 1",
            (f"%{query}%", f"%{query}%"),
        ).fetchone()
        return _row_to_dict(row) if row else None


def list_videos(
    category: Optional[str] = None,
    subtitle_filter: Optional[str] = None,
    search: Optional[str] = None,
) -> Dict[str, Any]:
    """List saved videos with optional category, subtitle status, and keyword filtering."""
    init_db()
    clauses: List[str] = []
    params: List[Any] = []

    clean_cat = (category or "").strip()
    if clean_cat and clean_cat not in ("all", "全部"):
        clauses.append("category = ?")
        params.append(clean_cat)

    clean_sub = (subtitle_filter or "").strip().lower()
    if clean_sub in ("with_subtitles", "has_subtitles", "yes", "true", "1"):
        clauses.append("has_subtitles = 1")
    elif clean_sub == "manual_only":
        clauses.append("subtitle_type = 'manual'")
    elif clean_sub == "auto_only":
        clauses.append("subtitle_type = 'auto'")
    elif clean_sub in ("no_subtitles", "none", "no", "false", "0"):
        clauses.append("has_subtitles = 0")

    clean_search = (search or "").strip()
    if clean_search:
        like_pat = f"%{clean_search}%"
        clauses.append("(title LIKE ? OR channel LIKE ? OR notes LIKE ? OR video_id LIKE ?)")
        params.extend([like_pat, like_pat, like_pat, like_pat])

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""

    with _get_connection() as conn:
        rows = conn.execute(
            f"SELECT * FROM videos {where_sql} ORDER BY updated_at DESC, created_at DESC",
            params,
        ).fetchall()

        note_count_rows = conn.execute(
            "SELECT video_id, COUNT(*) AS cnt FROM cooking_notes GROUP BY video_id"
        ).fetchall()
        note_counts = {r["video_id"]: int(r["cnt"]) for r in note_count_rows}

        cat_rows = conn.execute(
            "SELECT category, COUNT(*) AS count FROM videos GROUP BY category ORDER BY count DESC, category ASC"
        ).fetchall()

        stats_row = conn.execute(
            """
            SELECT
                COUNT(*) AS total,
                COALESCE(SUM(CASE WHEN has_subtitles = 1 THEN 1 ELSE 0 END), 0) AS with_subtitles,
                COALESCE(SUM(CASE WHEN subtitle_type = 'manual' THEN 1 ELSE 0 END), 0) AS manual_subtitles,
                COALESCE(SUM(CASE WHEN subtitle_type = 'auto' THEN 1 ELSE 0 END), 0) AS auto_subtitles,
                COALESCE(SUM(CASE WHEN has_subtitles = 0 THEN 1 ELSE 0 END), 0) AS no_subtitles
            FROM videos
            """
        ).fetchone()

    videos = []
    for r in rows:
        item = _row_to_dict(r)
        item["cooking_note_count"] = note_counts.get(item["video_id"], 0)
        videos.append(item)
    categories = [{"category": r["category"], "count": r["count"]} for r in cat_rows]
    stats = {
        "total": stats_row["total"] if stats_row else 0,
        "with_subtitles": stats_row["with_subtitles"] if stats_row else 0,
        "manual_subtitles": stats_row["manual_subtitles"] if stats_row else 0,
        "auto_subtitles": stats_row["auto_subtitles"] if stats_row else 0,
        "no_subtitles": stats_row["no_subtitles"] if stats_row else 0,
    }
    return {
        "videos": videos,
        "count": len(videos),
        "categories": categories,
        "preset_categories": DEFAULT_CATEGORIES,
        "stats": stats,
    }


def update_video(
    video_id: str,
    category: Optional[str] = None,
    notes: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """Update a saved video's category or notes."""
    existing = get_video(video_id)
    if not existing:
        return None

    new_category = (
        (category.strip() or "未分類") if category is not None else existing["category"]
    )
    new_notes = notes.strip() if notes is not None else existing["notes"]

    with _get_connection() as conn:
        conn.execute(
            "UPDATE videos SET category = ?, notes = ?, updated_at = ? WHERE video_id = ?",
            (new_category, new_notes, time.time(), video_id),
        )
        conn.commit()
    return get_video(video_id)


def refresh_video_subtitles(video_id: str) -> Optional[Dict[str, Any]]:
    """Re-probe subtitle availability for an existing saved video."""
    existing = get_video(video_id)
    if not existing:
        return None

    sub_info = probe_video_subtitles(video_id)
    now = time.time()
    with _get_connection() as conn:
        conn.execute(
            """
            UPDATE videos
            SET has_subtitles = ?,
                subtitle_type = ?,
                subtitle_languages = ?,
                updated_at = ?,
                last_checked_at = ?
            WHERE video_id = ?
            """,
            (
                1 if sub_info["has_subtitles"] else 0,
                sub_info["subtitle_type"],
                json.dumps(sub_info["subtitle_languages"], ensure_ascii=False),
                now,
                now,
                video_id,
            ),
        )
        conn.commit()
    return get_video(video_id)


def delete_video(video_id: str) -> bool:
    """Remove a video from the library."""
    init_db()
    with _get_connection() as conn:
        cur = conn.execute("DELETE FROM videos WHERE video_id = ?", (video_id,))
        conn.commit()
        return cur.rowcount > 0


def _format_mmss(seconds: Optional[float]) -> Optional[str]:
    if seconds is None:
        return None
    total = max(0, int(seconds))
    hours = total // 3600
    minutes = (total % 3600) // 60
    secs = total % 60
    if hours > 0:
        return f"{hours:02d}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def _note_row_to_dict(row: sqlite3.Row) -> Dict[str, Any]:
    ts_sec = row["video_timestamp_sec"]
    created_at = float(row["created_at"])
    return {
        "id": int(row["id"]),
        "video_id": row["video_id"],
        "content": row["content"],
        "video_timestamp_sec": ts_sec,
        "video_timestamp": _format_mmss(ts_sec),
        "source": row["source"],
        "created_at": created_at,
        "created_at_display": datetime.fromtimestamp(created_at).strftime("%Y-%m-%d %H:%M"),
    }


def ensure_video_in_library(
    video_id: str,
    fallback_state: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Ensure video_id exists in the videos table so cooking notes can link via foreign key.
    If missing, auto-enroll from fallback_state (e.g. active_recipe.json) or minimal metadata.
    """
    existing = get_video(video_id)
    if existing:
        return existing

    fb = fallback_state or {}
    url = str(fb.get("url") or f"https://www.youtube.com/watch?v={video_id}")
    title = str(fb.get("title") or f"YouTube 食譜影片 ({video_id})")
    channel = str(fb.get("channel") or "")
    description = str(fb.get("description") or "")
    published_at = str(fb.get("published_at") or "")
    thumb = f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg"
    has_subtitles = 1 if (fb.get("snippet_count") or 0) > 0 else 0
    subtitle_type = "auto" if fb.get("is_generated") else ("manual" if has_subtitles else "none")
    lang_code = fb.get("language_code")
    subtitle_languages = json.dumps([lang_code], ensure_ascii=False) if lang_code else "[]"
    has_desc_recipe = 1 if len(description.strip()) >= 20 else 0
    now = time.time()

    with _get_connection() as conn:
        conn.execute(
            """
            INSERT OR IGNORE INTO videos (
                video_id, url, title, channel, thumbnail_url, description, published_at,
                category, has_subtitles, subtitle_type, subtitle_languages,
                has_description_recipe, notes, created_at, updated_at, last_checked_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                video_id,
                url,
                title,
                channel,
                thumb,
                description,
                published_at,
                "未分類",
                has_subtitles,
                subtitle_type,
                subtitle_languages,
                has_desc_recipe,
                "",
                now,
                now,
                now if has_subtitles else None,
            ),
        )
        conn.commit()

    ensured = get_video(video_id)
    assert ensured is not None
    return ensured


def add_cooking_note(
    video_id: str,
    content: str,
    video_timestamp_sec: Optional[float] = None,
    source: str = "web",
    fallback_state: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Add a cooking note linked to a recipe video_id (auto-enrolling the video if needed)."""
    clean_content = (content or "").strip()
    if not clean_content:
        raise ValueError("筆記內容不能為空。")

    ensure_video_in_library(video_id, fallback_state=fallback_state)
    ts_val = float(video_timestamp_sec) if video_timestamp_sec is not None else None
    if ts_val is not None and ts_val < 0:
        ts_val = 0.0
    now = time.time()

    with _get_connection() as conn:
        cur = conn.execute(
            """
            INSERT INTO cooking_notes (video_id, content, video_timestamp_sec, source, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (video_id, clean_content, ts_val, (source or "web").strip() or "web", now),
        )
        conn.execute("UPDATE videos SET updated_at = ? WHERE video_id = ?", (now, video_id))
        conn.commit()
        note_id = cur.lastrowid
        row = conn.execute("SELECT * FROM cooking_notes WHERE id = ?", (note_id,)).fetchone()
        assert row is not None
        return _note_row_to_dict(row)


def list_cooking_notes(video_id: str) -> List[Dict[str, Any]]:
    """List all cooking notes for a given video_id, newest first."""
    init_db()
    with _get_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM cooking_notes WHERE video_id = ? ORDER BY created_at DESC, id DESC",
            (video_id,),
        ).fetchall()
        return [_note_row_to_dict(r) for r in rows]


def delete_cooking_note(note_id: int, video_id: Optional[str] = None) -> bool:
    """Delete a cooking note by its id (optionally scoped to video_id)."""
    init_db()
    with _get_connection() as conn:
        if video_id:
            cur = conn.execute(
                "DELETE FROM cooking_notes WHERE id = ? AND video_id = ?",
                (int(note_id), video_id),
            )
        else:
            cur = conn.execute("DELETE FROM cooking_notes WHERE id = ?", (int(note_id),))
        conn.commit()
        return cur.rowcount > 0
