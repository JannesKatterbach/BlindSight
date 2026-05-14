/*
 * tactile_led_ble.ino
 * ESP32 AZ-Delivery C V4 – BLE-controlled WS2812B LED driver
 * for Tactile Image Display
 *
 * BLE Protocol:
 *   CMD_INIT       0x01  [CMD, total_screws, leds_per_screw, screws_per_row]  4 bytes
 *   CMD_SET_COLOR  0x02  [CMD, screw_id, R, G, B]
 *   CMD_CLEAR      0x03  [CMD]
 *   CMD_SCREW_DONE 0x04  [CMD, screw_id, brightness]
 *   CMD_BRIGHTNESS 0x05  [CMD, use_depth, default_brightness]
 *
 * UUIDs must match ble_controller.py:
 *   Service:        4fafc201-1fb5-459e-8fcc-c5c9c331914b
 *   Characteristic: beb5483e-36e1-4688-b7f5-ea07361b26a8
 *
 * Dependencies (install via Arduino Library Manager):
 *   - FastLED  (Daniel Garcia)
 *   - ESP32 BLE Arduino  (Neil Kolban, bundled with esp32 board package)
 *
 * Board: "ESP32 Dev Module"  (AZ-Delivery C V4 = ESP32-WROOM-32)
 *
 * ⚠️ GPIO 1 = UART0 TX.  Safe to use for WS2812B ONLY after programming.
 *   During serial flashing this pin is active!
 *   Alternative safe pins: 4, 5, 13, 16, 17, 18, 19, 21, 22, 23.
 *   Change LED_PIN below if you have issues.
 */

#include <BLEDevice.h>
#include <BLEServer.h>
#include <BLEUtils.h>
#include <BLE2902.h>
#include <FastLED.h>

// ── Configuration ──────────────────────────────────────────────────────────
#define LED_PIN          4          // ← Change if needed (see warning above)
#define MAX_LEDS        400         // Maximum LEDs on the strip (14×14 × 2 = 392)
#define MAX_SCREWS      200         // Maximum screws (14×14 = 196)
#define DEVICE_NAME     "TactileLED"

// ── UUIDs (must match ble_controller.py) ──────────────────────────────────
#define SERVICE_UUID  "4fafc201-1fb5-459e-8fcc-c5c9c331914b"
#define CHAR_UUID     "beb5483e-36e1-4688-b7f5-ea07361b26a8"

// ── Commands ───────────────────────────────────────────────────────────────
#define CMD_INIT        0x01
#define CMD_SET_COLOR   0x02
#define CMD_CLEAR       0x03
#define CMD_SCREW_DONE  0x04
#define CMD_BRIGHTNESS  0x05

// ── LED state ──────────────────────────────────────────────────────────────
#define LED_OFFSET 0            // LED 0 is used (no mechanical constraint)

CRGB leds[MAX_LEDS];
CRGB screwColors[MAX_SCREWS];   // Pre-loaded colors (set before printing)
bool screwLit[MAX_SCREWS];      // Whether each screw LED is currently on

int  totalScrews    = 196;      // Updated via CMD_INIT (14×14 default)
int  ledsPerScrew   = 1;        // Updated via CMD_INIT
int  screwsPerRow   = 14;       // Updated via CMD_INIT (= screw_count_x)
bool useDepthBright = false;    // Use per-screw brightness from CMD_SCREW_DONE
uint8_t defaultBrightness = 255;

bool ledsDirty = false;         // Needs FastLED.show()

// ── BLE state ──────────────────────────────────────────────────────────────
BLEServer*         pServer     = nullptr;
BLECharacteristic* pChar       = nullptr;
bool               bleConnected = false;

// ── Helpers ────────────────────────────────────────────────────────────────

// Map logical screw_id (row-major: y*W+x) to physical LED base index.
// The LED strip winds column-by-column (perpendicular to the toolhead path):
//   even columns (x even) → top to bottom  (y = 0 … H-1)
//   odd  columns (x odd)  → bottom to top  (y = H-1 … 0)
// Both start at the same corner as the printer (x=0, y=0).
int screwIdToLedBase(int id) {
    int y = id / screwsPerRow;
    int x = id % screwsPerRow;
    int screwsPerCol = totalScrews / screwsPerRow;
    int serpPos = (x % 2 == 0)
        ? (x * screwsPerCol + y)
        : (x * screwsPerCol + screwsPerCol - 1 - y);
    return serpPos * ledsPerScrew + LED_OFFSET;
}

void clearAll() {
    for (int i = 0; i < MAX_SCREWS; i++) {
        screwColors[i] = CRGB::Black;
        screwLit[i]    = false;
    }
    FastLED.clear();
    ledsDirty = true;
}

void applyLEDs() {
    for (int s = 0; s < totalScrews; s++) {
        if (!screwLit[s]) continue;
        int base = screwIdToLedBase(s);
        for (int l = 0; l < ledsPerScrew; l++) {
            int idx = base + l;
            if (idx < MAX_LEDS) {
                leds[idx] = screwColors[s];
            }
        }
    }
    FastLED.show();
    ledsDirty = false;
}

// ── BLE Callbacks ──────────────────────────────────────────────────────────

class ServerCallbacks : public BLEServerCallbacks {
    void onConnect(BLEServer* pServer) override {
        bleConnected = true;
        Serial.println("BLE: Client connected");
    }
    void onDisconnect(BLEServer* pServer) override {
        bleConnected = false;
        Serial.println("BLE: Client disconnected – restarting advertising");
        BLEDevice::startAdvertising();
    }
};

class CharCallbacks : public BLECharacteristicCallbacks {
    void onWrite(BLECharacteristic* pChar) override {
        // Use getData()/getDataLength() for binary-safe access.
        // getValue() returns String/std::string which can truncate at 0x00 bytes.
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
                    if (len >= 4 && d[3] > 0) {
                        screwsPerRow = (int)d[3];
                    } else {
                        screwsPerRow = totalScrews; // fallback: single row
                    }
                    clearAll();
                    Serial.printf("INIT: %d screws, %d LEDs each, %d per row\n",
                                  totalScrews, ledsPerScrew, screwsPerRow);
                }
                break;

            case CMD_SET_COLOR:
                // [CMD, screw_id, R, G, B]
                if (len >= 5) {
                    int id = d[1];
                    if (id < MAX_SCREWS) {
                        screwColors[id] = CRGB(d[2], d[3], d[4]);
                        // Do NOT light up yet – wait for CMD_SCREW_DONE
                        Serial.printf("SET_COLOR #%d → (%d,%d,%d)\n", id, d[2], d[3], d[4]);
                    }
                }
                break;

            case CMD_CLEAR:
                // [CMD]
                clearAll();
                Serial.println("CLEAR all LEDs");
                break;

            case CMD_SCREW_DONE:
                // [CMD, screw_id, brightness]
                if (len >= 3) {
                    int id         = d[1];
                    uint8_t bright = d[2];
                    if (id < MAX_SCREWS) {
                        screwLit[id] = true;

                        // Scale color by brightness
                        CRGB col = screwColors[id];
                        if (bright < 255) {
                            col.r = (uint8_t)((uint16_t)col.r * bright / 255);
                            col.g = (uint8_t)((uint16_t)col.g * bright / 255);
                            col.b = (uint8_t)((uint16_t)col.b * bright / 255);
                        }

                        // Light up all LEDs for this screw (serpentine mapping)
                        int base = screwIdToLedBase(id);
                        for (int l = 0; l < ledsPerScrew; l++) {
                            int idx = base + l;
                            if (idx < MAX_LEDS) {
                                leds[idx] = col;
                            }
                        }
                        FastLED.show();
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

    // FastLED
    FastLED.addLeds<WS2812B, LED_PIN, GRB>(leds, MAX_LEDS);
    FastLED.setBrightness(255);
    FastLED.clear();
    FastLED.show();

    clearAll();

    // BLE
    BLEDevice::init(DEVICE_NAME);
    pServer = BLEDevice::createServer();
    pServer->setCallbacks(new ServerCallbacks());

    BLEService* pService = pServer->createService(SERVICE_UUID);

    pChar = pService->createCharacteristic(
        CHAR_UUID,
        BLECharacteristic::PROPERTY_WRITE |
        BLECharacteristic::PROPERTY_WRITE_NR   // Write Without Response (faster)
    );
    pChar->setCallbacks(new CharCallbacks());
    pChar->addDescriptor(new BLE2902());

    pService->start();

    BLEAdvertising* pAdv = BLEDevice::getAdvertising();
    pAdv->addServiceUUID(SERVICE_UUID);
    pAdv->setScanResponse(true);
    pAdv->setMinPreferred(0x06);   // Helps with iOS connections
    pAdv->setMinPreferred(0x12);
    BLEDevice::startAdvertising();

    Serial.printf("BLE advertising as '%s'\n", DEVICE_NAME);
    Serial.printf("LED pin: GPIO %d, max %d LEDs\n", LED_PIN, MAX_LEDS);
}

// ── Loop ───────────────────────────────────────────────────────────────────

void loop() {
    // Nothing time-critical needed here –
    // BLE callbacks run in their own FreeRTOS task.
    delay(100);
}
