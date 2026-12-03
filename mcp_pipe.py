"""
YesChef 小智 AI (Xiaozhi) MCP 接入點橋接器 (mcp_pipe.py)

功能：
將本地的 `youtube_server.py` (stdio MCP Server) 自動橋接至小智 AI 雲端的
WebSocket `MCP_ENDPOINT` (`wss://api.xiaozhi.me/mcp/?token=...` 或 `wss://api.tenclass.net/mcp/?token=...`)。

使用方式：
1. 在 `.env` 檔案中加入你的小智 MCP 接入點網址：
   MCP_ENDPOINT=wss://api.tenclass.net/mcp/?token=你的Token
2. 直接執行：
   /Users/stigersmile/Desktop/Antigravity/yesChef/.venv/bin/python /Users/stigersmile/Desktop/Antigravity/yesChef/mcp_pipe.py
"""

import asyncio
import logging
import os
import sys
from dotenv import load_dotenv
import websockets

# 載入 .env 設定檔
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(BASE_DIR, ".env"))

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - [Xiaozhi-MCP-Pipe] - %(levelname)s - %(message)s",
)
logger = logging.getLogger("MCP_PIPE")

INITIAL_BACKOFF = 1
MAX_BACKOFF = 60


async def pipe_websocket_to_process(websocket, process: asyncio.subprocess.Process):
    """將小智雲端 WebSocket 收到的 JSON-RPC 請求轉發至本地 youtube_server.py stdin。"""
    try:
        async for message in websocket:
            if isinstance(message, bytes):
                message = message.decode("utf-8")
            logger.debug(f"<< 小智雲端: {message[:200]}")
            if process.stdin is not None:
                process.stdin.write((message.strip() + "\n").encode("utf-8"))
                await process.stdin.drain()
    except Exception as e:
        logger.warning(f"WebSocket 讀取中斷: {e}")
    finally:
        if process.stdin is not None and not process.stdin.is_closing():
            process.stdin.close()


async def pipe_process_to_websocket(process: asyncio.subprocess.Process, websocket):
    """將本地 youtube_server.py stdout 輸出的 JSON-RPC 回應傳回小智雲端 WebSocket。"""
    try:
        assert process.stdout is not None
        while True:
            line = await process.stdout.readline()
            if not line:
                logger.info("本地 MCP Server stdout 已結束")
                break
            text = line.decode("utf-8", errors="replace").strip()
            if text:
                logger.debug(f">> 本地 MCP: {text[:200]}")
                await websocket.send(text)
    except Exception as e:
        logger.warning(f"轉發至 WebSocket 時發生錯誤: {e}")


async def pipe_process_stderr(process: asyncio.subprocess.Process):
    """輸出本地 MCP Server 的除錯訊息。"""
    try:
        assert process.stderr is not None
        while True:
            line = await process.stderr.readline()
            if not line:
                break
            text = line.decode("utf-8", errors="replace").rstrip()
            if text:
                logger.info(f"[youtube_server] {text}")
    except Exception:
        pass


async def connect_to_server(uri: str, target_script: str):
    """建立與小智雲端的 WebSocket 連線並啟動本地 MCP Server 子程序。"""
    logger.info("正在連線至小智 MCP 接入點...")
    async with websockets.connect(uri, ping_interval=20, ping_timeout=20) as websocket:
        logger.info("✅ 成功連上小智 AI 雲端 MCP 接入點！你的 M5Stack CoreS3 現在可以直接語音呼叫食譜工具了！")

        process = await asyncio.create_subprocess_exec(
            sys.executable,
            target_script,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=BASE_DIR,
            env=os.environ.copy(),
            limit=10 * 1024 * 1024,  # 10MB buffer for long transcripts
        )
        logger.info(f"🚀 已啟動本地食譜 MCP 服務: {target_script} (PID: {process.pid})")

        try:
            await asyncio.gather(
                pipe_websocket_to_process(websocket, process),
                pipe_process_to_websocket(process, websocket),
                pipe_process_stderr(process),
            )
        finally:
            if process.returncode is None:
                logger.info("正在關閉本地 MCP 子程序...")
                process.terminate()
                try:
                    await asyncio.wait_for(process.wait(), timeout=5.0)
                except asyncio.TimeoutError:
                    process.kill()


async def connect_with_retry(uri: str, target_script: str):
    """具備自動斷線重連機制的連線迴圈。"""
    backoff = INITIAL_BACKOFF
    while True:
        try:
            await connect_to_server(uri, target_script)
            backoff = INITIAL_BACKOFF
        except KeyboardInterrupt:
            raise
        except Exception as e:
            logger.error(f"連線中斷或失敗: {e}，將於 {backoff} 秒後自動重試...")
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, MAX_BACKOFF)


def main():
    # 預設直接啟動同資料夾下的 youtube_server.py，免帶參數
    target_script = (
        sys.argv[1]
        if len(sys.argv) >= 2
        else os.path.join(BASE_DIR, "youtube_server.py")
    )
    if not os.path.isabs(target_script):
        target_script = os.path.abspath(target_script)

    endpoint_url = os.environ.get("MCP_ENDPOINT", "").strip()
    if not endpoint_url or "請填入" in endpoint_url or "your_token" in endpoint_url:
        logger.error(
            "❌ 尚未設定小智 MCP_ENDPOINT！\n"
            "請先到小智後台 (xiaozhi.me) -> 智能體「配置角色」-> 複製右下角的「MCP 接入點 (wss://...)」，\n"
            f"並填入 {os.path.join(BASE_DIR, '.env')} 檔案中的 MCP_ENDPOINT=... ！"
        )
        sys.exit(1)

    if not endpoint_url.startswith(("ws://", "wss://")):
        logger.error("❌ MCP_ENDPOINT 必須以 ws:// 或 wss:// 開頭！")
        sys.exit(1)

    try:
        asyncio.run(connect_with_retry(endpoint_url, target_script))
    except KeyboardInterrupt:
        logger.info("已手動停止小智 MCP 橋接器。")


if __name__ == "__main__":
    main()
