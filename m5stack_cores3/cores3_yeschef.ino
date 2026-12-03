/**
 * YesChef - M5Stack CoreS3 食譜分享觸發與串接確認範例韌體 (M5Unified 通用版)
 *
 * 相依函式庫 (請在 Arduino IDE 左側「Library Manager (程式庫管理員)」搜尋並安裝)：
 * 1. M5Unified (官方統一函式庫，原生支援 M5Stack CoreS3 螢幕、觸控與喇叭，不需額外安裝 M5CoreS3)
 * 2. M5GFX (通常隨 M5Unified 自動安裝)
 * 3. ArduinoJson
 */

#if __has_include(<M5Unified.h>)
  #include <M5Unified.h>
#elif __has_include(<M5CoreS3.h>)
  #include <M5CoreS3.h>
#else
  #error "請在 Arduino IDE 左側 Library Manager 搜尋並安裝 'M5Unified' 與 'ArduinoJson' 函式庫！"
#endif

#include <WiFi.h>
#include <HTTPClient.h>
#include <ArduinoJson.h>

// ======= 請修改為你的 Wi-Fi 與後端主機 IP =======
const char* WIFI_SSID     = "YOUR_WIFI_SSID";
const char* WIFI_PASSWORD = "YOUR_WIFI_PASSWORD";
const char* SERVER_BASE   = "http://192.168.0.105:8000"; // 執行 share_bridge_server.py 的電腦區網 IP
// ===============================================

String currentStatus = "IDLE";
String currentVideoId = "";
String currentTitle = "";
unsigned long lastPollTime = 0;
const unsigned long POLL_INTERVAL_MS = 2000;

void drawIdleScreen() {
    M5.Display.fillScreen(TFT_BLACK);
    M5.Display.setTextColor(TFT_WHITE);
    M5.Display.setTextSize(2);
    M5.Display.setCursor(16, 30);
    M5.Display.println("YesChef x M5CoreS3");
    M5.Display.setTextSize(2);
    M5.Display.setCursor(16, 85);
    M5.Display.println("Waiting for phone");
    M5.Display.setCursor(16, 115);
    M5.Display.println("to share recipe...");
}

void drawPendingConfirmScreen(const String& title) {
    // 發出雙聲提示音提醒使用者
    M5.Speaker.tone(1200, 120);
    delay(150);
    M5.Speaker.tone(1600, 150);

    M5.Display.fillScreen(TFT_NAVY);
    M5.Display.setTextColor(TFT_YELLOW);
    M5.Display.setTextSize(2);
    M5.Display.setCursor(12, 16);
    M5.Display.println("New Recipe Video!");

    M5.Display.setTextColor(TFT_WHITE);
    M5.Display.setCursor(12, 55);
    M5.Display.println(title.substring(0, 36));

    M5.Display.setTextColor(TFT_CYAN);
    M5.Display.setCursor(12, 120);
    M5.Display.println("Connect recipe to MCP?");

    // 繪製觸控按鈕 [YES / 確認串接] (左半邊 x: 10~150, y: 170~225)
    M5.Display.fillRoundRect(10, 170, 140, 55, 8, TFT_DARKGREEN);
    M5.Display.setTextColor(TFT_WHITE);
    M5.Display.setCursor(25, 190);
    M5.Display.print("YES (Connect)");

    // 繪製觸控按鈕 [NO / 取消] (右半邊 x: 170~310, y: 170~225)
    M5.Display.fillRoundRect(170, 170, 140, 55, 8, TFT_MAROON);
    M5.Display.setTextColor(TFT_WHITE);
    M5.Display.setCursor(190, 190);
    M5.Display.print("NO (Cancel)");
}

void drawActiveScreen(const String& title) {
    M5.Speaker.tone(2000, 150);
    M5.Display.fillScreen(TFT_DARKGREEN);
    M5.Display.setTextColor(TFT_WHITE);
    M5.Display.setTextSize(2);
    M5.Display.setCursor(12, 20);
    M5.Display.println("Recipe Connected!");

    M5.Display.setTextColor(TFT_YELLOW);
    M5.Display.setCursor(12, 65);
    M5.Display.println(title.substring(0, 36));

    M5.Display.setTextColor(TFT_WHITE);
    M5.Display.setCursor(12, 145);
    M5.Display.println("Ask Xiaozhi / YouTube MCP");
    M5.Display.setCursor(12, 175);
    M5.Display.println("about ingredients & steps!");
}

void sendConfirmRequest(bool accept) {
    if (WiFi.status() != WL_CONNECTED) return;

    HTTPClient http;
    String url = String(SERVER_BASE) + "/api/m5/confirm";
    http.begin(url);
    http.addHeader("Content-Type", "application/json");

    String payload = accept ? "{\"accept\": true}" : "{\"accept\": false}";
    http.POST(payload);
    http.end();
}

void pollBackendStatus() {
    if (WiFi.status() != WL_CONNECTED) return;

    HTTPClient http;
    String url = String(SERVER_BASE) + "/api/m5/poll";
    http.begin(url);
    int httpCode = http.GET();

    if (httpCode == 200) {
        String body = http.getString();
        JsonDocument doc;
        if (deserializeJson(doc, body) == DeserializationError::Ok) {
            String newStatus = doc["status"] | "IDLE";
            String newVideoId = doc["video_id"] | "";
            String newTitle = doc["title"] | "";

            if (newStatus != currentStatus || newVideoId != currentVideoId) {
                currentStatus = newStatus;
                currentVideoId = newVideoId;
                currentTitle = newTitle;

                if (currentStatus == "PENDING_CONFIRM") {
                    drawPendingConfirmScreen(currentTitle);
                } else if (currentStatus == "ACTIVE") {
                    drawActiveScreen(currentTitle);
                } else {
                    drawIdleScreen();
                }
            }
        }
    }
    http.end();
}

void setup() {
    auto cfg = M5.config();
    M5.begin(cfg);
    M5.Speaker.setVolume(128);

    M5.Display.fillScreen(TFT_BLACK);
    M5.Display.setTextSize(2);
    M5.Display.setCursor(12, 20);
    M5.Display.println("Connecting Wi-Fi...");

    WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
    while (WiFi.status() != WL_CONNECTED) {
        delay(500);
        M5.Display.print(".");
    }

    drawIdleScreen();
}

void loop() {
    M5.update();

    // 當處於 PENDING_CONFIRM (詢問是否串接) 狀態時，偵測 CoreS3 觸控螢幕點擊
    if (currentStatus == "PENDING_CONFIRM" && M5.Touch.getCount() > 0) {
        auto t = M5.Touch.getDetail(0);
        if (t.wasPressed()) {
            // 點擊左下方 [YES (Connect)] 按鈕區域
            if (t.y >= 165 && t.x >= 10 && t.x <= 155) {
                M5.Display.fillScreen(TFT_BLACK);
                M5.Display.setCursor(20, 100);
                M5.Display.println("Loading transcript...");
                sendConfirmRequest(true);
                pollBackendStatus();
            }
            // 點擊右下方 [NO (Cancel)] 按鈕區域
            else if (t.y >= 165 && t.x >= 165 && t.x <= 315) {
                sendConfirmRequest(false);
                pollBackendStatus();
            }
        }
    }

    if (millis() - lastPollTime >= POLL_INTERVAL_MS) {
        lastPollTime = millis();
        pollBackendStatus();
    }
}
