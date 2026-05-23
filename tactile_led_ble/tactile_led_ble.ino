/*
 * tactile_led_ble.ino
 * ESP32 AZ-Delivery C V4 – BLE-controlled WS2812B LED driver
 * for Tactile Image Display
 *
 * BLE Protocol:
 *   CMD_INIT       0x01  [CMD, total_screws, leds_per_screw, screws_per_row]
 *   CMD_SET_COLOR  0x02  [CMD, screw_id, R, G, B]
 *   CMD_CLEAR      0x03  [CMD]
 *   CMD_SCREW_DONE 0x04  [CMD, screw_id, brightness]
 *   CMD_BRIGHTNESS 0x05  [CMD, use_depth, default_brightness]
 *
 * UUIDs must match ble_controller.py:
 *   Service:        4fafc201-1fb5-459e-8fcc-c5c9c331914b
 *   Characteristic: beb5483e-36e1-4688-b7f5-ea07361b26a8
 *
 * GPIO:
 *   LED_PIN    = 4  – WS2812B data line
 *   BUTTON_PIN = 0  – BOOT button, active LOW, toggles BLE on/off
 *
 * NVS save/restore strategy:
 *   Namespace "tact2" (distinct from old "tactile" – clean break).
 *   R, G, B channels stored as three separate byte blobs to avoid any
 *   CRGB struct-layout ambiguity with putBytes on 3-byte strides.
 *   totalScrews / ledsPerScrew / screwsPerRow are also saved so that
 *   flashAllLEDs() uses the correct LED count after a reboot.
 *
 *   SAVE  → only when BLE is disabled via button press
 *   CLEAR → CMD_INIT (new print starting) or CMD_CLEAR
 *   CMD_SCREW_DONE does NOT write to NVS
 *
 * LED feedback on button press:
 *   BLE off → on : all LEDs flash GREEN 1 s, then restore prior display
 *   BLE on  → off: save leds[] to NVS, all LEDs flash RED 1 s, then restore
 */

#include <BLEDevice.h>
#include <BLEServer.h>
#include <BLEUtils.h>
#include <BLE2902.h>
#include <FastLED.h>
#include <Preferences.h>

// ── Configuration ──────────────────────────────────────────────────────────
#define LED_PIN         4
#define MAX_LEDS       400          // 14×14 × 2 LEDs/screw = 392 max
#define MAX_SCREWS     200          // 14×14 = 196 max
#define DEVICE_NAME    "TactileLED"
#define BUTTON_PIN     0            // BOOT button, active LOW

// ── UUIDs (must match ble_controller.py) ──────────────────────────────────
#define SERVICE_UUID  "4fafc201-1fb5-459e-8fcc-c5c9c331914b"
#define CHAR_UUID     "beb5483e-36e1-4688-b7f5-ea07361b26a8"

// ── Commands ───────────────────────────────────────────────────────────────
#define CMD_INIT        0x01
#define CMD_SET_COLOR   0x02
#define CMD_CLEAR       0x03
#define CMD_SCREW_DONE  0x04
#define CMD_BRIGHTNESS  0x05
#define CMD_PRINT_DONE  0x06

// ── LED state ──────────────────────────────────────────────────────────────
#define LED_OFFSET 0

CRGB    leds[MAX_LEDS];             // physical pixel buffer (ground truth)
CRGB    ledsBackup[MAX_LEDS];       // temporary backup during flash animation
CRGB    screwColors[MAX_SCREWS];    // pre-loaded colors for CMD_SCREW_DONE

int     totalScrews     = 196;
int     ledsPerScrew    = 1;
int     screwsPerRow    = 14;
bool    useDepthBright  = false;
uint8_t defaultBrightness = 255;

// ── BLE state ──────────────────────────────────────────────────────────────
BLEServer*         pServer      = nullptr;
BLECharacteristic* pChar        = nullptr;
bool               bleConnected = false;
bool               bleActive    = false;

// ── NVS ────────────────────────────────────────────────────────────────────
Preferences prefs;

// ── Thread safety ──────────────────────────────────────────────────────────
// loop() and BLE callbacks run in separate FreeRTOS tasks. FastLED.show()
// and leds[] writes from both tasks without synchronization corrupt the
// WS2812B bit-stream and leave LEDs stuck (e.g. flash color never clears).
// All leds[] mutations and FastLED.show() calls must hold ledMutex.
static SemaphoreHandle_t ledMutex = NULL;

// NVS writes from BLE callbacks block the BLE task for 100-500ms, causing
// visible lag. Defer them to loop() via these flags.
volatile bool pendingNvsClear = false;
volatile bool pendingNvsSave  = false;

// ── Button multi-tap state ─────────────────────────────────────────────────
int           btnPressCount  = 0;
unsigned long btnWindowStart = 0;
bool          btnPrevLow     = false;
unsigned long btnLastEdge    = 0;

// ── NVS helpers ────────────────────────────────────────────────────────────

// Save the physical pixel buffer – channels split into three separate blobs
// so there is no CRGB struct-stride ambiguity.  Namespace "tact2" avoids
// any ghost entries left by older firmware in the "tactile" namespace.
void nvsSaveState() {
    int count = totalScrews * ledsPerScrew;
    if (count > MAX_LEDS) count = MAX_LEDS;

    uint8_t rr[MAX_LEDS], gg[MAX_LEDS], bb[MAX_LEDS];
    for (int i = 0; i < count; i++) {
        rr[i] = leds[i].r;
        gg[i] = leds[i].g;
        bb[i] = leds[i].b;
    }

    prefs.begin("tact2", false);
    prefs.clear();
    prefs.putInt("count",   count);
    prefs.putInt("tscrews", totalScrews);
    prefs.putInt("lps",     ledsPerScrew);
    prefs.putInt("spr",     screwsPerRow);
    size_t rn = prefs.putBytes("r", rr, count);
    size_t gn = prefs.putBytes("g", gg, count);
    size_t bn = prefs.putBytes("b", bb, count);
    if (rn == (size_t)count && gn == (size_t)count && bn == (size_t)count) {
        prefs.putBool("valid", true);
        Serial.printf("NVS: saved %d LEDs OK\n", count);
    } else {
        Serial.printf("NVS: save FAILED r=%d g=%d b=%d expected %d\n",
                      rn, gn, bn, count);
    }
    prefs.end();
}

void nvsClear() {
    prefs.begin("tact2", false);
    prefs.putBool("valid", false);
    prefs.end();
    Serial.println("NVS: cleared");
}

// Load physical pixel buffer from NVS.  Also restores totalScrews /
// ledsPerScrew / screwsPerRow so flashAllLEDs() uses the correct count.
// Caller must call FastLED.show().  Returns false if no valid image stored.
bool nvsLoadState() {
    prefs.begin("tact2", true);
    bool valid = prefs.getBool("valid", false);
    if (!valid) { prefs.end(); Serial.println("NVS: no valid image"); return false; }
    int count = prefs.getInt("count", 0);
    if (count <= 0 || count > MAX_LEDS) { prefs.end(); return false; }

    totalScrews  = prefs.getInt("tscrews", totalScrews);
    ledsPerScrew = prefs.getInt("lps",     ledsPerScrew);
    screwsPerRow = prefs.getInt("spr",     screwsPerRow);

    uint8_t rr[MAX_LEDS], gg[MAX_LEDS], bb[MAX_LEDS];
    size_t rn = prefs.getBytes("r", rr, count);
    size_t gn = prefs.getBytes("g", gg, count);
    size_t bn = prefs.getBytes("b", bb, count);
    prefs.end();

    if (rn != (size_t)count || gn != (size_t)count || bn != (size_t)count) {
        Serial.printf("NVS: load mismatch r=%d g=%d b=%d expected %d\n",
                      rn, gn, bn, count);
        return false;
    }

    memset(leds, 0, sizeof(leds));
    for (int i = 0; i < count; i++) {
        leds[i].r = rr[i];
        leds[i].g = gg[i];
        leds[i].b = bb[i];
    }
    Serial.printf("NVS: loaded %d LEDs (tscrews=%d lps=%d spr=%d)\n",
                  count, totalScrews, ledsPerScrew, screwsPerRow);
    return true;
}

// ── LED helpers ────────────────────────────────────────────────────────────

// Safe FastLED.show() – always go through this, never call FastLED.show() directly
// (except in setup() before BLE starts, where no concurrency exists yet).
inline void showLeds() {
    xSemaphoreTake(ledMutex, portMAX_DELAY);
    FastLED.show();
    xSemaphoreGive(ledMutex);
}

// Map logical screw_id (row-major: y*W + x) to physical LED base index.
// Strip runs row-major serpentine – identical to printer toolhead path:
//   even rows (y even) → left to right  (x = 0 … W-1)  → stripPos = id
//   odd  rows (y odd)  → right to left  (x = W-1 … 0)  → mirror x within row
int screwIdToLedBase(int id) {
    int y = id / screwsPerRow;
    int x = id % screwsPerRow;
    int stripPos = (y % 2 == 0)
        ? id
        : y * screwsPerRow + (screwsPerRow - 1 - x);
    return stripPos * ledsPerScrew + LED_OFFSET;
}

void clearAll() {
    for (int i = 0; i < MAX_SCREWS; i++) screwColors[i] = CRGB::Black;
    xSemaphoreTake(ledMutex, portMAX_DELAY);
    memset(leds, 0, sizeof(leds));
    FastLED.show();
    xSemaphoreGive(ledMutex);
}

// Flash every active LED with color for durationMs, then restore prior state.
// Holds ledMutex for the entire duration so no BLE callback can corrupt
// leds[] or call FastLED.show() mid-frame (root cause of stuck flash color).
// vTaskDelay yields the CPU while holding the mutex – BLE callbacks block
// until the flash is done, then process normally.
void flashAllLEDs(CRGB color, unsigned long durationMs) {
    xSemaphoreTake(ledMutex, portMAX_DELAY);
    memcpy(ledsBackup, leds, sizeof(leds));
    int count = totalScrews * ledsPerScrew;
    if (count > MAX_LEDS) count = MAX_LEDS;
    for (int i = 0; i < count; i++) leds[i] = color;
    FastLED.show();
    vTaskDelay(pdMS_TO_TICKS(durationMs));      // yield without releasing mutex
    memcpy(leds, ledsBackup, sizeof(leds));
    FastLED.show();
    xSemaphoreGive(ledMutex);
}

// ── BLE toggle ─────────────────────────────────────────────────────────────

void setBleActive(bool enable) {
    if (enable == bleActive) return;
    bleActive = enable;

    if (enable) {
        flashAllLEDs(CRGB::Green, 1000);
        BLEDevice::startAdvertising();
        Serial.println("BLE: ON – advertising");
    } else {
        flashAllLEDs(CRGB::Red, 1000); // visual feedback first, then slow NVS write
        nvsSaveState();
        BLEDevice::getAdvertising()->stop();
        if (bleConnected) {
            pServer->disconnect(0);
            bleConnected = false;
        }
        Serial.println("BLE: OFF – image saved to NVS");
    }
}

// ── BLE Callbacks ──────────────────────────────────────────────────────────

class ServerCallbacks : public BLEServerCallbacks {
    void onConnect(BLEServer* pServer) override {
        bleConnected = true;
        Serial.println("BLE: client connected");
    }
    void onDisconnect(BLEServer* pServer) override {
        bleConnected = false;
        Serial.println("BLE: client disconnected");
        if (bleActive) {
            BLEDevice::startAdvertising();
            Serial.println("BLE: restarting advertising");
        }
    }
};

class CharCallbacks : public BLECharacteristicCallbacks {
    void onWrite(BLECharacteristic* pChar) override {
        // Use getData()/getLength() – binary-safe; getValue() truncates at 0x00.
        uint8_t* d   = pChar->getData();
        size_t   len = pChar->getLength();
        if (len == 0 || d == nullptr) return;
        uint8_t cmd = d[0];

        switch (cmd) {

            case CMD_INIT:
                // [CMD, total_screws, leds_per_screw, screws_per_row]
                if (len >= 3) {
                    totalScrews  = constrain((int)d[1], 1, MAX_SCREWS);
                    ledsPerScrew = constrain((int)d[2], 1, MAX_LEDS / totalScrews);
                    screwsPerRow = (len >= 4 && d[3] > 0) ? (int)d[3] : totalScrews;
                    clearAll();
                    pendingNvsClear = true; // defer NVS write out of BLE callback
                    Serial.printf("INIT: %d screws, %d LEDs/screw, %d/row\n",
                                  totalScrews, ledsPerScrew, screwsPerRow);
                }
                break;

            case CMD_SET_COLOR:
                // [CMD, screw_id, R, G, B]
                if (len >= 5) {
                    int id = (int)d[1];
                    if (id < MAX_SCREWS) {
                        screwColors[id] = CRGB(d[2], d[3], d[4]);
                        Serial.printf("SET_COLOR #%d → (%d,%d,%d)\n",
                                      id, d[2], d[3], d[4]);
                    }
                }
                break;

            case CMD_CLEAR:
                // [CMD]
                clearAll();
                pendingNvsClear = true; // defer NVS write out of BLE callback
                Serial.println("CLEAR all LEDs");
                break;

            case CMD_SCREW_DONE:
                // [CMD, screw_id, brightness]
                if (len >= 3) {
                    int     id     = (int)d[1];
                    uint8_t bright = d[2];
                    if (id < MAX_SCREWS) {
                        // Apply brightness to the pre-loaded color
                        CRGB col = screwColors[id];
                        if (bright < 255) {
                            col.r = (uint8_t)((uint16_t)col.r * bright / 255);
                            col.g = (uint8_t)((uint16_t)col.g * bright / 255);
                            col.b = (uint8_t)((uint16_t)col.b * bright / 255);
                        }

                        // Write directly to the physical pixel buffer
                        int base = screwIdToLedBase(id);
                        xSemaphoreTake(ledMutex, portMAX_DELAY);
                        for (int l = 0; l < ledsPerScrew; l++) {
                            int idx = base + l;
                            if (idx < MAX_LEDS) leds[idx] = col;
                        }
                        FastLED.show();
                        xSemaphoreGive(ledMutex);
                        // No NVS write – saved only on explicit button press
                        Serial.printf("SCREW_DONE #%d brightness=%d\n", id, bright);
                    }
                }
                break;

            case CMD_BRIGHTNESS:
                // [CMD, use_depth, default_brightness]
                if (len >= 3) {
                    useDepthBright    = (d[1] != 0);
                    defaultBrightness = d[2];
                    Serial.printf("BRIGHTNESS: use_depth=%d, default=%d\n",
                                  useDepthBright, defaultBrightness);
                }
                break;

            case CMD_PRINT_DONE:
                // [CMD] – print complete; defer NVS write out of BLE callback
                pendingNvsSave = true;
                Serial.println("PRINT_DONE: NVS save deferred to loop()");
                break;

            default:
                Serial.printf("Unknown BLE cmd: 0x%02X\n", cmd);
                break;
        }
    }
};

// ── Setup ──────────────────────────────────────────────────────────────────

void setup() {
    Serial.begin(115200);
    delay(500);
    Serial.println("\nTactile LED Controller starting…");

    pinMode(BUTTON_PIN, INPUT_PULLUP);

    ledMutex = xSemaphoreCreateMutex();

    // FastLED
    FastLED.addLeds<WS2812B, LED_PIN, GRB>(leds, MAX_LEDS);
    FastLED.setBrightness(255);
    memset(leds, 0, sizeof(leds));
    FastLED.show();

    clearAll();

    // Restore saved image.  The LED strip has a separate 5V supply and holds
    // its state through an ESP reset.  During boot, GPIO glitches corrupt the
    // WS2812B state machine.  We flush that by waiting 500 ms (well above the
    // strip's reset threshold) and then sending the frame twice so it lands
    // cleanly regardless of what the strip received during boot.
    if (nvsLoadState()) {
        delay(500);
        FastLED.show();
        delay(50);
        FastLED.show();
        Serial.println("NVS: image displayed");
    } else {
        Serial.println("NVS: no saved image – starting blank");
    }

    // BLE init – advertising starts only on button press
    BLEDevice::init(DEVICE_NAME);
    pServer = BLEDevice::createServer();
    pServer->setCallbacks(new ServerCallbacks());

    BLEService* pService = pServer->createService(SERVICE_UUID);
    pChar = pService->createCharacteristic(
        CHAR_UUID,
        BLECharacteristic::PROPERTY_WRITE |
        BLECharacteristic::PROPERTY_WRITE_NR   // Write Without Response
    );
    pChar->setCallbacks(new CharCallbacks());
    pChar->addDescriptor(new BLE2902());
    pService->start();

    BLEAdvertising* pAdv = BLEDevice::getAdvertising();
    pAdv->addServiceUUID(SERVICE_UUID);
    pAdv->setScanResponse(true);
    pAdv->setMinPreferred(0x06);
    pAdv->setMinPreferred(0x12);

    btnLastEdge = millis(); // prevent spurious trigger right after startup

    // Re-apply image after BLE init in case BLE setup briefly perturbs GPIO.
    FastLED.show();

    Serial.printf("Ready – BOOT button (GPIO %d) toggles BLE\n", BUTTON_PIN);
    Serial.printf("LED pin: GPIO %d, max %d LEDs\n", LED_PIN, MAX_LEDS);
}

// ── Loop ───────────────────────────────────────────────────────────────────

void loop() {
    unsigned long now = millis();
    bool btnLow = (digitalRead(BUTTON_PIN) == LOW);

    // Detect press edge with 50 ms debounce
    if (btnLow && !btnPrevLow && now - btnLastEdge > 50) {
        btnLastEdge = now;
        if (btnPressCount == 0) {
            btnWindowStart = now;
        }
        if (now - btnWindowStart <= 700) {
            btnPressCount++;
        } else {
            // Window expired – start fresh
            btnWindowStart = now;
            btnPressCount  = 1;
        }
        // Triple press: clear all LEDs immediately
        if (btnPressCount >= 3) {
            clearAll();
            nvsClear();
            btnPressCount = 0;
            Serial.println("Button: triple-press → LEDs off");
        }
    }
    btnPrevLow = btnLow;

    // Single press: act after 0.7 s window expires (2 presses = ignored)
    if (btnPressCount > 0 && now - btnWindowStart > 700) {
        if (btnPressCount == 1) {
            setBleActive(!bleActive);
        }
        btnPressCount = 0;
    }

    // Process deferred NVS operations (kept out of BLE callbacks to avoid lag).
    if (pendingNvsClear) { pendingNvsClear = false; nvsClear(); }
    if (pendingNvsSave)  { pendingNvsSave  = false; nvsSaveState(); }

    // Refresh LEDs every second so a strip that powers up after the ESP
    // receives the current image within one tick.
    static unsigned long lastRefreshMs = 0;
    if (now - lastRefreshMs >= 1000) {
        lastRefreshMs = now;
        showLeds();
    }

    delay(10);
}
