# 執行報告 (Report) - `bendelpino/youtube-mcp` 實作

## 1. 任務摘要
依據 `bendelpino/youtube-mcp` 的架構與規格，於工作區 `/Users/stigersmile/Desktop/Antigravity/YoutubeMCP` 完整實現了基於 Model Context Protocol (MCP) 的 YouTube Server，並建立獨立虛擬環境、相依套件清單與單元測試驗證。

---

## 2. 專案檔案結構
- `youtube_server.py`：YouTube MCP Server 主程式（支援 `mcp` 1.x 與 2.x SDK，以及 `youtube-transcript-api` 新舊版 API）。
- `requirements.txt`：專案環境鎖定之 Python 相依套件清單。
- `.env.example`：環境變數設定範本（`YOUTUBE_API_KEY`）。
- `test_server.py`：單元測試腳本，涵蓋影片 ID 解析、時間軸格式化、搜尋 API 模擬、逐字稿擷取與 MCP 工具/提示詞註冊檢查。
- `README.md`：完整安裝、API 金鑰申請與 Claude Desktop / Antigravity MCP 整合說明。

---

## 3. 已實現功能一覽

| 名稱 | 類型 | 參數 | 功能說明 |
| :--- | :--- | :--- | :--- |
| `search_youtube_videos` | Tool (`@mcp.tool`) | `search_term: str`, `num_videos: int = 5` | 透過 YouTube Data API v3 搜尋影片（最多 50 筆），回傳標題、頻道、說明、發佈時間、網址、縮圖、觀看次數、按讚數與影片長度等元數據。 |
| `get_youtube_transcript` | Tool (`@mcp.tool`) | `video_url_or_title: str` | 支援輸入 YouTube 網址（`watch?v=`、`youtu.be/`、`shorts/`）、11 碼影片 ID 或影片標題（自動透過 API 搜尋），提取含 `[MM:SS]` 時間軸的完整逐字稿與純文字內容。 |
| `analyze_youtube_content_prompt` | Prompt (`@mcp.prompt`) | `search_term: str`, `num_videos: int = 5` | 產生結構化的多影片分析提示詞模板，引導 AI 依序執行搜尋、提取逐字稿並產出主題綜合報告。 |

---

## 4. 測試與驗證結果
執行 `.venv/bin/python -m unittest test_server.py -v`，共 6 項測試全數通過（`OK`）：
- `test_extract_video_id`：驗證標準網址、短網址、Shorts 與 11 碼 ID 解析正確。
- `test_format_timestamp`：驗證 `MM:SS` 與 `HH:MM:SS` 時間軸轉換。
- `test_search_youtube_videos_mocked`：驗證搜尋工具與統計資訊整合輸出格式。
- `test_get_youtube_transcript_mocked`：驗證逐字稿與時間軸合併輸出。
- `test_analyze_youtube_content_prompt`：驗證提示詞模板生成。
- `test_mcp_registration`：驗證 MCP Server 成功註冊 `search_youtube_videos`、`get_youtube_transcript` 與 `analyze_youtube_content_prompt`。

---

# 程式碼深度分析報告 (2026-11-27)

## 1. 專案架構與功能概覽
本專案是一個基於 **Model Context Protocol (MCP)** 的 YouTube 伺服器實作（參考 `bendelpino/youtube-mcp`），讓支援 MCP 的 AI 客戶端（如 Claude Desktop、Antigravity）能直接查詢 YouTube 影片資訊並擷取逐字稿。

- **主程式 (`youtube_server.py`, 381 行)**：
  - **MCP 伺服器初始化**：相容 `mcp` 2.x (`mcp.server.mcpserver.MCPServer`) 與 1.x (`mcp.server.fastmcp.FastMCP`)。
  - **輔助函式**：
    - `get_youtube_service()`：載入 `YOUTUBE_API_KEY` 並初始化 Google YouTube Data API v3 客戶端。
    - `extract_video_id(url_or_id)`：支援 11 碼 ID、標準網址 (`youtube.com/watch?v=`)、短網址 (`youtu.be/`)、Shorts/Embed/Live 網址及文字內嵌網址解析。
    - `format_timestamp(seconds)`：將秒數轉為 `MM:SS` 或 `HH:MM:SS` 時間軸格式。
    - `_fetch_transcript_entries(video_id, preferred_languages)`：雙版本相容 `youtube-transcript-api` v1.0+ 實例方法 (`api.fetch` / `api.list`) 與舊版 v0.6.x 靜態方法 (`get_transcript` / `list_transcripts`)，預設優先順序為 `["zh-TW", "zh-Hant", "zh-Hans", "zh", "en", "en-US"]`，若無匹配語言則自動 fallback 至第一個可用字幕。
  - **MCP Tools & Prompts**：
    - `@mcp.tool() search_youtube_videos(search_term, num_videos=5)`：先呼叫 `search().list()` 取得影片清單，再批次呼叫 `videos().list()` 補齊觀看數、按讚數、留言數與影片長度 (`contentDetails.duration`)，避免 N+1 API 請求問題。
    - `@mcp.tool() get_youtube_transcript(video_url_or_title)`：若輸入非網址或 11 碼 ID，會自動呼叫 YouTube Search API 搜尋最相關的一部影片；即使未設定 `YOUTUBE_API_KEY`，只要傳入網址或 ID 仍可獨立擷取逐字稿（Graceful Degradation）。
    - `@mcp.prompt() analyze_youtube_content_prompt(search_term, num_videos=5)`：回傳結構化五步驟分析提示詞，引導 AI 搜尋、抓逐字稿並綜合比較多部影片觀點與時間軸引用。
- **測試套件 (`test_server.py`, 121 行)**：
  - 使用 `unittest` 與 `unittest.mock` 進行離線單元測試與非同步 MCP 註冊檢查，6 項測試全數通過。

## 2. 程式優點與亮點
1. **跨版本相容性高**：同時處理了 `mcp` SDK 1.x/2.x 與 `youtube-transcript-api` 0.6.x/1.x 的 Breaking Changes。
2. **API 配額最佳化與優雅降級**：搜尋影片時將多個 `videoId` 以逗號串接一次查詢統計資料；擷取逐字稿時把 YouTube Data API 的 Metadata 補充包在 `try...except` 中，無 API Key 時不影響核心字幕擷取。
3. **錯誤處理統一**：所有 Tool 皆捕獲 `ValueError`、`HttpError` 與一般例外，統一回傳結構化 JSON 錯誤訊息，避免 MCP Server 崩潰。

## 3. 潛在問題與改善建議
1. **工作區路徑與虛擬環境不一致**：
   - 專案資料夾已由 `/Users/stigersmile/Desktop/Antigravity/YoutubeMCP` 重新命名或移動為 `/Users/stigersmile/Desktop/Antigravity/yesChef`，導致 `.venv/bin/` 內的腳本 shebang 仍指向舊路徑 `YoutubeMCP`，且 `README.md` 中的 MCP 設定範例路徑也還是 `YoutubeMCP`。
2. **`extract_video_id` 對 11 字元英文單字/標題的誤判風險**：
   - `re.fullmatch(r"[A-Za-z0-9_-]{11}", text)` 會將任何剛好 11 個字元且不含空白的標題或搜尋詞（例如 `"Python_Tutorial"` 若剛好 11 碼如 `"FastAPI_MCP"`）直接視為 `video_id`，跳過標題搜尋並導致抓取逐字稿失敗。建議在無此影片時 fallback 至標題搜尋。
3. **YouTube Service 重複建立**：
   - 每次呼叫 `get_youtube_service()` 都會重新執行 `googleapiclient.discovery.build("youtube", "v3", ...)` 並解析 discovery document。建議使用 `@functools.lru_cache` 快取 client 實例以提升回應速度。
4. **長影片逐字稿 Token 消耗管理**：
   - `get_youtube_transcript` 同時回傳 `full_text` 與 `timestamped_transcript` 兩份完整內容，對於 1 小時以上的長影片，JSON 大小會翻倍並佔用大量 LLM Context Window。建議可新增選填參數（如 `include_full_text: bool = False` 或 `max_chars: Optional[int] = None`）。

---

# 執行報告 (Report) - 手機分享食譜影片 + M5Stack CoreS3 觸發 + 小智 YouTube MCP 對話實作 (2026-11-27)

## 1. 任務摘要
依據使用者需求，完成以下三步驟端到端系統實作：
1. **手機按「分享 傳送食譜影片連結」**：透過 `HTTP POST /api/share` 把 YouTube 網址傳送給後端主機，自動提取影片 ID 與標題並進入 `PENDING_CONFIRM` 待確認狀態。
2. **觸發 M5Stack CoreS3 詢問是否串接資訊**：後端透過 WebSocket (`/api/m5/ws`) 與 HTTP 輪詢 (`/api/m5/poll`) 觸發 M5Stack CoreS3 顯示「收到手機分享的食譜影片：《標題》，是否串接資訊？」，支援 **CoreS3 觸控螢幕點擊確認 (`POST /api/m5/confirm`)** 或 **對小智語音確認 (`confirm_recipe_connection` MCP Tool)**，自動擷取帶時間軸的食譜逐字稿並切換為 `ACTIVE` 狀態。
3. **透過小智擴充 YouTube MCP 對話詢問**：小智 AI 可直接呼叫 `get_pending_or_active_recipe` 與 `query_active_recipe_step` 查詢目前已串接食譜的食材清單、步驟與 `[MM:SS]` 時間軸細節。

## 2. 新增與更新檔案清單
- `recipe_state.py`：跨程序共享食譜狀態管理器（原子寫入 `active_recipe.json`，管理 `IDLE` $\rightarrow$ `PENDING_CONFIRM` $\rightarrow$ `ACTIVE` 狀態轉換與逐字稿關鍵字檢索）。
- `youtube_server.py`：擴充小智食譜專用 MCP Tools (`get_pending_or_active_recipe`、`confirm_recipe_connection`、`query_active_recipe_step`) 與 `yeschef_cooking_assistant_prompt`。
- `share_bridge_server.py`：基於 Starlette + Uvicorn 的 HTTP & WebSocket 橋接伺服器，提供 `POST /api/share`、`GET /api/m5/poll`、`POST /api/m5/confirm`、`WS /api/m5/ws` 及內建手機/CoreS3 測試網頁 (`GET /`)。
- `m5stack_cores3/cores3_yeschef.ino`：M5Stack CoreS3 專屬 Arduino 韌體（支援喇叭提示音、320x240 電容觸控按鈕確認與狀態同步）。
- `xiaozhi_mcp_config.json`：修正為 `yesChef` 路徑的小智 / MCP 客戶端掛載設定檔。
- `simulate_flow.py`：三步驟全流程端到端互動模擬腳本。
- `test_server.py` & `README.md`：新增三步驟整合測試與完整使用文件。

## 3. 測試與驗證結果
1. **單元與整合測試 (`.venv/bin/python -m unittest test_server.py -v`)**：
   - 共 **7 項測試全數通過 (`OK`)**，包含新增的 `test_mobile_share_m5_confirm_and_mcp_chat_flow`，完整驗證 `POST /api/share` $\rightarrow$ `GET /api/m5/poll` $\rightarrow$ `POST /api/m5/confirm` $\rightarrow$ MCP `query_active_recipe_step` 對話檢索。
2. **全流程模擬 (`.venv/bin/python simulate_flow.py`)**：
   - 成功模擬手機分享紅燒牛肉麵食譜網址、CoreS3 跳出詢問並確認串接、以及透過 MCP 詢問「需要準備哪些食材？」與「牛肉要燉多久？」並精準回傳 `[MM:SS]` 時間軸逐字稿。

## 4. 手機 YouTube App 原生「分享」功能串接說明
- 本機區網 IP 為 `192.168.0.107`（目標端點：`http://192.168.0.107:8000/api/share`）。
- `share_bridge_server.py` 的 `_parse_incoming_share_request` 已支援 JSON (`{"url": "..."}`)、Form 表單 (`url=...`) 與純文字內嵌網址，因此可直接透過 **iOS 內建「捷徑 (Shortcuts)」** 或 **Android「HTTP Shortcuts」** 掛載至手機系統的原生「分享表單 (Share Sheet)」。
- 已於背景啟動 `share_bridge_server.py` 服務（監聽 `http://0.0.0.0:8000`，區網網址 `http://192.168.0.107:8000`）。
- 診斷並修復 `403 Client Error: Forbidden` 問題：原因為先前背景程序受限於終端環境無外網連線權限 (`Request to GET /watch on www.youtube.com not allowed by policy`)，已重新以具備完整外網連線權限的模式重啟 `share_bridge_server.py`，使其能直接向 `www.youtube.com` 取得影片標題與逐字稿。
- 排查手機 HTTP Shortcuts 連線錯誤 (`failed to connect to /192.168.0.107 (port 80) from /192.168.0.102 after 10000ms`)：原因為手機 HTTP Shortcuts 的 URL 漏寫了 `:8000` 通訊埠（預設連往 Port 80），只需將 URL 改為 `http://192.168.0.107:8000/api/share` 即可。
- 排查手機連往 `192.168.0.107:8000` 逾時 (`failed to connect to /192.168.0.107 (port 8000) from /192.168.0.102 after 10000ms`)：
  - 經 `ping 192.168.0.102` 與 `arp -a` 檢測，Mac (`192.168.0.107`) 對手機 (`192.168.0.102`) 回傳 `No route to host`，代表目前環境有 **Wi-Fi AP 隔離 (Client Isolation)**、**不同路由器/訪客網路**，或 Android 的 **HTTP Shortcuts 未開啟局部網路 / 明文 HTTP 連線限制**。
  - 本機已安裝 `/opt/homebrew/bin/ngrok`，可一鍵啟動 `ngrok http 8000` 取得公開 HTTPS 網址，徹底繞過區網 Wi-Fi 隔離限制（甚至在 4G/5G 行動網路下也能直接從手機分享至後端）。
- 使用者將裝置統一連接至 2.4G Wi-Fi 後，本機最新區網 IP 變更為 `192.168.0.105`，已重新啟動 `share_bridge_server.py`（端點：`http://192.168.0.105:8000/api/share`）。
- 解決 Arduino IDE `M5CoreS3.h: No such file or directory` 編譯錯誤：將 `m5stack_cores3/cores3_yeschef.ino` 更新為支援 `M5Unified.h` 與 `M5CoreS3.h` 自動偵測並統一使用 `M5.` 物件 API（且相容 ArduinoJson v7 `JsonDocument`），並提供 Arduino Library Manager 安裝步驟。
- 說明小智 AI 擴充 MCP 設定方式：所有新增的食譜工具（`get_pending_or_active_recipe`、`confirm_recipe_connection`、`query_active_recipe_step`）皆已整合在同一個 `youtube_server.py` MCP Server 內，只需在小智的 `mcp_config.json`（搭配 `mcp_pipe.py` 接入點）或小智後台掛載 `yeschef-youtube` 即可一次啟用全部 5 個 MCP Tools。
- 已重新在背景啟動 `share_bridge_server.py` (Port 8000，支援完整外網與區網 `http://192.168.0.105:8000` 連線)。

---

# 執行報告 (Report) - 啟動後台與 ngrok 公開連線通道 (2026-12-01)

## 1. 執行項目與結果
1. **啟動後台伺服器 (`share_bridge_server.py`)**：
   - 已於背景啟動並監聽 `http://0.0.0.0:8000`（PID `3030`，具備完整外網權限可擷取 YouTube 標題與逐字稿）。
2. **更新並啟動 `ngrok` 通道**：
   - 原本本機安裝的 `ngrok` 版本為 `3.22.1`，因低於帳號最低版本要求 (`3.30.0`, `ERR_NGROK_121`)，已執行 `ngrok update` 成功更新至 **`3.39.13`**。
   - 已於背景啟動 `ngrok http 8000`，成功建立公開 HTTPS 通道：
     - **公開後台首頁**：`https://d8d9-219-91-53-106.ngrok-free.app`
     - **手機分享 POST 端點 (`HTTP Shortcuts` / `iOS 捷徑`)**：`https://d8d9-219-91-53-106.ngrok-free.app/api/share`
     - **M5Stack CoreS3 輪詢端點**：`https://d8d9-219-91-53-106.ngrok-free.app/api/m5/poll`
     - **M5Stack CoreS3 確認端點**：`https://d8d9-219-91-53-106.ngrok-free.app/api/m5/confirm`

---

# 執行報告 (Report) - 目前軟體執行與操作流程總整理 (2026-12-01)

## 1. 事前啟動服務（電腦端）
1. **後端分享與 M5Stack 橋接伺服器**（目前已啟動中）：
   - 指令：`.venv/bin/python share_bridge_server.py`
   - 監聽：`http://0.0.0.0:8000`
2. **ngrok 外網通道**（目前已啟動中，供手機跨網路連線）：
   - 指令：`ngrok http 8000`
   - 目前公開網址：`https://d8d9-219-91-53-106.ngrok-free.app`
3. **小智 MCP 接入橋接**：
   - 透過小智 `mcp_pipe.py` 指向 `/Users/stigersmile/Desktop/Antigravity/yesChef/youtube_server.py`（參考 `xiaozhi_mcp_config.json`），讓小智雲端能呼叫本地的 5 個食譜與 YouTube MCP 工具。

## 2. 三步驟實際操作流程
- **步驟 1（手機分享傳送連結）**：在手機 YouTube App 點擊「分享」$\rightarrow$ 選取 `yesChef`（HTTP Shortcuts / iOS 捷徑），發送 `POST https://d8d9-219-91-53-106.ngrok-free.app/api/share`，後端自動寫入 `active_recipe.json` (`status = PENDING_CONFIRM`)。
- **步驟 2（M5Stack CoreS3 觸發詢問與確認串接）**：
  - **方案 A（維持小智語音韌體）**：喚醒 CoreS3 小智詢問「剛才手機傳了什麼食譜？」，小智呼叫 `get_pending_or_active_recipe` 並語音詢問是否串接；回答「好，串接」即觸發 `confirm_recipe_connection(accept=True)` 抓取逐字稿。
  - **方案 B（燒錄專用觸控韌體 `cores3_yeschef.ino` 或開啟網頁後台）**：自動輪詢 `/api/m5/poll` 彈出藍底確認畫面與提示音，點擊螢幕 `[YES (Connect)]` 發送 `POST /api/m5/confirm` 抓取逐字稿 (`status = ACTIVE`)。
- **步驟 3（透過 YouTube MCP 對話詢問）**：狀態變為 `ACTIVE` 後，直接對 M5Stack CoreS3（小智）語音提問食材清單、調味料比例、料理步驟或時間火候，小智自動呼叫 `query_active_recipe_step` 與 `get_pending_or_active_recipe` 回傳含 `[MM:SS]` 時間軸的精準解答。
- **實機分享驗證與純背景音樂食譜增強 (`QDVG8ihIo6Q`)**：
  - 手機成功透過 ngrok 端點傳入《【輕食食譜】油醋汁雞胸肉沙律》（頻道：`COOK1COOK煮一煮食譜網`），後端狀態已進入 `PENDING_CONFIRM`。
  - 針對此類「影片內僅有配樂、食譜寫在 YouTube 資訊欄 (`description`)」的料理影片，已強化 `confirm_recipe_connection` 與 `query_active_recipe_step`，使其同時回傳並備援使用影片資訊欄說明，確保小智在無口白字幕的料理影片中仍能完整回答食材與做法。
- **在專案內直接內建小智 AI 橋接器 (`mcp_pipe.py`)**：
  - 於 `.venv` 安裝 `websockets==17.4` 並更新 `requirements.txt`。
  - 建立 `/Users/stigersmile/Desktop/Antigravity/yesChef/mcp_pipe.py`，自動讀取 `.env` 中的 `MCP_ENDPOINT` 並免參數自動啟動本地 `youtube_server.py` 與小智雲端雙向橋接。
- **成功連線小智 AI 雲端 MCP 接入點**：
  - 已在背景啟動 `mcp_pipe.py`，Log 確認：`✅ 成功連上小智 AI 雲端 MCP 接入點！` 並成功拉起本地 `youtube_server.py` 子程序（目前 `share_bridge_server.py`、`ngrok` 與 `mcp_pipe.py` 三大常駐服務全數在線運作中）。


---

# 執行報告 (Report) - YesChef Codebase 架構展示與核心學習重點 (2026-12-01)

## 1. 專案全貌與檔案結構盤點
YesChef 是一個結合 **手機端分享 (iOS/Android)**、**IoT 嵌入式硬體 (M5Stack CoreS3)** 與 **AI 語音代理人協定 (Model Context Protocol, MCP × 小智 AI)** 的跨端智慧廚房助手系統，總計約 1,800 行精煉程式碼：
- **`youtube_server.py` (664 行)**：基於 `FastMCP` 的核心 MCP Server，提供 5 個 `@mcp.tool()`（搜尋影片、抓逐字稿、讀取食譜狀態、確認串接、步驟關鍵字查詢）與 2 個 `@mcp.prompt()`。
- **`share_bridge_server.py` (356 行)**：基於 `Starlette` + `Uvicorn` 的非同步 HTTP/WebSocket 橋接伺服器，接收手機 `/api/share` 推播、服務 M5Stack CoreS3 的 WebSocket (`/api/m5/ws`) 與 HTTP 輪詢 (`/api/m5/poll`, `/api/m5/confirm`)，並內建單頁式 Web 測試控制台 (`/`)。
- **`recipe_state.py` (165 行)**：跨程序共享狀態機（`IDLE` $\rightarrow$ `PENDING_CONFIRM` $\rightarrow$ `ACTIVE`），透過 `tempfile.mkstemp` + `os.replace` 原子寫入 `active_recipe.json`，同步獨立運行的 HTTP 伺服器與 MCP 子程序，並實作帶上下文視窗 (`context_window=2`) 的食譜片段檢索。
- **`mcp_pipe.py` (164 行)**：小智 AI 雲端接入點橋接器，利用 `asyncio` 雙向管道將雲端 WebSocket (`wss://...`) 與本地 `youtube_server.py` 的 `stdin`/`stdout` JSON-RPC 串流無縫轉發，具備 10MB 大緩衝區與指數退避自動重連。
- **`m5stack_cores3/cores3_yeschef.ino` (192 行)**：ESP32-S3 (M5Stack CoreS3) C++ 韌體，透過 `M5Unified` 驅動喇叭提示音、320x240 電容觸控 UI 與非阻塞輪詢。
- **`simulate_flow.py` (81 行) & `test_server.py` (205 行)**：無須真實硬體與外部 API 金鑰即可獨立驗證三步驟完整流程的端到端模擬器與 `unittest` 單元測試套件。

## 2. 從此 Codebase 可以學到的 7 大工程設計精華
1. **MCP (Model Context Protocol) 實戰與「面向 Agent 的工具設計 (Agent-Ergonomic Tools)」**：在工具回傳 JSON 中動態附上 `assistant_instruction`，主動引導語音大模型下一步該詢問使用者或呼叫哪個工具。
2. **通訊協定轉接器模式 (Protocol Adapter — `stdio` ⇄ `WebSocket`)**：透過 `mcp_pipe.py` 學習如何用 `asyncio.gather` 同時處理 WebSocket 收發與本地子程序 `stdin/stdout/stderr` 管線，並搭配 Exponential Backoff 打造高可用長連線。
3. **極簡卻可靠的跨程序通訊 (Lock-Free Atomic File IPC)**：不依賴 Redis 或資料庫，使用暫存檔寫入後執行 POSIX `os.replace()`，避免 HTTP 伺服器與 MCP Server 同時讀寫 JSON 時發生 Race Condition 或讀到半截損毀檔案。
4. **多模態狀態機同步 (Multimodal Human-in-the-Loop)**：同一套狀態機同時支援「實體螢幕觸控 (`POST /api/m5/confirm`)」、「語音對話確認 (`confirm_recipe_connection`)」與「網頁控制台」三種互動入口。
5. **真實世界的多層優雅降級 (Graceful Degradation & Fallbacks)**：
   - 沒設 `YOUTUBE_API_KEY` 時自動退回免金鑰的 YouTube `oEmbed` 抓影片標題；
   - 遇到「只有背景音樂、沒有口白字幕」的料理影片時，自動退回抓取影片資訊欄 (`description`) 作為食譜來源；
   - 同時相容 `youtube-transcript-api` v0.6 舊版與 v1.0+ 新版介面；
   - 手機分享端點同時相容 JSON、Form表單、Query 參數與混雜文字的純文字網址擷取。
6. **免向量資料庫的輕量上下文檢索 (Context-Window Snippet Search)**：針對食譜逐字稿長度適中的特性，採用關鍵字匹配加上前後 `±2` 句時間軸滑動視窗 (`context_window=2`)，無須額外 Embedding 成本即可保留完整料理語意與 `[MM:SS]` 時間點。
7. **軟硬體解耦測試與可觀測性 (Hardware-Decoupled Testing)**：透過內建 HTML 測試面板、`Starlette TestClient` 與 `unittest.mock.patch`，在沒有接上 M5Stack 實體機或沒有網路時，依然能完整跑通並驗證所有硬體與雲端互動邏輯。


---

# 執行報告 (Report) - 時間軸片段搜尋 (`query_active_recipe_step`) 提問與回傳機制說明 (2026-12-01)

## 1. 實測與機制驗證
- 檢視目前 `active_recipe.json` 實際處於 `ACTIVE` 狀態的影片（《Kodak SlideTag 為什麼一推出就爆紅？》，共 257 句帶時間軸片段），並實測呼叫 `youtube_server.query_active_recipe_step("e-ink")`。
- 驗證 `recipe_state.search_snippets_in_active_recipe(query, context_window=2)` 行為：
  1. **有命中關鍵字 (`match_count > 0`)**：精準命中 `[00:09]` 與 `[02:21]` 兩處，並自動向外擴展前後各 2 句（`[00:05]~[00:12]` 與 `[02:17]~[02:25]`），共回傳 `match_count: 10` 行帶 `[MM:SS]` 的 `matched_transcript` 與影片資訊欄 `description`。
  2. **字面未命中 (`match_count == 0`)**：自動觸發 Fallback，回傳 `description` + 完整 `timestamped_transcript`，確保跨語系提問（例如中文問英文字幕影片）或同義詞提問時，小智 AI 仍能正確回答並標註時間點。


---

# 執行報告 (Report) - 回傳手機驅動 YouTube 影片跳轉時間軸片段架構設計 (2026-12-01)

## 1. 核心技術挑戰
1. **單向 HTTP 限制**：手機最初發送 `POST /api/share` 後連線即結束，後續由小智語音觸發跳轉時，需要一條「**後端主動推播至手機 (Server-to-Phone Push)**」的通道。
2. **跨程序通知**：`youtube_server.py` 運行於 `mcp_pipe.py` 子程序，而手機連線在 `share_bridge_server.py` (Port 8000)，需透過本地 `POST http://127.0.0.1:8000/api/phone/seek`（或共享狀態檔 `seek_event`）觸發即時推播。
3. **手機播放器控制權**：原生 YouTube App 不開放外部背景 API 直接對播放中畫面執行 `seekTo()`，因此依使用習慣分為「Web 內嵌播放器無縫跳轉」與「原生 YouTube App Deep Link 推播跳轉」兩大路線。

## 2. 三大可行實作方案比較
- **方案 A（最推薦｜免沾手無縫跳轉）：YesChef 手機 Web 伴侶播放器 (`WebSocket` + `YouTube IFrame API`)**
  - 在 `share_bridge_server.py` 新增 `/player` 頁面與 `/api/phone/ws` WebSocket 通道，內嵌官方 YouTube IFrame Player。
  - 在 `youtube_server.py` 新增 MCP Tool `seek_recipe_video(seconds, reason)`（並可附帶支援暫停/播放）。
  - 小智呼叫工具 $\rightarrow$ POST 本地 `share_bridge_server.py` $\rightarrow$ WebSocket 推播 `{event: "seek", seconds: 150}` $\rightarrow$ 手機網頁執行 `player.seekTo(150, true)` 毫秒級無縫跳段（免重載、免手點、iOS/Android 皆通）。
- **方案 B（原生 YouTube App 派）：推播通知 (`ntfy` / `Bark`) + 時間軸 Deep Link (`?t=150s`)**
  - 後端呼叫 `Bark` (iOS) 或 `ntfy.sh` (iOS/Android) 發送帶 `https://youtu.be/<ID>?t=150` 或 `youtube://watch?v=<ID>&t=150` 的推播；點擊通知即喚起原生 YouTube App 跳至該秒數（Android 搭配 MacroDroid 甚至可免點擊自動前景跳轉）。
- **方案 C（硬體輔助）：M5Stack CoreS3 螢幕動態顯示帶秒數 QR Code**
  - 將 `https://youtu.be/<ID>?t=150` 推播給 CoreS3 渲染 QR Code，手機掃碼直達。


---

# 執行報告 (Report) - 本地 Git 版本控制、手機語音同步播放器 (`/player`) 實作與 ngrok 全服務啟動 (2026-12-03)

## 1. 本地 Git 儲存庫建立與提交紀錄
- 建立 `.gitignore`（排除 `.env` API 金鑰與 Token、`.venv/`、`__pycache__/`、`active_recipe.json` 等執行期狀態檔），確保機密資訊不外洩。
- 初始化本地 Git 儲存庫（分支 `main`）並建立清晰的版本紀錄：
  1. `ba28f20`：`chore: initial commit of YesChef MCP and M5Stack bridge codebase`（完整保存原始基準版本）
  2. `d7c0672`：`feat: add mobile WebSocket video player and voice timestamp seek MCP tools`（新增手機同步播放器與語音跳段功能）

## 2. 新增「小智語音驅動手機影片跳至時間軸片段」功能
- **`recipe_state.py`**：新增遞增序號 `player_command` (`seq`, `action`, `seconds`, `delta`, `label`) 與 `record_player_command()`，兼顧跨程序狀態同步與斷線補發。
- **`share_bridge_server.py`**：
  - 新增 `GET /player` 手機專用暗色系廚房同步播放器（內嵌官方 YouTube IFrame Player API、可點擊互動式時間軸逐字稿、一鍵跳轉原生 YouTube App `?t=秒數` 按鈕）。
  - 新增 `WS /api/phone/ws`、`GET /api/phone/state` 與 `POST /api/phone/control`，實現 `<50ms` WebSocket 即時跳段推播與 3 秒輪詢雙保險。
- **`youtube_server.py`**：
  - 新增 `@mcp.tool() seek_recipe_video(timestamp_or_query, label)`：支援直接傳入秒數 (`150`)、時間格式 (`02:30`)、中文口語 (`2分30秒`)，或**直接傳入步驟/章節關鍵字**（如 `慢燉`、`e-ink`、`電子墨水`，同時檢索逐字稿與影片資訊欄章節時間軸）。
  - 新增 `@mcp.tool() control_recipe_video_playback(command, seconds_offset)`：支援 `pause`、`play`、`rewind`（倒退 N 秒）、`forward`（快轉 N 秒）。
- **`test_server.py`**：新增時間軸解析、`/player` 頁面、`/api/phone/ws` WebSocket 推播與 `seek_recipe_video` 整合測試，共 **8 項測試全數通過 (`OK`)**。

## 3. 常駐服務與最新 `ngrok` 公開連線網址
三大服務皆已在背景成功啟動並連線：
1. **`share_bridge_server.py`**：監聽 `http://0.0.0.0:8000` (PID `4995`)
2. **`mcp_pipe.py`**：已成功連上小智 AI 雲端 MCP 接入點並啟動本地 `youtube_server.py` (PID `5533`)，小智現可使用全部 **7 個 MCP Tools**
3. **`ngrok http 8000`**：公開 HTTPS 通道已建立：
   - **📱 手機語音同步播放器（做菜時打開此頁）**：`https://e670-219-91-53-106.ngrok-free.app/player`
   - **⚙️ Web 測試控制台**：`https://e670-219-91-53-106.ngrok-free.app/`
   - **📤 手機分享捷徑 POST 端點 (`HTTP Shortcuts` / `iOS 捷徑`)**：`https://e670-219-91-53-106.ngrok-free.app/api/share`


---

# 執行報告 (Report) - Git 版本紀錄查詢 (2026-12-03)

## 1. 目前分支與標籤狀態
- **分支 (Branches)**：目前僅有 `main` 分支（`HEAD -> main`）。
- **標籤 (Tags)**：無（尚未建立任何 Git Tag）。

## 2. Commit 歷史紀錄（由新到舊，共 2 筆）
1. **`d7c0672`** (`HEAD -> main`)
   - **日期**：`2026-12-03 10:35:40 +0800`
   - **作者**：`PETER <stigersmile@gmail.com>`
   - **訊息**：`feat: add mobile WebSocket video player and voice timestamp seek MCP tools`
   - **變更範圍**：修改 4 個檔案（`recipe_state.py`、`share_bridge_server.py`、`test_server.py`、`youtube_server.py`），共 `+885 / -8` 行。
2. **`ba28f20`**
   - **日期**：`2026-12-03 10:31:46 +0800`
   - **作者**：`PETER <stigersmile@gmail.com>`
   - **訊息**：`chore: initial commit of YesChef MCP and M5Stack bridge codebase`
   - **變更範圍**：新增 14 個檔案（初始專案架構），共 `+2284` 行。


---

# 執行報告 (Report) - 撰寫專案完整技術文件 `TECHNICAL_DOCS.md` (2026-12-03)

## 1. 交付文件內容
已於專案根目錄建立完整技術文件 `TECHNICAL_DOCS.md`，系統性涵蓋目前 YesChef v1.2 全套軟硬體架構：
1. **系統概述與 Mermaid 系統拓樸架構圖**：完整描繪手機、ngrok、Starlette 橋接伺服器、Atomic IPC 狀態檔、FastMCP、小智 `mcp_pipe.py` 與 M5Stack CoreS3 的資料與控制流向。
2. **共享狀態機與跨程序通訊 (`recipe_state.py`)**：包含 Mermaid 狀態轉換圖、`active_recipe.json` 完整 JSON Schema（含 `player_command` 遞增序號）、POSIX 原子寫入原理與 `±2` 句滑動視窗檢索機制。
3. **HTTP / WebSocket 橋接伺服器規格 (`share_bridge_server.py`)**：完整列出 7 個 HTTP 端點、2 條 WebSocket 通道 (`/api/m5/ws`, `/api/phone/ws`) 訊息格式，以及 `/player` 手機同步播放器的前端相容性與雙重同步設計。
4. **YouTube MCP Server 規格 (`youtube_server.py`)**：詳述全部 7 個 MCP Tools、2 個 Prompts 與 3 層優雅降級容錯策略。
5. **小智雲端橋接 (`mcp_pipe.py`) 與 M5Stack CoreS3 韌體 (`cores3_yeschef.ino`)**：記錄 10MB 緩衝區、Exponential Backoff 重連、以及 ESP32-S3 觸控座標與非阻塞輪詢實作。
6. **環境建置、三常駐服務啟動指令、自動化測試與常見故障排除表**。


---

# 執行報告 (Report) - 繪製系統架構圖與端到端時序圖 (2026-12-03)

## 1. 產出項目
- **互動式視覺架構圖 (`yeschef_architecture_diagram.html`)**：繪製手機端、ngrok、本地主機（`share_bridge_server.py`、`active_recipe.json`、`youtube_server.py`、`mcp_pipe.py`）、小智 AI 雲端與 M5Stack CoreS3 之完整拓樸，並支援點擊切換高亮「① 分享與確認流」、「② 語音問答流」與「③ 語音驅動手機跳段」。
- **更新 `TECHNICAL_DOCS.md`**：補齊「1.2 端到端互動時序圖 (`sequenceDiagram`)」，使技術文件同時具備 **系統拓樸圖**、**端到端時序圖** 與 **狀態機轉換圖** 三張完整 Mermaid 架構圖。


---

# 執行報告 (Report) - 重新啟動 YesChef 後台全套服務 (2026-12-14)

## 1. 服務啟動狀態
三大常駐服務皆已於背景啟動並驗證連線正常：
1. **`share_bridge_server.py`**：監聽 `http://0.0.0.0:8000`（PID `10591`）
2. **`mcp_pipe.py`**：已成功連上小智 AI 雲端 MCP 接入點並拉起本地 `youtube_server.py`（PID `10640`）
3. **`ngrok http 8000`**：已建立最新公開 HTTPS 通道：
   - **📱 手機語音同步播放器**：`https://45ff-219-91-53-106.ngrok-free.app/player`
   - **⚙️ 網頁測試控制台**：`https://45ff-219-91-53-106.ngrok-free.app/`
   - **📤 手機分享捷徑 POST 端點 (`iOS 捷徑` / `HTTP Shortcuts`)**：`https://45ff-219-91-53-106.ngrok-free.app/api/share`


---

# 執行報告 (Report) - 提交技術文件與紀錄至本地 Git (2026-12-14)

## 1. Git 提交內容
- 納入提交檔案：`TECHNICAL_DOCS.md`（完整技術文件與三張 Mermaid 架構圖）、`todolist.md`、`report.md`。
- `.env`、`.venv/` 與 `active_recipe.json` 維持由 `.gitignore` 排除，確保機密金鑰不進入版本控制。


---

# 執行報告 (Report) - 啟動 YesChef 全套後台程式 (2026-12-16)

## 1. 服務啟動狀態
三大常駐服務皆已於背景啟動並驗證連線正常：
1. **`share_bridge_server.py`**：監聽 `http://0.0.0.0:8000`（PID `5829`）
2. **`mcp_pipe.py`**：已成功連上小智 AI 雲端 MCP 接入點並啟動本地 `youtube_server.py`（PID `6015`）
3. **`ngrok http 8000`**：已建立最新公開 HTTPS 通道：
   - **📱 手機語音同步播放器**：`https://6c90-219-91-53-106.ngrok-free.app/player`
   - **⚙️ 網頁測試控制台**：`https://6c90-219-91-53-106.ngrok-free.app/`
   - **📤 手機分享捷徑 POST 端點 (`iOS 捷徑` / `HTTP Shortcuts`)**：`https://6c90-219-91-53-106.ngrok-free.app/api/share`


---

# 執行報告 (Report) - 查詢 Git 版本紀錄 (2026-12-16)

## 1. Git 狀態總覽
- **目前分支**：`main`（無其他分支、無標籤 Tag）
- **總提交數**：4 筆 Commit（作者皆為 `PETER`）
- **工作區未提交變更**：`todolist.md`、`report.md`（今日啟動服務與本次查詢紀錄）

## 2. 完整 Commit 歷史
1. `963963f` (`2026-12-14 10:45:26`) — `docs: add TECHNICAL_DOCS.md with architecture diagrams and update logs`（3 檔，+404 / -3）
2. `049f503` (`2026-12-03 10:43:23`) — `docs: record mobile player feature, ngrok URLs, and git setup in report`（2 檔，+69）
3. `d7c0672` (`2026-12-03 10:35:40`) — `feat: add mobile WebSocket video player and voice timestamp seek MCP tools`（4 檔，+885 / -8）
4. `ba28f20` (`2026-12-03 10:31:46`) — `chore: initial commit of YesChef MCP and M5Stack bridge codebase`（14 檔，+2284）


---

# 執行報告 (Report) - YesChef 系統整體運作流程說明 (2026-12-16)

## 1. 五階段完整運作流程總覽
- **階段 0（啟動背景服務）**：電腦同時啟動 `share_bridge_server.py` (Port 8000)、`ngrok` (HTTPS/WSS 外網通道) 與 `mcp_pipe.py`（拉起 `youtube_server.py` 並連上小智 AI 雲端 `wss://`）。
- **階段 1（手機分享影片 → `PENDING_CONFIRM`）**：手機 YouTube App 透過捷徑 `POST /api/share`，後端抽出 Video ID 與標題（API 或 oEmbed），原子寫入 `active_recipe.json`，同時推播給 M5Stack CoreS3 與手機 `/player`。
- **階段 2（確認串接與抓逐字稿 → `ACTIVE`）**：透過 CoreS3 觸控 `[YES]` 或對小智語音確認，觸發 `confirm_recipe_connection(True)` 抓取帶 `[MM:SS]` 時間軸逐字稿（無字幕自動降級抓影片資訊欄 `description`），寫入 `active_recipe.json`。
- **階段 3（語音料理問答）**：對小智提問食材或步驟，小智雲端透過 `mcp_pipe.py` 呼叫 `query_active_recipe_step`，以 `±2` 句滑動視窗（或全文兜底）回傳帶時間軸的答案並語音播報。
- **階段 4（語音驅動手機跳轉片段）**：對小智說「跳到某一段 / 暫停 / 倒退 10 秒」，呼叫 `seek_recipe_video` 或 `control_recipe_video_playback`，更新 `player_command.seq` 並 POST 本機 `/api/phone/control`，經 WebSocket `<50ms` 推播給手機 `/player` 執行 `player.seekTo()`。


---

## 執行報告 - 新增 YouTube 食譜影片資料庫與分類/字幕標示功能 (2026-12-16)

### 1. 完成項目摘要
在不影響既有手機 `POST /api/share` → M5Stack CoreS3 串接流程的前提下，新增完整的 **YouTube 食譜影片資料庫 (SQLite)**、**自動字幕偵測標示**、**分類篩選與網頁管理介面 (`/library`)**，以及 **小智 AI MCP 工具**：

1. **SQLite 影片資料庫模組 (`video_library.py`)**：
   - 使用 Python 內建 `sqlite3`（預設儲存於 `video_library.db`，可透過 `YESCHEF_LIBRARY_DB` 環境變數覆寫）。
   - `probe_video_subtitles(video_id)`：自動透過 `youtube-transcript-api` 偵測影片字幕狀態，區分 `manual`（人工字幕）、`auto`（自動生成字幕）與 `none`（無字幕），並記錄可用語言代碼清單。
   - `add_or_update_video(...)`：存入影片時自動擷取標題、頻道、縮圖、資訊欄說明（並標示 `has_description_recipe`），指定料理分類與備註。
   - `list_videos(...)`、`update_video(...)`、`refresh_video_subtitles(...)`、`delete_video(...)`、`find_video(...)`：支援依分類、字幕狀態（`with_subtitles` / `manual_only` / `auto_only` / `no_subtitles`）及關鍵字搜尋。

2. **HTTP REST API 與網頁資料庫控制台 (`share_bridge_server.py`)**：
   - 新增路由：`GET /library`、`GET /api/library`、`POST /api/library`、`PATCH /api/library/{video_id}`、`DELETE /api/library/{video_id}`、`POST /api/library/{video_id}/check-subtitles`、`POST /api/library/{video_id}/connect`。
   - `/api/library/{video_id}/connect` 支援兩種串接模式：
     - `mode="core_s3"`（預設）：寫入 `PENDING_CONFIRM` 並推播給 M5Stack CoreS3 詢問確認（與既有手機分享流程完全一致）。
     - `mode="direct"`：直接載入逐字稿並切換至 `ACTIVE` 狀態，同步推播至 CoreS3 與手機 `/player`。
   - 於 `/` 首頁加入 `/library` 入口連結。

3. **小智 MCP 工具擴充 (`youtube_server.py`)**：
   - `list_saved_recipes(category="", only_with_subtitles=False)`：查詢資料庫內預存食譜與字幕標示。
   - `connect_saved_recipe(video_id_or_title)`：依 ID 或標題關鍵字從資料庫直接串接食譜。

### 2. 驗證結果
- 執行指令：`.venv/bin/python -m unittest test_server.py -v`
- 結果：**10 項測試全數通過 (`Ran 10 tests in 0.050s - OK`)**，涵蓋 `test_probe_video_subtitles`、`test_library_crud_api_and_connect`、`test_mcp_registration` 及既有 `test_mobile_share_m5_confirm_and_mcp_chat_flow` 等全部既有測試。

### 3. 模式 B 預設調整補充 (2026-12-16)
- 依使用者選擇「模式 B」，將 `share_bridge_server.py` 中 `POST /api/library/{video_id}/connect` 的預設 `mode` 調整為 `"direct"`（不經 CoreS3 二次確認，直接載入逐字稿進入 `ACTIVE` 並同步推播至 CoreS3 與 `/player`），同時於 `/library` 卡片介面將「⚡ 直接串接」設為第一順位主按鈕（仍保留「📺 傳送 CoreS3」按鈕）。
- 重新執行 `.venv/bin/python -m unittest test_server.py -v`：10 項測試全數通過 (`OK`)。


---

# 執行報告 (Report) - 確認 YesChef 後台全套服務穩定運行中 (2026-12-16 10:23)

## 1. 服務健康檢查結果
經實際程序與端點驗證，三大常駐服務皆持續在線運作中（無須重啟、手機捷徑網址維持不變）：
1. **`share_bridge_server.py`**：PID `5829`，監聽 `http://0.0.0.0:8000`，`/player` 實測回傳 `HTTP 200 OK`
2. **`ngrok http 8000`**：PID `6002`，公開通道 `https://6c90-219-91-53-106.ngrok-free.app` 正常轉發至 `localhost:8000`
3. **`mcp_pipe.py`**：PID `6014`，持續與小智 AI 雲端 MCP 接入點保持連線


---

# 執行報告 (Report) - 關閉所有舊程序並重新啟動 YesChef 全套服務 (2026-12-16 10:30)

## 1. 關閉與重啟結果
- 已清除所有先前運行的 `share_bridge_server.py`、`ngrok`、`mcp_pipe.py` 與 `youtube_server.py` 舊程序（確認 `ALL_STOPPED`）。
- 已重新啟動三大常駐服務並確認皆連線正常：
  1. **`share_bridge_server.py`**：PID `11721`，監聽 `http://0.0.0.0:8000`
  2. **`mcp_pipe.py`**：已成功連上小智 AI 雲端 MCP 接入點並拉起本地 `youtube_server.py`（PID `11765`）
  3. **`ngrok http 8000`**：已配發最新公開 HTTPS 網址：
     - **📱 手機語音同步播放器**：`https://665a-219-91-53-106.ngrok-free.app/player`
     - **⚙️ 網頁測試控制台**：`https://665a-219-91-53-106.ngrok-free.app/`
     - **📤 手機分享捷徑 POST 端點 (`iOS 捷徑` / `HTTP Shortcuts`)**：`https://665a-219-91-53-106.ngrok-free.app/api/share`


---

# 執行報告 (Report) - 提交影片庫 (`video_library.py`) 與最新變更至本地 Git (2026-12-16 12:09)

## 1. Git 提交內容
- 更新 `.gitignore`，排除執行期 SQLite 資料庫檔案（`video_library.db`、`*.db` 等），比照 `active_recipe.json` 避免將動態資料檔寫入版控。
- 納入提交檔案：`video_library.py`（新增）、`share_bridge_server.py`、`youtube_server.py`、`test_server.py`、`.gitignore`、`todolist.md`、`report.md`。


---

# 執行報告 (Report) - 更新 v1.3 雙軌流程並同步至 `TECHNICAL_DOCS.md` (2026-12-16 12:17)

## 1. 更新內容摘要
已將最新加入的 **SQLite 食譜影片資料庫 (`video_library.py` / `/library`)** 整合進 `TECHNICAL_DOCS.md`（升級至 **v1.3**）：
- **新增「1.1 目前整體運作流程（五階段雙軌入口）」Mermaid 流程圖**：清楚區分「階段 1A：手機即時分享」與「階段 1B：`/library` 預存分類選片 / 小智語音選片」。
- **更新系統拓樸圖與端到端時序圖**：補入 `video_library.db` (SQLite) 與 `/library` 介面連線路徑。
- **補齊 REST API 與 MCP 工具規格**：新增 6 個 `/api/library*` 端點與 `/library` 網頁規格，以及 `youtube_server.py` 新增的 `list_saved_recipes`、`connect_saved_recipe`（共 9 個 MCP Tools）。


---

# 執行報告 (Report) - 更新互動式系統架構圖至 YesChef v1.3 (2026-12-16 22:16)

## 1. 更新項目
已更新 `yeschef_architecture_diagram.html` 以完整對齊目前 YesChef v1.3 實作：
- **手機端新增節點**：`📚 食譜庫 (/library)`（9 分類、字幕偵測、`/api/library/*/connect` 一鍵直連或推播 CoreS3）。
- **本地主機儲存層擴充**：並列呈現 `video_library.db`（SQLite 食譜影片庫）與 `active_recipe.json`（Atomic IPC 狀態機），並連通 `share_bridge_server.py` 與 `youtube_server.py`。
- **MCP 節點更新**：同步標示為 `FastMCP (9 Tools / 2 Prompts)`，新增顯示 `list/connect_saved_recipe()`。
- **新增互動切換路徑**：頂部按鈕新增「`①B 資料庫 /library 選片`」，可一鍵高亮食譜庫預存與語音選片完整路徑。


---

# 執行報告 (Report) - 提交 v1.3 技術文件與紀錄至本地 Git (2026-12-17)

## 1. Git 提交內容
- 納入提交檔案：`TECHNICAL_DOCS.md`（升級至 v1.3，補齊五階段雙軌流程、SQLite 影片庫 `/library` API 與 9 個 MCP Tools 規格）、`todolist.md`、`report.md`。
- `.env`、`.venv/`、`active_recipe.json` 與 `video_library.db` 維持由 `.gitignore` 排除。


---

# 執行報告 (Report) - 實作「做菜筆記寫入對應資料庫食譜」功能 (2026-12-17)

## 1. 實作項目摘要
- **`video_library.py`**：啟用 `PRAGMA foreign_keys = ON`，新增 `cooking_notes` 關聯資料表、`ensure_video_in_library()`（未收錄的 `ACTIVE` 影片自動補建）、`add_cooking_note()`、`list_cooking_notes()`、`delete_cooking_note()`，並在 `list_videos()` 回傳 `cooking_note_count`。
- **`youtube_server.py`**：新增 `add_cooking_note` 與 `get_cooking_notes` 兩個 `@mcp.tool()`（總計 11 個 MCP Tools），並更新 `yeschef_cooking_assistant_prompt` 引導小智語音記筆記與回顧歷史筆記。
- **`share_bridge_server.py`**：新增 `GET / POST / DELETE /api/library/{video_id}/notes`；於 `/library` 卡片加入 `📝 X 則筆記` 徽章與筆記管理彈窗；於 `/player` 加入帶當前秒數的 `📝 記筆記` 面板。
- **`TECHNICAL_DOCS.md`**：同步更新筆記 REST API 與 11 個 MCP Tools 規格。

## 2. 驗證結果
- 執行 `.venv/bin/python -m unittest test_server.py -v`：**11 項測試全數通過 (`OK`)**（含新增的 `test_cooking_notes_voice_and_api_flow`）。


---

# 執行報告 (Report) - 啟動 YesChef 全套服務進行做菜筆記實機測試 (2026-12-17)

## 1. 服務啟動狀態
三大常駐服務皆已重新啟動並驗證上線：
1. **`share_bridge_server.py`**：PID `7076`，監聽 `http://0.0.0.0:8000`
2. **`mcp_pipe.py`**：已連上小智 AI 雲端 MCP 接入點並拉起最新版 `youtube_server.py`（PID `7176`，含 11 個 MCP Tools）
3. **`ngrok http 8000`**：公開網址 `https://a1fe-219-91-53-106.ngrok-free.app`
   - **食譜影片資料庫（檢視筆記與管理）**：`https://a1fe-219-91-53-106.ngrok-free.app/library`
   - **手機同步播放器（帶秒數記筆記）**：`https://a1fe-219-91-53-106.ngrok-free.app/player`
   - **手機分享捷徑端點**：`https://a1fe-219-91-53-106.ngrok-free.app/api/share`


---

# 執行報告 (Report) - 做菜筆記自動對應影片暫停／停止時間點 (2026-12-17)

## 1. 功能實作與運作機制
- **`recipe_state.py`**：新增 `playback_status`（記錄 `video_id`、`current_time_sec`、`player_state` 與 `updated_at`）與 `update_playback_status()`。
- **`share_bridge_server.py`**：
  - 新增 `POST /api/phone/playback` 接收 `/player` 即時回報的播放器狀態與秒數。
  - `/player` 於使用者按下暫停 (`PAUSED`)、影片結束 (`ENDED`)、跳轉或播放中（每 4.5 秒）自動回報秒數；點開 `📝 記筆記` 會顯示目前鎖定的影片停止時間，並支援從網址 `?t=<秒數>` 直接跳段開啟。
  - `/library` 筆記面板內的 `⏱ MM:SS` 標籤改為可點擊連結，點擊後直接開啟 `/player?t=<秒數>` 跳至該停止畫面。
- **`youtube_server.py`**：`add_cooking_note()` 在未手動指定 `video_timestamp` 時，會自動讀取 `playback_status.current_time_sec`（標註 `player_stopped_time` 或 `player_current_time`），讓小智語音記筆記直接綁定影片當下停止的時間點。

## 2. 驗證與服務狀態
- 執行 `.venv/bin/python -m unittest test_server.py -v`：**11 項測試全數通過 (`OK`)**（含 `POST /api/phone/playback` 與語音筆記自動綁定 `02:25` 驗證）。
- 已重啟 `share_bridge_server.py`（PID `7691`）與 `mcp_pipe.py`（PID `7700`），`ngrok` 維持原公開網址 `https://a1fe-219-91-53-106.ngrok-free.app` 不變。


---

# 執行報告 (Report) - 提交做菜筆記與影片停止時間自動綁定功能至本地 Git (2026-12-17)

## 1. Git 提交內容
- 納入提交檔案：`video_library.py`、`recipe_state.py`、`share_bridge_server.py`、`youtube_server.py`、`test_server.py`、`TECHNICAL_DOCS.md`、`todolist.md`、`report.md`。
- 本次提交包含 `cooking_notes` 關聯資料表、`/library` 與 `/player` 筆記介面、小智語音筆記 MCP 工具、`POST /api/phone/playback` 暫停/停止時間回報，以及 11/11 通過的單元測試。


---

# 執行報告 (Report) - 確認 YesChef 後台服務在線運作中 (2026-12-17 13:18)

## 1. 服務狀態檢查
- **`share_bridge_server.py`**：PID `7691`（監聽 `:8000`，`/player` 回應 `HTTP 200`）
- **`ngrok http 8000`**：PID `7123`（公開網址：`https://a1fe-219-91-53-106.ngrok-free.app`）
- **`mcp_pipe.py`**：PID `7699`（持續連線小智 AI 雲端 MCP 接入點）


---

# 執行報告 (Report) - 暫停並重新啟動 YesChef 後台全套服務 (2026-12-17 13:25)

## 1. 暫停與重啟結果
- 已先完整停止所有舊程序（`ALL_STOPPED`），並重新啟動三大常駐服務：
  1. **`share_bridge_server.py`**：PID `14123`，監聽 `http://0.0.0.0:8000`
  2. **`mcp_pipe.py`**：已重新連上小智 AI 雲端 MCP 接入點並拉起 `youtube_server.py`（PID `14178`）
  3. **`ngrok http 8000`**：已配發全新公開 HTTPS 網址 `https://0718-219-91-53-106.ngrok-free.app`
     - **食譜影片資料庫**：`https://0718-219-91-53-106.ngrok-free.app/library`
     - **手機語音同步播放器**：`https://0718-219-91-53-106.ngrok-free.app/player`
     - **手機分享捷徑 POST 端點**：`https://0718-219-91-53-106.ngrok-free.app/api/share`


---

# 執行報告 (Report) - 切換至 Cloudflare Tunnel 解決 ngrok ERR_NGROK_727 上限 (2026-12-17 13:46)

## 1. 問題原因與解決方案
- **原因**：`ngrok` 免費帳號本月 HTTP 請求次數已達上限（`ERR_NGROK_727`），且原本前端 `/player`、`/library` 與 `/` 每 3～4 秒自動輪詢加劇了請求消耗。
- **優化 (`share_bridge_server.py`)**：調整為「WebSocket 連線正常時停止備援輪詢、分頁隱藏時不輪詢」，將閒置期請求量降到趨近於零。
- **切換通道 (`cloudflared`)**：透過 Homebrew 安裝 `cloudflared`（`2026.12.1`）並啟動 Cloudflare Quick Tunnel（無每月 HTTP 請求上限、支援 WSS、無警告攔截頁）：
  - **食譜影片資料庫**：`https://insider-man-atomic-ships.trycloudflare.com/library`
  - **手機語音同步播放器**：`https://insider-man-atomic-ships.trycloudflare.com/player`
  - **網頁控制台**：`https://insider-man-atomic-ships.trycloudflare.com/`
  - **手機分享捷徑 POST 端點**：`https://insider-man-atomic-ships.trycloudflare.com/api/share`
  - *(同區網免外網備援：`http://192.168.0.107:8000/library`)*


---

# 執行報告 (Report) - 三頁導覽改為統一漢堡側邊抽屜選單 (`☰`) (2026-12-17 14:04)

## 1. 實作與驗證結果
- 在 `share_bridge_server.py` 新增共用 `_render_nav_drawer(active_path, dark)` 元件，提供左側滑出抽屜選單（點擊 `☰` 展開，點擊背景遮罩、關閉鈕或 `ESC` 自動收合，並自動高亮目前頁面）。
- 已統一套用至 `/`（淺色主題）、`/library`（淺色主題）與 `/player`（深色主題），移除原本常駐的膠囊按鈕與多餘頁面切換連結。
- 執行 `.venv/bin/python -m unittest test_server.py -v`：**11 項測試全數通過 (`OK`)**。
- 已重啟 `share_bridge_server.py` 套用新版介面（Cloudflare Tunnel `https://insider-man-atomic-ships.trycloudflare.com` 維持不變）。


---

# 執行報告 (Report) - 調整 /library 卡片按鈕為全寬「⚡ 直接串接」 (2026-12-17 14:08)

## 1. 變更內容
- 在 `share_bridge_server.py` 的 `/library` 卡片操作列移除「📺 傳送 CoreS3」按鈕，僅保留「⚡ 直接串接」並設為全寬長按鈕（`flex: 1 0 100%`）。
- 執行 `.venv/bin/python -m unittest test_server.py -v`：**11 項測試全數通過 (`OK`)**。
- 已重啟 `share_bridge_server.py` 套用新版介面（Cloudflare Tunnel `https://insider-man-atomic-ships.trycloudflare.com/library` 維持不變）。


---

# 執行報告 (Report) - 為 /library 食譜卡片加入右上角「⋯」隱藏選單 (2026-12-17 14:21)

## 1. 變更與驗證結果
- 在 `share_bridge_server.py` 的 `/library` 卡片標題列右上角新增 YouTube 風格「**⋯**」下拉選單（收納 `🔄 重新偵測字幕`、`🏷️ 修改分類`、`🗑️ 刪除影片`，點選項目或點擊卡片外空白處自動關閉）。
- 卡片底部操作列簡化為 **`⚡ 直接串接`**（主按鈕彈性佔滿剩餘寬度）與 **`📝 筆記`** 兩顆按鈕。
- 執行 `.venv/bin/python -m unittest test_server.py -v`：**11 項測試全數通過 (`OK`)**。
- 已重啟 `share_bridge_server.py` 套用新版介面（Cloudflare Tunnel `https://insider-man-atomic-ships.trycloudflare.com/library` 維持不變）。


---

# 執行報告 (Report) - 提交 UI 漢堡選單、卡片隱藏選單與輪詢優化至本地 Git (2026-12-17 14:53)

## 1. Git 提交內容
- 納入提交檔案：`share_bridge_server.py`、`todolist.md`、`report.md`。
- 本次提交包含三頁統一 `☰` 漢堡側邊抽屜選單、`/library` 卡片右上角 `⋯` 隱藏選單與全寬「⚡ 直接串接」按鈕，以及 WebSocket 連線中停止冗餘輪詢的流量優化。


---

# 執行報告 (Report) - 啟動 YesChef 後台與更新 Cloudflare Tunnel (2026-12-18)

## 1. 服務狀態與公開網址
- **`share_bridge_server.py`**：PID `16909`，監聽 `http://0.0.0.0:8000`（本地測試 `HTTP 200`）
- **`mcp_pipe.py`**：PID `14177`，持續連線小智 AI 雲端 MCP 接入點
- **`cloudflared`**：已重啟刷新隔夜失效的 Quick Tunnel，最新公開網址實測 `HTTP 200 OK`：
  - **食譜影片資料庫**：`https://butterfly-sig-productive-tions.trycloudflare.com/library`
  - **手機語音同步播放器**：`https://butterfly-sig-productive-tions.trycloudflare.com/player`
  - **網頁控制台**：`https://butterfly-sig-productive-tions.trycloudflare.com/`
  - **手機分享捷徑 POST 端點**：`https://butterfly-sig-productive-tions.trycloudflare.com/api/share`


---

# 執行報告 (Report) - 重新啟動 YesChef 後台全套服務 (2026-12-18 09:35)

## 1. 重啟與驗證結果
- 已清空所有舊程序（`ALL_STOPPED`）並重新啟動：
  1. **`share_bridge_server.py`**：PID `28530`，監聽 `http://0.0.0.0:8000`
  2. **`cloudflared`**：已配發最新公開網址（實測 `/library` 回傳 `HTTP 200 OK`）：
     - **食譜影片資料庫**：`https://releases-reviewing-fabulous-creativity.trycloudflare.com/library`
     - **手機語音同步播放器**：`https://releases-reviewing-fabulous-creativity.trycloudflare.com/player`
     - **網頁控制台**：`https://releases-reviewing-fabulous-creativity.trycloudflare.com/`
     - **手機分享捷徑 POST 端點**：`https://releases-reviewing-fabulous-creativity.trycloudflare.com/api/share`
  3. **`mcp_pipe.py`**：已啟動於背景（目前小智 AI 雲端接入點暫時回傳 `HTTP 502`，管線正以指數退避自動重連中）。


---

# 執行報告 (Report) - 支援 Chrome PWA 安裝開啟 `/library` (2026-12-18 09:58)

## 1. PWA 實作與驗證結果
- **`share_bridge_server.py`**：
  - 新增 `GET /manifest.webmanifest`（`start_url: "/library"`, `display: "standalone"`, `theme_color: "#2563eb"`）。
  - 新增 `GET /sw.js`（Service Worker 含 `install` / `activate` / `fetch` 處理，加上 `Service-Worker-Allowed: /`）。
  - 內建純 Python PNG 產生器提供 `GET /icons/icon-192.png` 與 `GET /icons/icon-512.png`。
  - 在 `/library`、`/player`、`/` 頁面嵌入 PWA 標籤、自動註冊 `/sw.js`，並於 `☰` 漢堡選單內建 `📲 安裝成 App (PWA)` 觸發鈕（支援 `beforeinstallprompt`）。
- **測試與上線**：`.venv/bin/python -m unittest test_server.py -v` **12 項測試全數通過 (`OK`)**，已重啟 `share_bridge_server.py` 套用上線。


---

# 執行報告 (Report) - 繪製 YesChef 軟硬體系統架構圖 (2026-12-18)

## 1. 產出項目
- **互動式軟硬體系統架構圖 (`yeschef_hw_sw_architecture.html`)**：完整描繪四層架構（硬體終端層：`智慧型手機 Chrome PWA` + `M5Stack CoreS3 ESP32-S3 周邊`；網路通道層：`Cloudflare Tunnel` + `2.4G Wi-Fi`；本地軟體核心層：`share_bridge_server.py`、`video_library.db (videos + cooking_notes)`、`active_recipe.json (playback_status)`、`youtube_server.py (11 Tools)`、`mcp_pipe.py`；雲端服務層：`YouTube 雲端` + `小智 AI 雲端`），並支援按鈕切換高亮檢視各層與「暫停時間寫入筆記流」。


---

# 執行報告 (Report) - 更新 TECHNICAL_DOCS.md v1.4 並提交 Chrome PWA 至本地 Git (2026-12-18)

## 1. 更新與 Git 提交內容
- 更新 `TECHNICAL_DOCS.md` 至 **v1.4**（對齊 Cloudflare Tunnel、Chrome PWA `/library`、11 個 MCP Tools 與 `playback_status` 暫停秒數同步）。
- 納入提交檔案：`share_bridge_server.py`、`test_server.py`、`TECHNICAL_DOCS.md`、`todolist.md`、`report.md`。


---

# 執行報告 (Report) - 撰寫 YesChef 開發過程報告內容與程序圖 (2026-12-18)

## 1. 執行摘要
依據專案實際程式碼與架構（`mcp_pipe.py`、`youtube_server.py`、`share_bridge_server.py`、`video_library.py`、`recipe_state.py`、`TECHNICAL_DOCS.md`），彙整開發過程報告四大核心章節：
1. **影片關鍵資訊取得**：從 RAG 轉向 YouTube MCP 並串接至小智 AI 雲端後台（`mcp_pipe.py` stdio ⇄ WSS 雙向管線）。
2. **YouTube 影片的操作控制**：廚房免手操作之藍牙 HID 媒體控制設定概念，以及後續整合進 `control_recipe_video_playback` 的架構演進。
3. **影片重要片段檢索**：突破官方 YouTube App 限制，建立客製化 `/player`（YouTube IFrame API）與 `WSS /api/phone/ws` 手機同步播放器通道。
4. **影片的後台**：`/library`（SQLite `video_library.db` + 9 種分類 + 自動字幕偵測 + PWA）與小智語音筆記（`add_cooking_note` 自動綁定影片暫停時間點）。


---

# 執行報告 (Report) - 輸出獨立 Markdown 開發過程報告檔案 (2026-12-18)

## 1. 產出項目
- 已於專案根目錄建立 [development_report.md](file:///Users/stigersmile/Desktop/Antigravity/yesChef/development_report.md)，完整收錄「2. 開發過程報告」四大章節（小智 MCP 串接、藍牙與語音控制、手機同步播放器通道、影片後台與語音筆記），內含 Mermaid 程序圖與核心程式碼片段。


---

# 執行報告 (Report) - 新增整體系統流程圖至 development_report.md (2026-12-18)

## 1. 執行項目
- 已於 [development_report.md](file:///Users/stigersmile/Desktop/Antigravity/yesChef/development_report.md) 頂端新增「**整體系統流程圖（資料庫選片與語音雙向整合）**」，移除手機即時分享路徑，完整呈現「服務啟動 → `/library` 資料庫預存與選片 → 逐字稿載入 → 語音問答 → 手機 `/player` 跳段控制 → 語音筆記自動綁定停止時間寫回資料庫」六階段閉環流程。


---

# 執行報告 (Report) - 檢查 Google Docs 外掛並等待安裝 gdocs (2026-12-18)

## 1. 目前狀態
- 目標文件：`https://docs.google.com/document/d/14j1FfIp3WOM6c2Qvp8No6Zwzt9Q6jZVvs1Gge8-f7U8/edit?usp=drivesdk`（`17 提交團隊：Yes!Chef`）。
- 目前環境僅安裝 `gdrive`（不支援編輯 Google Docs 內文）與 `gsheets`，尚未安裝官方 `Google Docs (gdocs)` 外掛。
- 已向使用者建議安裝 `antigravity-plugins-official/plugin/gdocs` 外掛卡片，待安裝完成後即可直接讀取文件段落結構並填入 [development_report.md](file:///Users/stigersmile/Desktop/Antigravity/yesChef/development_report.md)。


---

# 執行報告 (Report) - 將 development_report.md 填入 Google Doc (2026-12-18)

## 1. 執行結果
- 已使用 `gdocs mutate batch` 將 [development_report.md](file:///Users/stigersmile/Desktop/Antigravity/yesChef/development_report.md) 的完整內容（含整體系統流程圖、四大章節說明、文字流程圖、項目清單與語法上色程式碼區塊）精準寫入 Google Doc「[17 提交團隊：Yes!Chef](https://docs.google.com/document/d/14j1FfIp3WOM6c2Qvp8No6Zwzt9Q6jZVvs1Gge8-f7U8/edit?tab=t.gsi6chbhxyqv)」的分頁 **`我們的成果報告` (`t.gsi6chbhxyqv`)** 之 `(2) 開發過程報告（文章、紀錄影片或圖片、重要程式碼）` 段落下方（字元索引 `609`，共執行 38 項排版操作／702 個 API 請求），並完整保留原有圖片與後續章節結構。


---

# 執行報告 (Report) - 更新軟硬體系統架構圖 `yeschef_hw_sw_architecture.html` (2026-12-18 15:09)

## 1. 更新項目
- **新增「📲 PWA & 語音跳段流」互動分頁**：呈現從 Chrome PWA `/library` 一鍵串接到對小智語音跳轉 `/player` 的完整路徑。
- **新增「節點點擊詳情檢視器」**：點擊圖上任意硬體或軟體方塊，下方會即時顯示該節點的檔案路徑、連接埠／協定與核心職責。
- **對齊 v1.4 最新實作**：於手機/電腦端與 `share_bridge_server.py` 節點補齊 `☰ 漢堡抽屜`、`/library (⋯)` 隱藏選單、`/manifest.webmanifest`、`/sw.js` 與 `192/512 PNG` 圖示說明。


---

# 執行報告 (Report) - 更新系統互動式架構圖 `yeschef_architecture_diagram.html` 至 v1.4 (2026-12-18 15:11)

## 1. 更新項目
- 通道節點由 `ngrok` 更新為 **`Cloudflare (cloudflared)`**（無請求次數上限、HTTPS/WSS）。
- 更新 `📱 手機 / Chrome PWA` 節點：標示 `/library`、`☰ 抽屜`、`⋯ 選單`、`/manifest`、`/sw.js` 與 `/player` 暫停回報 `/playback`。
- 更新 `video_library.db`（`videos + cooking_notes`）、`active_recipe.json`（`playback_status`）與 `youtube_server.py`（`11 Tools / 2 Prompts`）。
- 新增「**④ 暫停記筆記流**」互動高亮切換按鈕。


---

# 執行報告 (Report) - 從架構圖移除「YouTube 分享捷徑」 (2026-12-18 15:14)

## 1. 更新項目
- 自 `yeschef_architecture_diagram.html` 移除 `YouTube 分享捷徑` 卡片、`POST /api/share` 連線及 `①A 手機即時分享` 分頁，手機端集中呈現 `📚 PWA 食譜庫 (/library)` 與 `同步播放器 (/player)`。
- 同步自 `yeschef_hw_sw_architecture.html` 移除原生分享捷徑描述，維持兩張架構圖一致。


---

# 執行報告 (Report) - 簡要說明 YesChef v1.4 系統架構 (2026-12-18 15:17)

## 1. 執行結果
- 已向使用者簡潔說明 YesChef 四層架構（手機/電腦 Chrome PWA 終端、Cloudflare Tunnel / 區網通道、本地主機核心：`share_bridge_server.py` + SQLite `video_library.db` + Atomic IPC `active_recipe.json` + FastMCP `youtube_server.py` + `mcp_pipe.py`，以及 YouTube / 小智 AI 雲端與 M5Stack CoreS3 硬體）及雙向同步原理。


---

# 執行報告 (Report) - YesChef 開發環境說明 (2026-12-18 15:19)

## 1. 執行結果
- 已盤點並向使用者說明本機開發環境：macOS (Apple Silicon)、Python `3.15.2` (`.venv`)、核心套件（`mcp 2.3.0`、`starlette 1.10.0`、`uvicorn 0.54.0`、`websockets 17.4`、`youtube-transcript-api 1.2.5`、`google-api-python-client 2.202.0`）、外網通道 `cloudflared 2026.12.1`、Git 與 Arduino IDE (`M5Unified` / `M5GFX` / `ArduinoJson`) 環境設定。


---

# 執行報告 (Report) - YouTube MCP 串接小智 AI 雲端橋接機制圖 (2026-12-18 15:25)

## 1. 產出項目
- **橋接機制互動圖 (`yeschef_mcp_bridge_diagram.html`)**：單圖呈現 `youtube_server.py`（本地 `stdio` JSON-RPC）如何透過 `mcp_pipe.py`（`asyncio.gather` 三路協程、`10MB` 緩衝、20s 心跳與指數退避重連）主動外連小智雲端 `MCP_ENDPOINT` (`wss://...`)，並支援點擊切換「① 啟動連線與註冊」、「② 雲端請求轉入 stdin」、「③ stdout 回傳小智播報」。


---

# 執行報告 (Report) - 繪製手機同步播放機制圖 `yeschef_phone_sync_diagram.html` (2026-12-18 15:29)

## 1. 產出項目
- **手機同步播放機制互動圖 (`yeschef_phone_sync_diagram.html`)**：單圖呈現 `youtube_server.py`（語音跳段/暫停指令）→ `POST /api/phone/control` → `WSS /api/phone/ws` 驅動手機 `/player`（YouTube IFrame API `seekTo()` + `seq` 去重 + 斷線 5s 輪詢備援），以及手機暫停時透過 `POST /api/phone/playback` 反向更新 `playback_status` 的雙向機制。


---

# 執行報告 (Report) - 簡述 YouTube 播放器同步流程 (2026-12-18 15:36)

## 1. 執行結果
- 已向使用者簡述 `/player` 的四階段 YouTube 播放器雙向同步流程（初始連線載入、`POST /api/phone/control` + `WSS` 毫秒級推播與 `seq` 去重、斷線 5 秒輪詢備援，以及 `PAUSED` 狀態透過 `POST /api/phone/playback` 反向同步停止時間）。


---

# 執行報告 (Report) - 更新 `TECHNICAL_DOCS.md` 對齊最新實作 (2026-12-18 15:46)

## 1. 更新項目
- **Mermaid 流程圖、拓樸圖與時序圖**：移除 `YouTube 分享捷徑` 節點，改以 `Chrome PWA (/library + /player)` 與 `Cloudflare Tunnel` 為主軸，並加入階段 4 暫停秒數回報與記筆記流程。
- **Schema 與 API 補齊**：於 `active_recipe.json` 範例補上 `playback_status`；於 REST API 表補上 `POST /api/phone/playback`、`/manifest.webmanifest`、`/sw.js`、`/icons/icon-192.png`、`/icons/icon-512.png`。
- **前端機制與部署更新**：更新 3.3 節（PWA、漢堡抽屜、`⋯` 卡片選單、省流輪詢與暫停反向同步）及 7.2/7.3/8 節（`cloudflared` 指令與 12 項單元測試）。


---

# 執行報告 (Report) - 提交更新後 `TECHNICAL_DOCS.md` 與 `.gitignore` 至本地 Git (2026-12-18 15:48)

## 1. Git 提交內容
- 納入提交檔案：`.gitignore`、`TECHNICAL_DOCS.md`（對齊最新 Cloudflare Tunnel、Chrome PWA、11 MCP Tools 與暫停時間筆記機制）、`todolist.md`、`report.md`。


---

# 執行報告 (Report) - 檢查 GitHub 上傳前置條件 (2026-12-18 15:49)

## 1. 檢查結果
- 本地 Git `main` 分支已包含最新 10 筆（含 `61e2069`）完整提交，且工作區乾淨。
- 本機已設定 `credential.helper=osxkeychain` 與 `store`，但目前尚未設定遠端 `origin` 網址，且未安裝 GitHub CLI (`gh`)，需先由使用者提供目標 GitHub Repository 網址後即可立即推送。


---

# 執行報告 (Report) - 綁定遠端並推送專案至 GitHub (2026-12-18 15:51)

## 1. 推送結果
- 已綁定遠端儲存庫：`origin` $\rightarrow$ `https://github.com/stigersmile/yesChef.git`。
- 將 `main` 分支完整推送至 GitHub（`.env`、`.venv/`、`active_recipe.json`、`video_library.db` 皆維持由 `.gitignore` 排除，未上傳至遠端）。
