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

`youtube_server.py` 共註冊 **11 個 MCP Tools** 與 **2 個 Prompts**（詳細參數與回傳規格請見 [TECHNICAL_DOCS.md 第 4 節](./TECHNICAL_DOCS.md#4-youtube-mcp-server-規格-youtube_serverpy)）：

| 名稱 | 類型 | 功能說明 |
| :--- | :--- | :--- |
| `get_pending_or_active_recipe` | Tool (`@mcp.tool`) | **[小智食譜助手核心]** 讀取目前手機分享待確認 (`PENDING_CONFIRM`) 或已串接 (`ACTIVE`) 的食譜影片資訊與完整時間軸逐字稿。 |
| `confirm_recipe_connection` | Tool (`@mcp.tool`) | **[小智語音確認串接]** 確認 (`accept=True`) 或取消 (`accept=False`) 串接手機分享的食譜影片，並自動擷取逐字稿（無字幕時降級使用資訊欄說明）。 |
| `query_active_recipe_step` | Tool (`@mcp.tool`) | **[小智步驟/食材檢索]** 在目前已串接的食譜逐字稿中以 `±2` 句上下文視窗搜尋特定食材、步驟、調味料或時間軸片段。 |
| `seek_recipe_video` | Tool (`@mcp.tool`) | **[手機影片同步跳段]** 依時間點（如 `02:30`、`2分30秒`）或關鍵字驅動手機 `/player` 跳轉至對應片段並回傳 Deep Link。 |
| `control_recipe_video_playback` | Tool (`@mcp.tool`) | **[手機影片播放控制]** 語音控制手機 `/player` 執行暫停 (`pause`)、繼續播放 (`play`)、倒退 (`rewind`) 或快轉 (`forward`)。 |
| `list_saved_recipes` | Tool (`@mcp.tool`) | **[食譜資料庫查詢]** 列出預先存入 SQLite 資料庫 (`video_library.db`) 的食譜影片清單、分類與字幕可用狀態。 |
| `connect_saved_recipe` | Tool (`@mcp.tool`) | **[食譜資料庫一鍵串接]** 依影片 ID 或標題關鍵字從資料庫選取影片並直接串接進入 `ACTIVE` 狀態。 |
| `add_cooking_note` | Tool (`@mcp.tool`) | **[語音記做菜筆記]** 將做菜心得或調味微調寫入目前（或指定）食譜的 `cooking_notes`，並自動綁定影片時間點。 |
| `get_cooking_notes` | Tool (`@mcp.tool`) | **[查詢歷史做菜筆記]** 讀取目前（或指定）食譜過去紀錄的所有做菜筆記與調整心得。 |
| `search_youtube_videos` | Tool (`@mcp.tool`) | 根據關鍵字透過 YouTube Data API v3 搜尋影片清單與觀看/按讚統計元數據（需設定 `YOUTUBE_API_KEY`）。 |
| `get_youtube_transcript` | Tool (`@mcp.tool`) | 根據任意 YouTube 網址、11 碼 ID 或標題提取帶 `[MM:SS]` 時間軸的逐字稿。 |
| `yeschef_cooking_assistant_prompt` | Prompt (`@mcp.prompt`) | YesChef 智慧廚房助手專屬 System Prompt（涵蓋串接確認、料理問答、手機跳段與做菜筆記）。 |
| `analyze_youtube_content_prompt` | Prompt (`@mcp.prompt`) | 多影片綜合分析提示詞模板。 |

---

## 快速開始與環境安裝 (Quick Start)

### 環境需求

- **Python**：建議 **Python 3.10+**（專案 `requirements.txt` 套件版本已於 macOS / Linux 環境驗證；與 [TECHNICAL_DOCS.md](./TECHNICAL_DOCS.md#7-環境建置啟動部署與測試驗證) 一致）
- **外網隧道（選用）**：若手機位於 4G/5G 或區網隔離環境，建議安裝 [Cloudflare Tunnel (`cloudflared`)](https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/)
- **硬體開發（選用）**：若需燒錄 M5Stack CoreS3 韌體，請準備 Arduino IDE（詳見下方步驟 3）

### 1. 建立虛擬環境並安裝相依套件

```bash
git clone https://github.com/stigersmile/yesChef.git
cd yesChef

python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

### 2. 設定環境變數 (`.env`)

```bash
cp .env.example .env
```

各環境變數的必填與選填說明如下：

| 環境變數 | 是否必填 | 說明 |
| :--- | :--- | :--- |
| *(無需 `.env`)* | 本地開發／測試免設 | 本地橋接伺服器（`share_bridge_server.py`）、全流程模擬（`simulate_flow.py`）、單元測試（`test_server.py`），以及透過 `youtube-transcript-api` 直接抓取有字幕的影片逐字稿，**不需建立 `.env` 即可執行**。 |
| `YOUTUBE_API_KEY` | 選填（建議設定） | Google Cloud Console 申請之 YouTube Data API v3 金鑰。使用 `search_youtube_videos` 搜尋影片，或在無字幕影片時自動降級抓取影片資訊欄 (`description`) 食譜內容時必填。 |
| `MCP_ENDPOINT` | 串接小智 AI 雲端必填 | 從小智後台（`xiaozhi.me`）智能體「配置角色 → MCP 接入點」複製的 `wss://...` 網址，啟動 `mcp_pipe.py` 時必填。 |

---

## 啟動與設定指南

完整三常駐服務架構與部署細節另可參閱 [TECHNICAL_DOCS.md 第 7 節](./TECHNICAL_DOCS.md#7-環境建置啟動部署與測試驗證)。

### 1. 啟動手機分享 & M5Stack CoreS3 橋接伺服器 (HTTP Port `8000`)

```bash
.venv/bin/python share_bridge_server.py
```

啟動後可直接在手機或電腦瀏覽器打開：
- `http://<主機IP>:8000/`：內建 Web 控制台（測試分享、確認與狀態檢視）
- `http://<主機IP>:8000/library`：食譜影片資料庫管理介面（支援 Chrome PWA 安裝）
- `http://<主機IP>:8000/player`：手機語音同步播放器

亦可在 iOS 捷徑設定分享自動化：
- **URL**：`http://<主機IP>:8000/api/share`
- **Method**：`POST`
- **Request Body (JSON)**：`{"url": "捷徑輸入的分享網址"}`

#### （選用）透過 `cloudflared` 建立公開 HTTPS / WSS 通道

若手機使用行動網路（4G/5G）或 Wi-Fi 啟用用戶端隔離而無法連線區網 IP，可於另一終端機執行：

```bash
cloudflared tunnel --url http://127.0.0.1:8000
```

執行後將產生的 `https://*.trycloudflare.com` 公開網址用於手機 `/library`、`/player` 或 iOS 捷徑即可。

### 2. 掛載至小智擴充 MCP (`mcp_pipe.py`) / 本地 MCP Client

#### 方式 A：透過 `mcp_pipe.py` 連線至小智 AI 雲端 (`xiaozhi.me`)

1. 先於 `.env` 填入從 `xiaozhi.me` 後台複製的 `MCP_ENDPOINT=wss://...`。
2. 執行以下指令啟動橋接器（會自動拉起 `youtube_server.py` 並於斷線時指數退避重連）：

```bash
.venv/bin/python mcp_pipe.py
```

#### 方式 B：本地 `stdio` MCP 設定（Antigravity / Claude Desktop 等）

參考 `xiaozhi_mcp_config.json`，將以下設定加入你的 MCP Client 設定檔，並將 `/path/to/yesChef` 替換為你本機實際的專案絕對路徑（Windows 請改用 `.venv\Scripts\python.exe`）：

```json
{
  "mcpServers": {
    "yeschef-youtube": {
      "command": "/path/to/yesChef/.venv/bin/python",
      "args": [
        "/path/to/yesChef/youtube_server.py"
      ],
      "env": {
        "YOUTUBE_API_KEY": "your_actual_api_key_here"
      }
    }
  }
}
```

### 3. M5Stack CoreS3 韌體燒錄

在 Arduino IDE 中先完成以下相依項目安裝：
- **開發板套件**：ESP32 Board Package（提供內建的 `WiFi.h` 與 `HTTPClient.h`）
- **第三方函式庫**（於 Arduino IDE **Library Manager** 搜尋安裝）：
  - `M5Unified`（或 `M5CoreS3`，韌體會透過 `__has_include` 自動偵測相容）
  - `M5GFX`（通常隨 `M5Unified` 自動安裝）
  - `ArduinoJson`（v7，韌體使用 `JsonDocument`）

安裝完成後打開 `m5stack_cores3/cores3_yeschef.ino`，填入你的區網 `WIFI_SSID`、`WIFI_PASSWORD` 與後端主機 IP (`SERVER_BASE`)，即可編譯並燒錄至 **M5Stack CoreS3**。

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
