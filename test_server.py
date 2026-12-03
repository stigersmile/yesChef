import json
import os
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from starlette.testclient import TestClient

import recipe_state
import share_bridge_server
import youtube_server


class TestYouTubeMCPServer(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.state_file = os.path.join(self.temp_dir.name, "test_active_recipe.json")
        os.environ["YESCHEF_STATE_FILE"] = self.state_file

    def tearDown(self):
        os.environ.pop("YESCHEF_STATE_FILE", None)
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

            prompts = await youtube_server.mcp.list_prompts()
            prompt_names = [p.name for p in prompts]
            self.assertIn("analyze_youtube_content_prompt", prompt_names)
            self.assertIn("yeschef_cooking_assistant_prompt", prompt_names)

        asyncio.run(_verify())


if __name__ == "__main__":
    unittest.main()
