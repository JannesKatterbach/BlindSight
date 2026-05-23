/*
 * LED Test – Tactile Image Display
 * Schaltet die ersten 15 LEDs ein (weiß).
 *
 * Board:    ESP32 Dev Module
 * Library:  FastLED
 *
 * Pin-Hinweis: GPIO 1 = UART0 TX → Glitches beim Flashen möglich.
 * Ändere LED_PIN auf 4, falls der Strip während des Flashens flackert.
 */

#include <FastLED.h>

#define LED_PIN     4       // Datenleitung → DIN des LED-Strips
#define NUM_LEDS    15      // Erste 15 LEDs einschalten
#define LED_TYPE    WS2812B
#define COLOR_ORDER GRB     // WS2812B-4020 nutzt GRB

CRGB leds[NUM_LEDS];

void setup() {
  Serial.begin(115200);

  FastLED.addLeds<LED_TYPE, LED_PIN, COLOR_ORDER>(leds, NUM_LEDS);
  FastLED.setBrightness(80);   // 0–255, 80 = ~30% (schonend für den Test)

  // Alle 15 LEDs weiß einschalten
  fill_solid(leds, NUM_LEDS, CRGB::White);
  FastLED.show();

  Serial.println("LED Test: erste 15 LEDs an (weiß).");
}

void loop() {
  // Nichts – LEDs bleiben an
}
