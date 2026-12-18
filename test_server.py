import json
import os
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from starlette.testclient import TestClient

import recipe_state
import share_bridge_server
import video_library
import youtube_server


class TestYouTubeMCPServer(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.state_file = os.path.join(self.temp_dir.name, "test_active_recipe.json")
        self.library_db = os.path.join(self.temp_dir.name, "test_video_library.db")
        os.environ["YESCHEF_STATE_FILE"] = self.state_file
        os.environ["YESCHEF_LIBRARY_DB"] = self.library_db

    def tearDown(self):
        os.environ.pop("YESCHEF_STATE_FILE", None)
        os.environ.pop("YESCHEF_LIBRARY_DB", None)
        self.temp_dir.cleanup()

    def test_extract_video_id(self):
        self.assertEqual(
            youtube_server.extract_video_id("https://www.youtube.com/watch?v=dQw4w9WgXcQ"),
            "dQw4w9WgXcQ",
        )
        self.assertEqual(
            youtube_server.extract_video_id("https://youtu.be/dQw4w9WgXcQ?si=12345"),
            "dQw4w9WgXcQ",
        )
        self.assertEqual(
            youtube_server.extract_video_id("https://www.youtube.com/shorts/dQw4w9WgXcQ"),
            "dQw4w9WgXcQ",
        )
        self.assertEqual(
            youtube_server.extract_video_id("看這部食譜影片 https://youtu.be/dQw4w9WgXcQ 超讚"),
            "dQw4w9WgXcQ",
        )
        self.assertEqual(
            youtube_server.extract_video_id("dQw4w9WgXcQ"),
            "dQw4w9WgXcQ",
        )
        self.assertIsNone(youtube_server.extract_video_id("how to learn python"))

    def test_format_timestamp(self):
        self.assertEqual(youtube_server.format_timestamp(0), "00:00")
        self.assertEqual(youtube_server.format_timestamp(65), "01:05")
        self.assertEqual(youtube_server.format_timestamp(3661), "01:01:01")

    def test_parse_timestamp_to_seconds(self):
        self.assertEqual(youtube_server.parse_timestamp_to_seconds("150"), 150.0)
        self.assertEqual(youtube_server.parse_timestamp_to_seconds("02:30"), 150.0)
        self.assertEqual(youtube_server.parse_timestamp_to_seconds("[01:02:03]"), 3723.0)
        self.assertEqual(youtube_server.parse_timestamp_to_seconds("2分30秒"), 150.0)
        self.assertIsNone(youtube_server.parse_timestamp_to_seconds("慢燉牛肉"))

    def test_analyze_youtube_content_prompt(self):
        prompt = youtube_server.analyze_youtube_content_prompt("MCP Server", 3)
        self.assertIn("MCP Server", prompt)
        self.assertIn("num_videos=3", prompt)
        self.assertIn("search_youtube_videos", prompt)
        self.assertIn("get_youtube_transcript", prompt)

    @patch("youtube_server.get_youtube_service")
    def test_search_youtube_videos_mocked(self, mock_get_service):
        mock_youtube = MagicMock()
        mock_get_service.return_value = mock_youtube

        mock_youtube.search().list().execute.return_value = {
            "items": [
                {
                    "id": {"videoId": "dQw4w9WgXcQ"},
                    "snippet": {
                        "title": "Test Video Title",
                        "channelTitle": "Test Channel",
                        "channelId": "UC12345",
                        "publishedAt": "2026-01-01T00:00:00Z",
                        "description": "Test description",
                        "thumbnails": {"high": {"url": "https://example.com/thumb.jpg"}},
                    },
                }
            ]
        }
        mock_youtube.videos().list().execute.return_value = {
            "items": [
                {
                    "id": "dQw4w9WgXcQ",
                    "statistics": {
                        "viewCount": "1000",
                        "likeCount": "100",
                        "commentCount": "10",
                    },
                    "contentDetails": {"duration": "PT3M33S"},
                }
            ]
        }

        res_str = youtube_server.search_youtube_videos("Test Query", 5)
        data = json.loads(res_str)
        self.assertEqual(data["search_term"], "Test Query")
        self.assertEqual(data["count"], 1)
        self.assertEqual(data["videos"][0]["video_id"], "dQw4w9WgXcQ")
        self.assertEqual(data["videos"][0]["title"], "Test Video Title")
        self.assertEqual(data["videos"][0]["view_count"], "1000")

    @patch("youtube_server._fetch_transcript_entries")
    @patch("youtube_server.get_youtube_service")
    def test_get_youtube_transcript_mocked(self, mock_get_service, mock_fetch_transcript):
        mock_get_service.side_effect = ValueError("No API Key")
        mock_fetch_transcript.return_value = {
            "language": "English",
            "language_code": "en",
            "is_generated": False,
            "snippets": [
                {"text": "Hello world", "start": 0.0, "duration": 2.5},
                {"text": "Welcome to MCP", "start": 2.5, "duration": 3.0},
            ],
        }

        res_str = youtube_server.get_youtube_transcript("https://youtu.be/dQw4w9WgXcQ")
        data = json.loads(res_str)
        self.assertEqual(data["video_id"], "dQw4w9WgXcQ")
        self.assertEqual(data["snippet_count"], 2)
        self.assertIn("[00:00] Hello world", data["timestamped_transcript"])
        self.assertIn("[00:02] Welcome to MCP", data["timestamped_transcript"])
        self.assertEqual(data["full_text"], "Hello world Welcome to MCP")

    @patch("share_bridge_server._fetch_oembed_title")
    @patch("youtube_server._fetch_transcript_entries")
    @patch("youtube_server.get_youtube_service")
    def test_mobile_share_m5_confirm_and_mcp_chat_flow(
        self, mock_get_service, mock_fetch_transcript, mock_oembed
    ):
        """
        Verify the complete 3-step YesChef flow:
        1. Mobile HTTP POST /api/share sends recipe link -> PENDING_CONFIRM
        2. M5Stack CoreS3 polls /api/m5/poll and confirms via POST /api/m5/confirm -> ACTIVE
        3. Xiaozhi / YouTube MCP queries active recipe steps via query_active_recipe_step
        """
        mock_get_service.side_effect = ValueError("No API Key")
        mock_oembed.return_value = {"title": "紅燒牛肉麵食譜", "channel": "YesChef 廚房"}
        mock_fetch_transcript.return_value = {
            "language": "Chinese (Traditional)",
            "language_code": "zh-TW",
            "is_generated": False,
            "snippets": [
                {"text": "準備牛肋條 600 克與洋蔥一顆", "start": 10.0, "duration": 5.0},
                {"text": "加入醬油 80ml 小火慢燉 90 分鐘", "start": 120.0, "duration": 6.0},
            ],
        }

        client = TestClient(share_bridge_server.app)

        # Step 1: Mobile phone HTTP POST /api/share
        resp_share = client.post(
            "/api/share",
            json={"url": "https://youtu.be/dQw4w9WgXcQ"},
        )
        self.assertEqual(resp_share.status_code, 200)
        share_json = resp_share.json()
        self.assertEqual(share_json["status"], "PENDING_CONFIRM")
        self.assertEqual(share_json["video_id"], "dQw4w9WgXcQ")
        self.assertEqual(share_json["title"], "紅燒牛肉麵食譜")

        # Step 2a: M5Stack CoreS3 polls /api/m5/poll to display confirmation dialog
        resp_poll = client.get("/api/m5/poll")
        self.assertEqual(resp_poll.status_code, 200)
        poll_json = resp_poll.json()
        self.assertEqual(poll_json["status"], "PENDING_CONFIRM")
        self.assertIn("是否串接資訊", poll_json["prompt_message"])

        # Step 2b: M5Stack CoreS3 confirms connection (POST /api/m5/confirm {"accept": True})
        resp_confirm = client.post("/api/m5/confirm", json={"accept": True})
        self.assertEqual(resp_confirm.status_code, 200)
        confirm_json = resp_confirm.json()
        self.assertEqual(confirm_json["status"], "ACTIVE")
        self.assertEqual(confirm_json["snippet_count"], 2)

        # Step 3: Query recipe details through YouTube MCP tools
        active_info = json.loads(youtube_server.get_pending_or_active_recipe())
        self.assertEqual(active_info["status"], "ACTIVE")
        self.assertIn("[00:10] 準備牛肋條 600 克與洋蔥一顆", active_info["timestamped_transcript"])

        step_info = json.loads(youtube_server.query_active_recipe_step("慢燉"))
        self.assertEqual(step_info["status"], "ACTIVE")
        self.assertGreaterEqual(step_info["match_count"], 1)
        self.assertIn("[02:00] 加入醬油 80ml 小火慢燉 90 分鐘", step_info["matched_transcript"])
        self.assertEqual(step_info["first_match_seconds"], 120.0)

        # Step 4: Verify mobile /player page, WebSocket sync, and seek_recipe_video MCP tool
        resp_player = client.get("/player")
        self.assertEqual(resp_player.status_code, 200)
        self.assertIn("youtube.com/iframe_api", resp_player.text)

        with client.websocket_connect("/api/phone/ws") as ws:
            init_msg = json.loads(ws.receive_text())
            self.assertEqual(init_msg["event"], "init")
            self.assertEqual(init_msg["video_id"], "dQw4w9WgXcQ")

            with patch("youtube_server._notify_bridge_player_command", return_value=True):
                seek_res = json.loads(youtube_server.seek_recipe_video("慢燉"))
                self.assertTrue(seek_res["ok"])
                self.assertEqual(seek_res["target_seconds"], 120.0)
                self.assertEqual(seek_res["target_timestamp"], "02:00")

            ctrl_resp = client.post(
                "/api/phone/control",
                json={"action": "seek", "seconds": 120.0, "label": "[02:00] 小火慢燉"},
            )
            self.assertEqual(ctrl_resp.status_code, 200)
            ws_push = json.loads(ws.receive_text())
            self.assertEqual(ws_push["event"], "player_command")
            self.assertEqual(ws_push["command"]["seconds"], 120.0)

    def test_mcp_registration(self):
        import asyncio

        async def _verify():
            tools = await youtube_server.mcp.list_tools()
            tool_names = [t.name for t in tools]
            self.assertIn("search_youtube_videos", tool_names)
            self.assertIn("get_youtube_transcript", tool_names)
            self.assertIn("get_pending_or_active_recipe", tool_names)
            self.assertIn("confirm_recipe_connection", tool_names)
            self.assertIn("query_active_recipe_step", tool_names)
            self.assertIn("seek_recipe_video", tool_names)
            self.assertIn("control_recipe_video_playback", tool_names)
            self.assertIn("list_saved_recipes", tool_names)
            self.assertIn("connect_saved_recipe", tool_names)
            self.assertIn("add_cooking_note", tool_names)
            self.assertIn("get_cooking_notes", tool_names)

            prompts = await youtube_server.mcp.list_prompts()
            prompt_names = [p.name for p in prompts]
            self.assertIn("analyze_youtube_content_prompt", prompt_names)
            self.assertIn("yeschef_cooking_assistant_prompt", prompt_names)

        asyncio.run(_verify())

    @patch("video_library.YouTubeTranscriptApi")
    def test_probe_video_subtitles(self, mock_api_cls):
        manual_track = MagicMock(language_code="zh-TW", is_generated=False)
        auto_track = MagicMock(language_code="en", is_generated=True)

        mock_api = MagicMock()
        mock_api_cls.return_value = mock_api

        mock_api.list.return_value = [manual_track, auto_track]
        res_manual = video_library.probe_video_subtitles("dQw4w9WgXcQ")
        self.assertTrue(res_manual["has_subtitles"])
        self.assertEqual(res_manual["subtitle_type"], "manual")
        self.assertEqual(res_manual["subtitle_languages"], ["zh-TW", "en"])

        mock_api.list.return_value = [auto_track]
        res_auto = video_library.probe_video_subtitles("dQw4w9WgXcQ")
        self.assertTrue(res_auto["has_subtitles"])
        self.assertEqual(res_auto["subtitle_type"], "auto")
        self.assertEqual(res_auto["subtitle_languages"], ["en"])

        mock_api.list.side_effect = RuntimeError("TranscriptsDisabled")
        res_none = video_library.probe_video_subtitles("dQw4w9WgXcQ")
        self.assertFalse(res_none["has_subtitles"])
        self.assertEqual(res_none["subtitle_type"], "none")

    @patch("video_library.probe_video_subtitles")
    @patch("video_library.resolve_video_metadata")
    def test_library_crud_api_and_connect(self, mock_resolve_meta, mock_probe_subs):
        mock_resolve_meta.side_effect = [
            {
                "title": "香煎雞腿排教學",
                "channel": "HomeChef",
                "description": "雞腿排去骨後乾煎。",
                "published_at": "2026-01-01T00:00:00Z",
                "thumbnail_url": "https://i.ytimg.com/vi/dQw4w9WgXcQ/hqdefault.jpg",
            },
            {
                "title": "純音樂舒芙蕾 ASMR",
                "channel": "SweetLab",
                "description": "",
                "published_at": "2026-01-02T00:00:00Z",
                "thumbnail_url": "https://i.ytimg.com/vi/abcdefghijk/hqdefault.jpg",
            },
        ]
        mock_probe_subs.side_effect = [
            {
                "has_subtitles": True,
                "subtitle_type": "manual",
                "subtitle_languages": ["zh-TW"],
                "error": None,
            },
            {
                "has_subtitles": False,
                "subtitle_type": "none",
                "subtitle_languages": [],
                "error": "No transcript",
            },
        ]

        client = TestClient(share_bridge_server.app)

        # Page /library renders
        page_resp = client.get("/library")
        self.assertEqual(page_resp.status_code, 200)
        self.assertIn("YouTube 食譜影片資料庫", page_resp.text)

        # Add two videos
        r1 = client.post(
            "/api/library",
            json={"url": "https://youtu.be/dQw4w9WgXcQ", "category": "肉類料理", "notes": "酥脆多汁"},
        )
        self.assertEqual(r1.status_code, 201)
        v1 = r1.json()["video"]
        self.assertTrue(v1["has_subtitles"])
        self.assertEqual(v1["subtitle_type"], "manual")
        self.assertEqual(v1["category"], "肉類料理")

        r2 = client.post(
            "/api/library",
            json={"url": "https://www.youtube.com/watch?v=abcdefghijk", "category": "甜點烘焙"},
        )
        self.assertEqual(r2.status_code, 201)
        v2 = r2.json()["video"]
        self.assertFalse(v2["has_subtitles"])
        self.assertEqual(v2["subtitle_type"], "none")

        # Filter by subtitle status
        list_with_sub = client.get("/api/library?subtitle=with_subtitles").json()
        self.assertEqual(list_with_sub["count"], 1)
        self.assertEqual(list_with_sub["videos"][0]["video_id"], "dQw4w9WgXcQ")

        list_no_sub = client.get("/api/library?subtitle=no_subtitles").json()
        self.assertEqual(list_no_sub["count"], 1)
        self.assertEqual(list_no_sub["videos"][0]["video_id"], "abcdefghijk")

        # Filter by category
        list_cat = client.get("/api/library?category=甜點烘焙").json()
        self.assertEqual(list_cat["count"], 1)
        self.assertEqual(list_cat["videos"][0]["title"], "純音樂舒芙蕾 ASMR")

        # Update category
        patch_resp = client.patch("/api/library/abcdefghijk", json={"category": "快速料理"})
        self.assertEqual(patch_resp.status_code, 200)
        self.assertEqual(patch_resp.json()["video"]["category"], "快速料理")

        # Connect via CoreS3 mode (explicit) -> PENDING_CONFIRM
        conn_core = client.post("/api/library/dQw4w9WgXcQ/connect", json={"mode": "core_s3"})
        self.assertEqual(conn_core.status_code, 200)
        self.assertEqual(conn_core.json()["mode"], "core_s3")
        self.assertEqual(conn_core.json()["status"], "PENDING_CONFIRM")
        self.assertEqual(client.get("/api/m5/poll").json()["video_id"], "dQw4w9WgXcQ")

        # Connect via default mode (Mode B: direct) -> ACTIVE
        with patch("youtube_server._fetch_transcript_entries") as mock_tx:
            mock_tx.return_value = {
                "language": "繁體中文",
                "language_code": "zh-TW",
                "is_generated": False,
                "snippets": [{"text": "雞腿排抹鹽靜置十分鐘", "start": 15.0, "duration": 4.0}],
            }
            conn_direct = client.post("/api/library/dQw4w9WgXcQ/connect")
            self.assertEqual(conn_direct.status_code, 200)
            self.assertEqual(conn_direct.json()["mode"], "direct")
            self.assertEqual(conn_direct.json()["status"], "ACTIVE")

            # MCP tools: list_saved_recipes & connect_saved_recipe
            mcp_list = json.loads(youtube_server.list_saved_recipes(only_with_subtitles=True))
            self.assertEqual(mcp_list["count"], 1)
            self.assertEqual(mcp_list["videos"][0]["video_id"], "dQw4w9WgXcQ")

            mcp_conn = json.loads(youtube_server.connect_saved_recipe("香煎雞腿排"))
            self.assertEqual(mcp_conn["status"], "ACTIVE")
            self.assertIn("雞腿排抹鹽靜置十分鐘", mcp_conn["timestamped_transcript"])

        # Delete video
        del_resp = client.delete("/api/library/abcdefghijk")
        self.assertEqual(del_resp.status_code, 200)
        self.assertEqual(client.get("/api/library").json()["stats"]["total"], 1)

    def test_cooking_notes_voice_and_api_flow(self):
        # 1. Active recipe not yet in video_library.db -> add_cooking_note auto-enrolls it
        recipe_state.set_active_recipe(
            video_id="z9Y8x7W6v5U",
            url="https://www.youtube.com/watch?v=z9Y8x7W6v5U",
            metadata={"title": "蒜香奶油蝦", "channel": "KitchenLab"},
            transcript_info={
                "language": "繁體中文",
                "language_code": "zh-TW",
                "is_generated": False,
                "snippet_count": 1,
                "estimated_duration": "03:00",
                "snippets": [{"timestamp": "01:20", "start": 80.0, "duration": 5.0, "text": "下蒜末炒香"}],
                "timestamped_transcript": "[01:20] 下蒜末炒香",
                "full_text": "下蒜末炒香",
            },
        )

        voice_add = json.loads(
            youtube_server.add_cooking_note(
                note="下次蒜末晚點下比較不會焦",
                video_timestamp="01:20",
            )
        )
        self.assertTrue(voice_add["ok"])
        self.assertEqual(voice_add["video_id"], "z9Y8x7W6v5U")
        self.assertEqual(voice_add["note"]["video_timestamp"], "01:20")
        self.assertEqual(voice_add["note"]["source"], "xiaozhi_voice")

        # Auto-enrolled in library
        enrolled = video_library.get_video("z9Y8x7W6v5U")
        self.assertIsNotNone(enrolled)
        self.assertEqual(enrolled["title"], "蒜香奶油蝦")

        # 2. Add another note via HTTP API (/api/library/{id}/notes)
        client = TestClient(share_bridge_server.app)
        api_add = client.post(
            "/api/library/z9Y8x7W6v5U/notes",
            json={"content": "奶油改用無鹽奶油更清爽", "video_timestamp_sec": 95, "source": "phone_player"},
        )
        self.assertEqual(api_add.status_code, 201)
        note2 = api_add.json()["note"]
        self.assertEqual(note2["video_timestamp"], "01:35")

        # 3. Verify list_videos includes cooking_note_count == 2
        lib_data = client.get("/api/library").json()
        self.assertEqual(lib_data["videos"][0]["cooking_note_count"], 2)

        # 4. Verify MCP get_cooking_notes returns both notes
        voice_get = json.loads(youtube_server.get_cooking_notes())
        self.assertTrue(voice_get["ok"])
        self.assertEqual(voice_get["count"], 2)

        # 5. Delete one note via HTTP API
        del_note = client.delete(f"/api/library/z9Y8x7W6v5U/notes/{note2['id']}")
        self.assertEqual(del_note.status_code, 200)
        notes_after = client.get("/api/library/z9Y8x7W6v5U/notes").json()
        self.assertEqual(notes_after["count"], 1)

        # 6. Player reports paused/stopped timestamp -> Xiaozhi add_cooking_note auto-binds it
        pb_resp = client.post(
            "/api/phone/playback",
            json={"video_id": "z9Y8x7W6v5U", "current_time_sec": 145.0, "player_state": "paused"},
        )
        self.assertEqual(pb_resp.status_code, 200)
        auto_ts_note = json.loads(youtube_server.add_cooking_note(note="這裡記得轉小火收汁"))
        self.assertTrue(auto_ts_note["ok"])
        self.assertEqual(auto_ts_note["timestamp_source"], "player_stopped_time")
        self.assertEqual(auto_ts_note["note"]["video_timestamp"], "02:25")
        self.assertEqual(auto_ts_note["note"]["video_timestamp_sec"], 145.0)

    def test_pwa_manifest_service_worker_and_icons(self):
        client = TestClient(share_bridge_server.app)

        lib_resp = client.get("/library")
        self.assertEqual(lib_resp.status_code, 200)
        self.assertIn('/manifest.webmanifest', lib_resp.text)
        self.assertIn("navigator.serviceWorker.register('/sw.js'", lib_resp.text)

        mf_resp = client.get("/manifest.webmanifest")
        self.assertEqual(mf_resp.status_code, 200)
        mf = mf_resp.json()
        self.assertEqual(mf["start_url"], "/library")
        self.assertEqual(mf["display"], "standalone")
        self.assertEqual(len(mf["icons"]), 2)

        sw_resp = client.get("/sw.js")
        self.assertEqual(sw_resp.status_code, 200)
        self.assertIn("addEventListener('fetch'", sw_resp.text)

        icon192 = client.get("/icons/icon-192.png")
        self.assertEqual(icon192.status_code, 200)
        self.assertTrue(icon192.content.startswith(b"\x89PNG\r\n\x1a\n"))

        icon512 = client.get("/icons/icon-512.png")
        self.assertEqual(icon512.status_code, 200)
        self.assertTrue(icon512.content.startswith(b"\x89PNG\r\n\x1a\n"))


if __name__ == "__main__":
    unittest.main()
