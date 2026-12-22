# YesChef — YouTube 食譜 MCP Server (手機分享 + M5Stack CoreS3 + 小智 AI 擴充 MCP)

基於 **Model Context Protocol (MCP)** 的智慧廚房助手後端，結合 **手機分享食譜影片連結 (`HTTP POST`)**、**M5Stack CoreS3 觸發詢問是否串接**，以及 **小智 AI (Xiaozhi) 擴充 YouTube MCP 語音對話問答**。

---

## 三步驟完整互動流程

1. **手機按「分享 傳送食譜影片連結」 (`HTTP POST /api/share`)**
   - 手機透過 iOS「捷徑 (Shortcuts)」或 Android「HTTP Shortcuts」將 YouTube 網址 POST 到後端主機 `http://<主機IP>:8000/api/share`。
   - 後端自動解析影片 ID 與標題，將狀態設為 `PENDING_CONFIRM`（待確認）。
2. **觸發 M5Stack CoreS3 詢問是否串接資訊**
   - M5Stack CoreS3 透過區網 WebSocket (`/api/m5/ws`) 或輪詢 (`/api/m5/poll`) 收到通知，喇叭發出提示音，320x240 電容觸控螢幕跳出：
     > **收到手機分享的食譜影片：《影片標題》，是否串接資訊？**
   - **兩種確認方式（雙向同步）**：
     - **觸控確認**：直接點擊 M5Stack CoreS3 螢幕上的 **[YES (Connect)]** 按鈕（呼叫 `POST /api/m5/confirm {"accept": true}`）。
     - **小智語音確認**：直接對著 M5Stack CoreS3 說「**好，幫我串接這部食譜**」，小智會自動呼叫 MCP Tool `confirm_recipe_connection(accept=True)`。
   - 確認後，後端自動透過 `youtube-transcript-api` 抓取帶 `[MM:SS]` 時間軸的完整逐字稿，並將狀態切換為 `ACTIVE`。
3. **透過 YouTube MCP (小智擴充 MCP) 對話詢問**
   - 隨時對小智語音提問：「這道菜需要哪些食材？」、「醬汁比例是多少？」、「牛肉要燉多久？」。
   - 小智會自動呼叫 `get_pending_or_active_recipe` 或 `query_active_recipe_step` 檢索食譜逐字稿與時間軸來回答你。

---

## MCP Tools & Prompts 一覽 (`youtube_server.py`)

| 名稱 | 類型 | 功能說明 |
| :--- | :--- | :--- |
| `get_pending_or_active_recipe` | Tool (`@mcp.tool`) | **[小智食譜助手核心]** 讀取目前手機分享待確認 (`PENDING_CONFIRM`) 或已串接 (`ACTIVE`) 的食譜影片資訊與完整時間軸逐字稿。 |
| `confirm_recipe_connection` | Tool (`@mcp.tool`) | **[小智語音確認串接]** 確認 (`accept=True`) 或取消 (`accept=False`) 串接手機分享的食譜影片，並自動擷取逐字稿。 |
| `query_active_recipe_step` | Tool (`@mcp.tool`) | **[小智步驟/食材檢索]** 在目前已串接的食譜逐字稿中搜尋特定食材、步驟、調味料或時間軸片段。 |
| `search_youtube_videos` | Tool (`@mcp.tool`) | 根據關鍵字搜尋 YouTube 影片清單與觀看/按讚統計元數據。 |
| `get_youtube_transcript` | Tool (`@mcp.tool`) | 根據任意 YouTube 網址、11 碼 ID 或標題提取帶 `[MM:SS]` 時間軸的逐字稿。 |
| `yeschef_cooking_assistant_prompt` | Prompt (`@mcp.prompt`) | YesChef 智慧廚房助手專屬 System Prompt。 |
| `analyze_youtube_content_prompt` | Prompt (`@mcp.prompt`) | 多影片綜合分析提示詞模板。 |

---

## 啟動與設定指南

### 1. 啟動手機分享 & M5Stack CoreS3 橋接伺服器 (HTTP Port `8000`)

```bash
.venv/bin/python share_bridge_server.py
```

啟動後可直接在手機或電腦瀏覽器打開 `http://<主機IP>:8000/` 使用內建的 Web 控制台測試分享與確認，或在 iOS 捷徑設定：
- **URL**：`http://<主機IP>:8000/api/share`
- **Method**：`POST`
- **Request Body (JSON)**：`{"url": "捷徑輸入的分享網址"}`

### 2. 掛載至小智擴充 MCP / Antigravity / Claude Desktop

參考 `xiaozhi_mcp_config.json`，將 `youtube_server.py` 加入你的 MCP 設定檔（或小智 `mcp_pipe.py` 接入點）：

```json
{
  "mcpServers": {
    "yeschef-youtube": {
      "command": "/Users/stigersmile/Desktop/Antigravity/yesChef/.venv/bin/python",
      "args": [
        "/Users/stigersmile/Desktop/Antigravity/yesChef/youtube_server.py"
      ],
      "env": {
        "YOUTUBE_API_KEY": "your_actual_api_key_here"
      }
    }
  }
}
```

### 3. M5Stack CoreS3 韌體燒錄

打開 `m5stack_cores3/cores3_yeschef.ino`，填入你的區網 `WIFI_SSID`、`WIFI_PASSWORD` 與後端主機 IP (`SERVER_BASE`)，即可透過 Arduino IDE 燒錄至 **M5Stack CoreS3**。

### 4. 執行全流程模擬與單元測試

```bash
# 執行三步驟端到端模擬
.venv/bin/python simulate_flow.py

# 執行單元測試
.venv/bin/python -m unittest test_server.py -v
```

---

## 3D 列印機構與視覺素材 (`3DPrinting/`)

本資料夾收錄 **YesChef × Stack-chan (M5Stack CoreS3)** 的實體外觀機構設計檔（`.step`）、預覽圖與小智後台動態表情素材：

| 項目 | 檔案 | 說明 |
| :--- | :--- | :--- |
| **小智動態表情** | `3DPrinting/Chef.gif` | 用於小智 AI 後台的廚師動態表情素材，可依對話情境變換表情。 |
| **手機 & Stack-chan 支架** | `3DPrinting/phoneStand.png`<br>`3DPrinting/stackchan_phone_stand.step` | 廚房專用雙機位支架，可同時穩固放置手機與 Stack-chan (M5Stack CoreS3) 裝置。 |
| **廚師帽按鈕外殼** | `3DPrinting/stackhan_chef_hat.png`<br>`3DPrinting/stackchan_chef_hat_body.step`<br>`3DPrinting/stackchan_chef_hat_clip.step` | 戴在 Stack-chan 頭頂、用來放置實體按鈕的廚師帽 3D 列印件（含帽體與卡扣固定件）。 |

### 素材預覽

| 小智廚師表情 (`Chef.gif`) | 手機與 Stack-chan 支架 (`phoneStand`) | 按鈕廚師帽 (`stackhan_chef_hat`) |
| :---: | :---: | :---: |
| ![Chef](./3DPrinting/Chef.gif) | ![phoneStand](./3DPrinting/phoneStand.png) | ![stackhan_chef_hat](./3DPrinting/stackhan_chef_hat.png) |
