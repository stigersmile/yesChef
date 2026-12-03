"""
YesChef 三步驟完整流程模擬器 (End-to-End Flow Simulator)

模擬：
1. 手機按「分享 傳送食譜影片連結」 -> HTTP POST /api/share 把網址丟給後端
2. 觸發 M5Stack CoreS3 詢問是否串接資訊 -> 顯示待確認訊息並按下「是 (accept=True)」
3. 開始透過 YouTube MCP (小智擴充 MCP) 對話詢問食譜食材與時間軸步驟
"""

import json
from unittest.mock import patch

from starlette.testclient import TestClient

import recipe_state
import share_bridge_server
import youtube_server


def run_simulation():
    client = TestClient(share_bridge_server.app)

    print("=" * 70)
    print("📱 [步驟 1] 手機按「分享 傳送食譜影片連結」 -> HTTP POST /api/share")
    print("=" * 70)
    mobile_share_payload = {
        "url": "來看這道超好吃的紅燒牛肉麵食譜 https://youtu.be/dQw4w9WgXcQ",
        "title": "主廚秘製紅燒牛肉麵完整教學",
    }
    res_share = client.post("/api/share", json=mobile_share_payload)
    share_data = res_share.json()
    print("後端回應:", json.dumps(share_data, ensure_ascii=False, indent=2))

    print("\n" + "=" * 70)
    print("📟 [步驟 2] 觸發 M5Stack CoreS3 詢問是否串接資訊")
    print("=" * 70)
    m5_poll = client.get("/api/m5/poll").json()
    print(f"CoreS3 螢幕顯示狀態: [{m5_poll['status']}]")
    print(f"CoreS3 螢幕詢問文字: 「{m5_poll['prompt_message']}」")
    print("👉 使用者在 M5Stack CoreS3 點擊 [確認串接] (或對小智說：「好，幫我串接」)...")

    # 模擬食譜影片的逐字稿內容以進行離線展示
    mock_recipe_transcript = {
        "language": "Chinese (Traditional)",
        "language_code": "zh-TW",
        "is_generated": False,
        "snippets": [
            {"text": "大家好，今天教大家做超入味的紅燒牛肉麵", "start": 0.0, "duration": 4.0},
            {"text": "首先要準備的食材有：牛肋條 600 克、洋蔥一顆、青蔥三根、薑片五片", "start": 15.0, "duration": 6.0},
            {"text": "調味料需要：豆瓣醬兩大匙、醬油 80ml、米酒 50ml、冰糖一大匙與滷包一包", "start": 32.0, "duration": 7.0},
            {"text": "第一步先將牛肋條冷水下鍋汆燙五分鐘去血水，撈起洗淨切塊", "start": 65.0, "duration": 6.0},
            {"text": "接著熱鍋下油，爆香薑片、洋蔥與豆瓣醬炒出紅油", "start": 110.0, "duration": 5.0},
            {"text": "放入牛肉塊翻炒上色後，加入醬油、米酒與熱水淹過食材，小火慢燉 90 分鐘就完成了", "start": 150.0, "duration": 8.0},
        ],
    }

    with patch("youtube_server._fetch_transcript_entries", return_value=mock_recipe_transcript):
        res_confirm = client.post("/api/m5/confirm", json={"accept": True})
        confirm_data = res_confirm.json()
        print(f"CoreS3 串接結果狀態: [{confirm_data['status']}]")
        print(f"CoreS3 提示訊息: 「{confirm_data['message']}」")

    print("\n" + "=" * 70)
    print("🗣️ [步驟 3] 開始透過 YouTube MCP (小智 MCP) 對話詢問食譜細節")
    print("=" * 70)

    q1 = "食材"
    print(f"\n🙋 使用者對小智提問：「這道菜需要準備哪些{q1}？」")
    ans1 = json.loads(youtube_server.query_active_recipe_step(q1))
    print("🤖 YouTube MCP (`query_active_recipe_step`) 回傳給小智的食譜片段：")
    print(ans1["matched_transcript"])

    q2 = "慢燉"
    print(f"\n🙋 使用者對小智提問：「牛肉要燉多久？」")
    ans2 = json.loads(youtube_server.query_active_recipe_step(q2))
    print("🤖 YouTube MCP (`query_active_recipe_step`) 回傳給小智的食譜片段：")
    print(ans2["matched_transcript"])


if __name__ == "__main__":
    run_simulation()
