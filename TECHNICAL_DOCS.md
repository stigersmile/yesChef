# YesChef 系統技術文件 (Technical Documentation)

> **版本**：v1.4（含 Chrome PWA `/library` 安裝、漢堡側邊抽屜選單、料理時間筆記 `cooking_notes` 與影片暫停時間自動綁定）  
> **最後更新**：2026-12-18  
> **適用對象**：後端開發者、IoT 韌體工程師、MCP / AI Agent 開發與維運人員

---

## 1. 系統概述與整體運作流程

**YesChef** 是一套跨端整合的智慧廚房語音輔助系統，串聯 **手機端（即時分享、影片庫管理與同步播放）**、**本地橋接伺服器與 SQLite 食譜資料庫**、**Model Context Protocol (MCP) 伺服器**、**小智 AI 雲端接入點** 以及 **M5Stack CoreS3 (ESP32-S3)** 硬體裝置。

### 1.1 目前整體運作流程（五階段雙軌入口）

```mermaid
flowchart TD
    S0["階段 0：電腦啟動 3 個常駐服務\nshare_bridge_server (:8000) + cloudflared + mcp_pipe ⇄ 小智雲端"]
    S1["階段 1：📚 Chrome PWA /library 或小智語音選片\n預存分類 + 字幕偵測 (SQLite video_library.db)\n→ ⚡ 直接串接 (/api/library/{id}/connect) 或 connect_saved_recipe()"]
    S2["階段 2：載入食譜內容（狀態轉 ACTIVE）\n抓取帶 [MM:SS] 逐字稿（無字幕自動降級抓資訊欄 description）\n→ 原子寫入 active_recipe.json 並同步推播 CoreS3 與手機 /player"]
    S3["階段 3：🗣️ 料理過程語音問答\n對小智問食材/步驟 → query_active_recipe_step (±2 句視窗檢索)\n→ 小智語音回答並報出 [MM:SS] 時間點"]
    S4["階段 4：🎬 語音驅動手機跳轉、暫停與停止時間記筆記\n對小智說『跳到慢燉那段 / 暫停 / 幫我記筆記...』\n→ seek_recipe_video() / add_cooking_note() → WSS /api/phone/ws ⇄ /player"]

    S0 --> S1 --> S2 --> S3 --> S4
    S4 -.->|"繼續問下一步或從 /library 換新食譜"| S3
```

1. **階段 0（啟動常駐服務）**：本地主機同時啟動 `share_bridge_server.py` (Port `8000`)、`cloudflared` (公開 HTTPS/WSS) 與 `mcp_pipe.py`（自動拉起 `youtube_server.py` 並連線小智雲端）。
2. **階段 1（Chrome PWA `/library` 或語音選片）**：平時先在 `/library`（或 `POST /api/library`）存入影片，系統自動分類（9 種料理分類）並預先探測字幕狀態（人工字幕 `manual` / 自動字幕 `auto` / 無字幕 `none`）；料理時於 `/library` 點擊 **`⚡ 直接串接`**（`mode="direct"`）或對小智說「列出我的食譜 / 幫我串接某道菜」（`list_saved_recipes` → `connect_saved_recipe`）。
3. **階段 2（擷取逐字稿並同步狀態）**：自動抓取帶 `[MM:SS]` 時間軸逐字稿（若為純配樂無字幕影片則自動降級使用資訊欄 `description`），原子寫入 `active_recipe.json` 並進入 `ACTIVE`，同步通知 CoreS3 與 `/player`。
4. **階段 3（雙手免碰語音問答）**：透過 `query_active_recipe_step` 以 `±2` 句上下文視窗（或全文兜底）回答食材比例、火候與時間點。
5. **階段 4（語音跳轉播放與停止時間筆記）**：透過 `seek_recipe_video` 與 `control_recipe_video_playback` 驅動 `/player` 執行 `player.seekTo()`；暫停時自動回報 `/api/phone/playback`，讓小智 `add_cooking_note` 自動綁定影片停止秒數存入 SQLite `cooking_notes`。

### 1.2 系統拓樸架構圖

```mermaid
flowchart LR
    subgraph Mobile["📱 手機 / 電腦 Chrome PWA"]
        LibraryUI["食譜影片資料庫 (/library)\nPWA · ☰ 抽屜 · ⋯ 選單 · 筆記彈窗"]
        Player["同步播放器 (/player)\nYouTube IFrame API + WS + /playback"]
    end

    subgraph Tunnel["🌐 外網通道"]
        CF["Cloudflare Tunnel (cloudflared)\nHTTPS / WSS (無請求上限)"]
    end

    subgraph LocalHost["💻 本地主機 (macOS / Linux)"]
        Bridge["share_bridge_server.py\n(Starlette + Uvicorn :8000)"]
        LibDB[("video_library.db\nvideos + cooking_notes")]
        State[("active_recipe.json\nAtomic IPC + playback_status")]
        MCP["youtube_server.py\n(FastMCP 11 Tools)"]
        Pipe["mcp_pipe.py\n(stdio ⇄ WSS 非同步管線)"]
    end

    subgraph CloudHW["☁️ 雲端與硬體端"]
        Xiaozhi["小智 AI 雲端\n(MCP Endpoint wss://)"]
        M5["📟 M5Stack CoreS3\n(ESP32-S3 觸控/語音)"]
    end

    LibraryUI <-->|HTTPS REST / PWA| CF
    Player <-->|WSS /api/phone/ws| CF
    CF <--> Bridge
    Bridge <-->|SQLite CRUD| LibDB
    MCP <-->|查詢/選片/寫筆記| LibDB
    Bridge <-->|Atomic Read/Write| State
    MCP <-->|Atomic Read/Write| State
    MCP -->|POST 127.0.0.1:8000/api/phone/control| Bridge
    MCP <-->|stdin/stdout JSON-RPC| Pipe
    Pipe <-->|WSS| Xiaozhi
    Xiaozhi <-->|語音對話| M5
    M5 <-->|LAN HTTP Poll / WS| Bridge
```

### 1.3 端到端互動時序圖 (End-to-End Sequence Diagram)

```mermaid
sequenceDiagram
    participant Phone as 📱 手機 PWA (/library & /player)
    participant Bridge as 🌐 share_bridge_server (:8000)
    participant LibDB as 📚 video_library.db
    participant State as 💾 active_recipe.json
    participant MCP as 🧠 youtube_server.py (MCP)
    participant Pipe as 🔌 mcp_pipe.py ⇄ 小智雲端
    participant M5 as 📟 M5Stack CoreS3

    Note over Phone,M5: 階段 1：從 PWA /library 選片直連 (或語音呼叫 connect_saved_recipe)
    Phone->>Bridge: POST /api/library/{id}/connect (mode="direct")
    Bridge->>LibDB: 讀取已分類與字幕偵測之影片資訊
    Bridge->>MCP: confirm_recipe_connection(accept=True)
    MCP->>State: set_active_recipe() [寫入時間軸逐字稿, status=ACTIVE]
    Bridge-->>Phone: WSS state_sync (/player 自動載入影片)

    Note over Phone,M5: 階段 2：料理語音問答
    M5->>Pipe: 「牛肉要燉多久？」
    Pipe->>MCP: query_active_recipe_step("慢燉")
    MCP->>State: search_snippets_in_active_recipe(context_window=2)
    MCP-->>Pipe: 回傳 [02:30] 上下文與 seek_hint
    Pipe-->>M5: 語音播報解答與時間點

    Note over Phone,M5: 階段 3：語音驅動手機跳轉片段
    M5->>Pipe: 「幫我把手機影片跳過去！」
    Pipe->>MCP: seek_recipe_video("02:30")
    MCP->>State: record_player_command(action="seek", sec=150, seq++)
    MCP->>Bridge: POST http://127.0.0.1:8000/api/phone/control
    Bridge-->>Phone: WSS player_command (seek 150s)
    Phone->>Phone: YouTube IFrame API: player.seekTo(150, true)

    Note over Phone,M5: 階段 4：暫停影片並自動對應停止時間記筆記
    Phone->>Bridge: POST /api/phone/playback (paused @ 145s)
    Bridge->>State: update_playback_status(145.0, "paused")
    M5->>Pipe: 「幫我記筆記：這裡轉小火」
    Pipe->>MCP: add_cooking_note("這裡轉小火")
    MCP->>State: 讀取 playback_status (145.0s -> [02:25])
    MCP->>LibDB: 寫入 cooking_notes (video_timestamp_sec=145.0)
```

### 1.4 專案檔案結構與職責

| 檔案路徑 | 語言 / 框架 | 核心職責 |
| :--- | :--- | :--- |
| `youtube_server.py` | Python / FastMCP | MCP 核心伺服器，註冊 **11 個 MCP Tools** 與 2 個 Prompts，負責 YouTube 搜尋、逐字稿擷取、食譜資料庫選片、步驟檢索、做菜筆記與手機影片跳段控制。 |
| `share_bridge_server.py` | Python / Starlette + Uvicorn | HTTP REST API、Chrome PWA (`/manifest.webmanifest`, `/sw.js`, PNG Icons)、統一 `☰` 漢堡抽屜導覽與 WebSocket 推播伺服器。 |
| `video_library.py` | Python / SQLite3 | 持久化食譜影片庫（`video_library.db`：`videos` + `cooking_notes`），提供 9 種分類、字幕探測 (`manual`/`auto`/`none`) 與時間軸做菜筆記。 |
| `recipe_state.py` | Python / Stdlib | 跨程序共享狀態機 (`IDLE` / `PENDING_CONFIRM` / `ACTIVE`)、原子檔案寫入、播放器控制序號與 `playback_status` 暫停秒數同步。 |
| `mcp_pipe.py` | Python / asyncio + websockets | 將本地 `stdio` MCP Server 雙向橋接至小智 AI 雲端 `wss://` 接入點，具備斷線指數退避重連。 |
| `m5stack_cores3/cores3_yeschef.ino` | C++ / Arduino (M5Unified) | M5Stack CoreS3 實體觸控螢幕與喇叭提示音韌體，支援輪詢 `/api/m5/poll` 與觸控回傳 `/api/m5/confirm`。 |
| `test_server.py` | Python / unittest + TestClient | 離線單元與端到端整合測試套件（驗證分享、確認、影片庫 CRUD、MCP 工具註冊、時間解析與 WebSocket 跳轉）。 |
| `simulate_flow.py` | Python | 免硬體、免外網的三步驟完整流程終端模擬腳本。 |
| `.env` / `.env.example` | Env | 儲存 `YOUTUBE_API_KEY` 與 `MCP_ENDPOINT`（`.env`、`active_recipe.json` 與 `*.db` 已由 `.gitignore` 排除）。 |

---

## 2. 共享狀態機與跨程序通訊 (`recipe_state.py`)

由於 `share_bridge_server.py`（獨立常駐 HTTP 程序）與 `youtube_server.py`（由 `mcp_pipe.py` 拉起的子程序）位於不同 OS Process，系統採用 **無鎖定原子檔案 IPC (Lock-Free Atomic File IPC)** 共享狀態，避免引入額外資料庫相依。

### 2.1 狀態機轉換流程

```mermaid
stateDiagram-v2
    [*] --> IDLE
    IDLE --> PENDING_CONFIRM : 手機 POST /api/share\n(set_pending_recipe)
    PENDING_CONFIRM --> ACTIVE : CoreS3 觸控確認 或\n小智呼叫 confirm_recipe_connection(True)
    PENDING_CONFIRM --> IDLE : 取消串接\n(clear_recipe_state)
    ACTIVE --> PENDING_CONFIRM : 手機分享新影片連結
    ACTIVE --> ACTIVE : 語音查詢步驟 / 跳轉時間軸\n(record_player_command, seq++)
    ACTIVE --> IDLE : 取消或重置狀態
```

### 2.2 `active_recipe.json` 資料結構 (Schema)

狀態檔預設位於專案根目錄 `active_recipe.json`（可透過環境變數 `YESCHEF_STATE_FILE` 覆寫，供單元測試隔離使用）：

```json
{
  "status": "ACTIVE",
  "video_id": "CQGSVpUiPkk",
  "url": "https://www.youtube.com/watch?v=CQGSVpUiPkk",
  "title": "影片標題",
  "channel": "頻道名稱",
  "published_at": "2026-11-23T11:55:26Z",
  "description": "影片完整資訊欄文字（含章節時間軸與食材清單）",
  "language": "Chinese (Traditional)",
  "language_code": "zh-TW",
  "is_generated": false,
  "snippet_count": 257,
  "estimated_duration": "07:59",
  "snippets": [
    {
      "timestamp": "00:00",
      "start": 0.1,
      "duration": 3.7,
      "text": "逐字稿單句文字"
    }
  ],
  "timestamped_transcript": "[00:00] 逐字稿單句文字\n...",
  "full_text": "純文字全文",
  "updated_at": 1764729600.0,
  "prompt_message": "已成功串接食譜影片：《影片標題》...",
  "player_command": {
    "seq": 3,
    "action": "seek",
    "seconds": 139.0,
    "delta": 0.0,
    "label": "[02:19] 電子墨水怎麼運作",
    "video_id": "CQGSVpUiPkk",
    "issued_at": 1764729612.5
  },
  "playback_status": {
    "video_id": "CQGSVpUiPkk",
    "current_time_sec": 145.0,
    "player_state": "paused",
    "updated_at": 1764729650.0
  }
}
```

### 2.3 關鍵演算法與實作機制
1. **原子寫入 (`save_recipe_state`)**：先透過 `tempfile.mkstemp(prefix=".active_recipe_", dir=dir_name)` 於同目錄寫入完整 JSON，再呼叫 `os.replace(tmp_path, path)` 進行 POSIX 原子替換，確保另一程序讀取時絕不會讀到半截損毀檔案。
2. **滑動視窗關鍵字檢索 (`search_snippets_in_active_recipe`)**：
   - 以空白切分 `query` 為多個關鍵字，不分大小寫比對每個 snippet 的 `text`。
   - 凡命中索引 `idx`，即納入 `[idx - context_window, idx + context_window]`（預設 `context_window = 2`，前後各 2 句）並去重排序，保留完整步驟前後文。
3. **單調遞增指令序號 (`record_player_command`)**：每次發送跳段或播放控制指令皆將 `player_command.seq` 遞增 `1`，手機端透過比對 `cmd.seq > lastExecutedSeq` 防止 WebSocket 與 3 秒輪詢重複執行同一指令。

---

## 3. HTTP 與 WebSocket 橋接伺服器規格 (`share_bridge_server.py`)

伺服器預設監聽 `0.0.0.0:8000`（可由 `YESCHEF_HOST`、`YESCHEF_PORT` 調整）。

### 3.1 HTTP REST API 一覽

| 方法與路徑 | 用途 | 請求格式 | 回應重點 |
| :--- | :--- | :--- | :--- |
| `GET /` | 內建 Web 測試控制台 | — | HTML 頁面（提供 `/library`、`/player` 入口、模擬分享、確認與秒數推播測試） |
| `GET /library` | 食譜影片資料庫管理介面 | — | HTML 頁面（新增影片、9 種分類篩選、字幕狀態標示、重測字幕、一鍵直連或推播 CoreS3） |
| `GET /player` | 手機語音同步播放器 | — | 暗色系行動版 HTML（內嵌 YouTube IFrame API + 互動逐字稿） |
| `POST /api/share` | 手機分享食譜影片入口 | 支援 4 種格式：<br>1. JSON: `{"url": "...", "title": "..."}`<br>2. Form: `url=...`<br>3. 純文字夾帶網址<br>4. Query: `?url=...` | 解析 11 碼 Video ID，抓取標題（API 或免金鑰 oEmbed），切換為 `PENDING_CONFIRM` 並推播給 M5Stack 與 `/player`。 |
| `GET /api/library` | 查詢資料庫影片清單 | Query: `?category=&subtitle=&q=` | 回傳篩選後的影片清單、分類列表與字幕統計 (`stats`)。 |
| `POST /api/library` | 存入影片並探測字幕 | JSON: `{"url": "...", "category": "家常菜", "notes": "", "check_subtitles": true}` | 解析影片元數據與字幕類型（`manual`/`auto`/`none`）後寫入 SQLite `video_library.db`。 |
| `PATCH /api/library/{video_id}` | 更新分類或備註 | JSON: `{"category": "...", "notes": "..."}` | 更新指定影片的分類與個人筆記。 |
| `DELETE /api/library/{video_id}` | 移除資料庫影片 | — | 從 SQLite 移除指定 `video_id`。 |
| `POST /api/library/{video_id}/check-subtitles` | 重新探測字幕可用性 | — | 即時重新檢查該影片的字幕類型與可用語系清單。 |
| `POST /api/library/{video_id}/connect` | 從資料庫選片並串接 | JSON: `{"mode": "direct" \| "core_s3"}` | `direct`（預設）：直接載入逐字稿進入 `ACTIVE` 並推播手機 `/player`；`core_s3`：進入 `PENDING_CONFIRM` 並推播 CoreS3 確認。 |
| `GET /api/library/{video_id}/notes` | 查詢食譜做菜筆記 | — | 回傳該食譜的歷次做菜筆記清單（含 `[MM:SS]` 時間點、來源與建立時間）。 |
| `POST /api/library/{video_id}/notes` | 新增做菜筆記 | JSON: `{"content": "...", "video_timestamp_sec": 80, "source": "phone_player"}` | 寫入 SQLite `cooking_notes` 關聯表（若食譜尚未收錄則自動補建）。 |
| `DELETE /api/library/{video_id}/notes/{note_id}` | 刪除單筆做菜筆記 | — | 移除指定 `note_id` 的筆記紀錄。 |
| `GET /api/m5/poll` | M5Stack CoreS3 輪詢狀態 | — | 回傳 `status`, `video_id`, `title`, `prompt_message`, `updated_at` 等精簡 JSON。 |
| `POST /api/m5/confirm` | 確認或取消串接食譜 | JSON: `{"accept": true}` 或 Query `?accept=true` | 呼叫 `youtube_server.confirm_recipe_connection()`，狀態轉為 `ACTIVE` 並廣播給 M5 與手機端。 |
| `GET /api/phone/state` | 手機播放器狀態備援輪詢 | — | 回傳完整 `snippets`, `description`, `status`, `player_command`。 |
| `POST /api/phone/control` | 接收並廣播播放器控制指令 | JSON: `{"action": "seek\|pause\|play\|relative_seek", "seconds": 150, "delta": -10, "label": "...", "seq": 3}` | 若未帶 `seq` 則自動寫入 `recipe_state`；隨即透過 `/api/phone/ws` 廣播給所有連線中的手機。 |
| `POST /api/phone/playback` | 回報播放器暫停／停止秒數 | JSON: `{"video_id": "...", "current_time_sec": 145.0, "player_state": "paused"}` | 更新 `active_recipe.json` 內的 `playback_status`，供小智語音記筆記自動綁定時間點。 |
| `GET /manifest.webmanifest` | Chrome PWA 安裝設定檔 | — | 回傳 `start_url: "/library"`, `display: "standalone"`, `192/512` 圖示設定。 |
| `GET /sw.js` | PWA Service Worker | — | 註冊於根路徑 `/`（含 `Service-Worker-Allowed: /` 與 `fetch` 事件處理）。 |
| `GET /icons/icon-192.png`<br>`GET /icons/icon-512.png` | PWA 應用程式圖示 | — | 內建純 Python `zlib` 產生的標準 RGBA PNG 圖示。 |

### 3.2 WebSocket 協定規格

#### A. M5Stack CoreS3 通道：`WS /api/m5/ws`
- **連線建立 (`Server → Client`)**：立即推播 `{"event": "init", "status": ..., "title": ..., "prompt_message": ...}`。
- **即時事件 (`Server → Client`)**：`ask_confirm`（新影片待確認）、`recipe_connected`（已串接）、`recipe_cancelled`（已取消）。
- **硬體回傳 (`Client → Server`)**：`{"action": "confirm", "accept": true}`。

#### B. 手機同步播放器通道：`WS /api/phone/ws`
- **連線建立 (`Server → Client`)**：推播 `{"event": "init", ...phone_state}`。
- **狀態同步 (`Server → Client`)**：新影片分享或確認時推播 `{"event": "state_sync", ...phone_state}`。
- **即時播放控制 (`Server → Client`)**：
  ```json
  {
    "event": "player_command",
    "command": {
      "seq": 4,
      "action": "seek",
      "seconds": 139.0,
      "delta": 0.0,
      "label": "[02:19] 電子墨水怎麼運作",
      "video_id": "CQGSVpUiPkk"
    }
  }
  ```

### 3.3 手機同步播放器 (`/player`) 與 Chrome PWA 關鍵前端機制
- **YouTube IFrame 嵌入相容性**：設定 `<meta name="referrer" content="strict-origin-when-cross-origin" />` 並傳入 `origin: window.location.origin`，避免外部隧道網域觸發 YouTube Error 153。
- **行動瀏覽器自動播放解鎖**：提供單次點擊橫幅解鎖 `player.unMute()` / `playVideo()`，之後即可全語音控制。
- **雙重同步保證與省流輪詢**：以 `WSS /api/phone/ws` 實現 `<50ms` 跳轉，僅在 WebSocket 斷開且分頁可見時才啟動每 5 秒一次 `/api/phone/state` 備援輪詢，並以 `cmd.seq > lastExecutedSeq` 防止重複執行。
- **暫停秒數反向同步**：播放器進入 `PAUSED` / `ENDED` 時立即呼叫 `POST /api/phone/playback`，讓小智語音記筆記自動綁定影片停止秒數。
- **Chrome PWA 與統一漢堡抽屜**：三頁共用左側滑出 `☰` 抽屜導覽（含 `📲 安裝成 App (PWA)` 按鈕），`/library` 食譜卡片右上角提供 YouTube 風格 `⋯` 隱藏選單收納次要設定。
- **原生 App 回退按鈕**：即時更新 `https://youtu.be/<video_id>?t=<seconds>` Deep Link，供不允許網頁嵌入之影片一鍵外開。

---

## 4. YouTube MCP Server 規格 (`youtube_server.py`)

基於 `FastMCP("youtube-mcp")` 實作，透過標準輸入輸出 (`stdio`) 提供 JSON-RPC 工具介面。

### 4.1 MCP Tools 清單（共 11 項）

| 工具名稱 (`@mcp.tool`) | 參數 | 功能與回傳行為 |
| :--- | :--- | :--- |
| `get_pending_or_active_recipe` | 無 | 讀取目前狀態；若為 `PENDING_CONFIRM` 會內嵌 `assistant_instruction` 引導 AI 詢問是否串接；若為 `ACTIVE` 則回傳完整時間軸逐字稿與資訊欄說明。 |
| `confirm_recipe_connection` | `accept: bool = True` | 確認串接並抓取逐字稿（狀態轉 `ACTIVE`），或取消串接（重置為 `IDLE`）。若影片無口白字幕但有資訊欄 (`description`)，自動啟用 `description-fallback`。 |
| `query_active_recipe_step` | `query: str` | 在 `ACTIVE` 食譜逐字稿中以 `±2` 句滑動視窗搜尋關鍵字，回傳 `matched_transcript`、`first_match_timestamp`、`first_match_seconds` 與 `seek_hint`；若字面未命中則自動退回資訊欄 + 全文時間軸。 |
| `seek_recipe_video` | `timestamp_or_query: str`, `label: str = ""` | 解析時間格式（`150`、`02:30`、`[01:02:03]`、`2分30秒`）或自動以關鍵字搜尋逐字稿與資訊欄章節（如 `2:19 電子墨水怎麼運作`），記錄 `player_command` 並 POST 本機 `share_bridge_server.py` 即時驅動手機跳段，同時回傳 `deep_link`。 |
| `control_recipe_video_playback` | `command: str = "pause"`, `seconds_offset: int = 10` | 語音控制手機播放器：`pause`（暫停）、`play`（繼續）、`rewind`（倒退 N 秒）、`forward`（快轉 N 秒）。 |
| `list_saved_recipes` | `category: str = ""`, `only_with_subtitles: bool = False` | 查詢 SQLite 食譜資料庫（`video_library.db`）已存影片，支援分類與字幕篩選，回傳影片清單、分類與字幕統計。 |
| `connect_saved_recipe` | `video_id_or_title: str` | 依影片 ID 或標題關鍵字從 SQLite 資料庫選片並一鍵串接，自動載入逐字稿進入 `ACTIVE` 狀態供語音問答。 |
| `add_cooking_note` | `note: str`, `video_timestamp: str = ""`, `video_id_or_title: str = ""` | 語音將做菜心得或調味微調寫入目前 `ACTIVE`（或指定）食譜的 `cooking_notes` 資料表（未收錄影片會自動補建）。 |
| `get_cooking_notes` | `video_id_or_title: str = ""` | 讀取目前 `ACTIVE`（或指定）食譜的所有歷史做菜筆記，供語音回顧。 |
| `search_youtube_videos` | `search_term: str`, `num_videos: int = 5` | 呼叫 YouTube Data API v3 搜尋影片並批次補齊觀看數、按讚數、片長等統計元數據（上限 50 筆）。 |
| `get_youtube_transcript` | `video_url_or_title: str` | 支援網址、11 碼 Video ID 或影片標題（自動搜尋第一筆）擷取帶 `[MM:SS]` 時間軸的逐字稿。 |

### 4.2 MCP Prompts 清單（共 2 項）
- `yeschef_cooking_assistant_prompt`：指導小智 AI 依照「檢查狀態 → 確認串接 → 料理語音問答 → 手機同步跳段與播放控制」四步驟互動。
- `analyze_youtube_content_prompt(search_term, num_videos=5)`：多影片綜合內容分析報告模板。

### 4.3 多層容錯與優雅降級設計
1. **套件版本相容**：`_fetch_transcript_entries` 透過 `hasattr(api, "fetch")` 同時支援 `youtube-transcript-api` v1.0+ 實例介面與 v0.6.x 靜態介面；語系優先順序為 `zh-TW → zh-Hant → zh-Hans → zh → en → en-US`，皆無則自動退回影片第一個可用語系。
2. **無 API Key 降級**：`fetch_video_metadata_optional` 在未設定 `YOUTUBE_API_KEY` 時靜默退回空 dict，由 `share_bridge_server.py` 透過免金鑰的 YouTube `oEmbed` 補齊標題與頻道名。
3. **純配樂食譜降級**：`confirm_recipe_connection` 在抓取字幕失敗時，自動檢查 `description` 是否存在並以 `language="description-fallback"` 寫入狀態，確保純配樂料理影片仍可問答。

---

## 5. 小智 AI 雲端 MCP 橋接管線 (`mcp_pipe.py`)

`mcp_pipe.py` 是一個輕量級 Protocol Adapter，將只支援本地 `stdio` 的 `youtube_server.py` 暴露給小智 AI 雲端 WebSocket (`MCP_ENDPOINT`)：

- **三路併發協程 (`asyncio.gather`)**：
  1. `pipe_websocket_to_process`：將雲端 WebSocket 收到的 JSON-RPC 請求寫入子程序 `stdin`。
  2. `pipe_process_to_websocket`：逐行讀取子程序 `stdout`（設定 `limit=10 * 1024 * 1024` 即 10MB 緩衝區，避免長影片逐字稿超出預設 64KB `StreamReader` 上限）並回傳雲端 WebSocket。
  3. `pipe_process_stderr`：轉印子程序除錯日誌。
- **高可用連線維護**：
  - WebSocket 心跳設定 `ping_interval=20, ping_timeout=20`。
  - 斷線時採用 **指數退避重連 (`INITIAL_BACKOFF=1s` → `MAX_BACKOFF=60s`)**，且於每次連線結束的 `finally` 區塊確實 `terminate()` / `kill()` 回收舊子程序，避免殭屍程序累積。

---

## 6. M5Stack CoreS3 嵌入式韌體 (`m5stack_cores3/cores3_yeschef.ino`)

- **硬體平台**：M5Stack CoreS3 (ESP32-S3, 320×240 電容觸控螢幕, 內建喇叭)。
- **相依函式庫**：`M5Unified`（或 `M5CoreS3`，透過 C++ `__has_include` 自動偵測相容）、`M5GFX`、`ArduinoJson` (v7 `JsonDocument`)。
- **運作機制**：
  - 使用非阻塞 `millis()` 計時器每 `2000ms` 輪詢 `GET /api/m5/poll`，僅在 `status` 或 `video_id` 變更時重繪螢幕避免閃爍。
  - 進入 `PENDING_CONFIRM` 時，喇叭發出 `1200Hz` + `1600Hz` 雙音提示，並在螢幕底部繪製左半邊 `[YES (Connect)]` (`x: 10~155, y >= 165`) 與右半邊 `[NO (Cancel)]` (`x: 165~315, y >= 165`) 觸控按鈕，點擊即發送 `POST /api/m5/confirm`。

---

## 7. 環境建置、啟動部署與測試驗證

### 7.1 環境安裝與 `.env` 設定

```bash
# 1. 建立虛擬環境並安裝相依套件
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt

# 2. 複製並編輯環境變數
cp .env.example .env
```

`.env` 必填欄位說明：
- `YOUTUBE_API_KEY`（選填，建議設定）：Google Cloud Console 申請之 YouTube Data API v3 金鑰，用於影片搜尋與取得完整資訊欄說明。
- `MCP_ENDPOINT`（串接小智必填）：從小智後台 (`xiaozhi.me`) 智能體「配置角色 → MCP 接入點」複製之 `wss://...` 網址。

### 7.2 啟動完整三常駐服務

```bash
# 終端 1：啟動手機分享、M5Stack 與 /player 同步伺服器 (Port 8000)
.venv/bin/python share_bridge_server.py

# 終端 2：建立 Cloudflare Tunnel 公開 HTTPS/WSS 通道（無每月請求上限）
cloudflared tunnel --url http://127.0.0.1:8000

# 終端 3：啟動小智 AI 雲端 MCP 橋接器（自動拉起 youtube_server.py）
.venv/bin/python mcp_pipe.py
```

### 7.3 自動化測試與端到端模擬

```bash
# 執行全部 12 項單元與整合測試（完全離線，隔離狀態檔與測試資料庫）
.venv/bin/python -m unittest test_server.py -v

# 執行三步驟端到端模擬流程
.venv/bin/python simulate_flow.py
```

---

## 8. 常見問題與故障排除 (Troubleshooting)

| 問題現象 | 常見原因 | 解決方式 |
| :--- | :--- | :--- |
| 手機無法連線電腦區網 IP (`Connection timed out`) | Wi-Fi AP 用戶端隔離或手機位於 4G/5G 網路 | 改用 `cloudflared tunnel --url http://127.0.0.1:8000` 產生的公開 `https://*.trycloudflare.com` 網址。 |
| `ngrok` 出現 `ERR_NGROK_727` | 免費版每月 HTTP 請求額度已滿 | 已改用無請求上限的 `cloudflared`（Cloudflare Tunnel）。 |
| 料理影片串接時回報無字幕 | 該影片僅有背景音樂，未開啟 CC 字幕 | 確認 `.env` 已設定 `YOUTUBE_API_KEY`，系統會自動降級抓取影片資訊欄 (`description`) 內的食譜說明。 |
| `/player` 跳轉秒數時沒有自動播放聲音 | iOS Safari / Android Chrome 阻擋未經互動的自動播音 | 打開 `/player` 後點擊一次黃色「啟用手機自動播放與語音跳段音效」橫幅即可解鎖。 |
| `share_bridge_server.py` 啟動報錯 `Errno 48: Address already in use` | Port `8000` 已有先前啟動的伺服器佔用 | 透過 `lsof -i :8000` 結束舊程序，或以 `YESCHEF_PORT=8001` 指定新埠號。 |
| Arduino IDE 編譯報錯 `M5CoreS3.h: No such file or directory` | 未安裝硬體抽象層函式庫 | 在 Arduino Library Manager 安裝 `M5Unified` 與 `ArduinoJson` 即可直接編譯。 |
