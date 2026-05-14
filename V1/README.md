# 🖐️ Tactile Image Display – G-Code Generator + Live Print Controller

Converts digital images into tactile screw reliefs on a modified 3D printer.
Dark pixels → deeper screws → the image becomes touchable.

LEDs per screw light up in the image's original color as each screw finishes.

---

## Architecture

```
┌─────────────────────────────────────────┐
│          Raspberry Pi 3B+               │
│                                         │
│  ┌───────────┐    ┌──────────────────┐  │
│  │ Gradio UI │    │  gcode_generator │  │
│  │ :7860     │───▶│  + depth matrix  │  │
│  └───────────┘    │  + color matrix  │  │
│        │          └──────────────────┘  │
│        │                  │             │
│  ┌─────▼──────┐    ┌──────▼─────────┐  │
│  │ BLE        │    │ printer_serial  │  │
│  │ Controller │    │ (pyserial)      │  │
│  └─────┬──────┘    └──────┬─────────┘  │
│        │                  │             │
└────────┼──────────────────┼─────────────┘
         │ BLE              │ USB Serial
         ▼                  ▼
    ┌─────────┐      ┌─────────────┐
    │ ESP32   │      │ Anycubic    │
    │ + LEDs  │      │ Kobra Max   │
    └─────────┘      └─────────────┘
```

## How It Works

1. Upload or draw an image in the web UI
2. Depth matrix (grayscale) → controls screw depth
3. Color matrix (RGB) → controls LED color per screw
4. Click **PRINT** → Pi sends G-Code live over USB serial (no file needed)
5. After each screw's `M400` `ok`, the matching LED(s) light up via BLE

### Why M400?
Marlin sends `ok` immediately when it *receives* a G0/G1 command (buffered).
`M400` tells Marlin to pause until all buffered moves complete, then sends `ok`.
This `ok` is the precise moment the screw is physically at its target depth.

---

## Installation

### Raspberry Pi

```bash
bash setup_pi.sh
source venv/bin/activate
python ui_app.py
```

### ESP32 (Arduino IDE)

1. Install board: **esp32** by Espressif (Boards Manager)
2. Select board: **ESP32 Dev Module**
3. Install libraries:
   - `FastLED` (Daniel Garcia)
   - `ESP32 BLE Arduino` (bundled with esp32 board package)
4. Open `esp32/tactile_led_ble/tactile_led_ble.ino`
5. Adjust `LED_PIN` if needed (default: GPIO 1, see warning below)
6. Flash to ESP32

> ⚠️ **GPIO 1 = UART0 TX** on the ESP32.
> This is safe for LED control during normal operation but active during serial
> flashing. Use GPIO 4, 5, 13, 16 etc. if you need to flash with LEDs attached.

---

## Project Structure

```
├── gcode_generator.py   # Image processing & G-Code generation
├── printer_serial.py    # Serial communication with Marlin (pyserial)
├── ble_controller.py    # BLE client (bleak) → ESP32 LED control
├── ui_app.py            # Gradio Web UI (network-accessible)
├── setup_pi.sh          # Pi OS dependency installer
├── settings.json        # Saved settings (auto-generated)
├── output/              # Generated G-Code and preview images
└── esp32/
    └── tactile_led_ble/
        └── tactile_led_ble.ino   # ESP32 Arduino firmware
```

---

## BLE Protocol

| Packet | Bytes | Description |
|--------|-------|-------------|
| `CMD_INIT` | `[0x01, total_screws, leds_per_screw]` | Reset ESP32 LED state |
| `CMD_SET_COLOR` | `[0x02, screw_id, R, G, B]` | Pre-load color (LED stays off) |
| `CMD_CLEAR` | `[0x03]` | Turn off all LEDs |
| `CMD_SCREW_DONE` | `[0x04, screw_id, brightness]` | Light up screw |
| `CMD_BRIGHTNESS` | `[0x05, use_depth, default]` | Configure brightness mode |

## Parameter Reference

| Parameter | Default | Description |
|---|---|---|
| Screws X / Y | 7 / 7 | Grid size |
| Screw Spacing | 18.0 mm | Center-to-center distance |
| Start X / Y | 294.0 / 265.0 mm | First screw position on bed |
| Screw Pitch | 5.0 mm/rotation | Linear travel per rotation |
| Max Depth | 20.0 mm | Maximum screw travel |
| E per Rotation | 7.54 | Extruder units per full rotation |
| Invert Rotation | Yes | Negate E values |
| Safe Z Height | 80.0 mm | Clearance between screws |
| Screw Head Height | 33.0 mm | Z where bit touches head |
| Z Pressure Offset | 3.0 mm | Extra pressure (TPU spring) |
| Travel Speed | 5300 mm/min | XY movement |
| Lowering Speed | 2500 mm/min | Z axis |
| Screw Speed | 800 mm/min | While rotating |
| LEDs per Screw | 2 | LEDs to light per screw |
| LED Brightness = Depth | No | If on: dim LEDs for shallow screws |

## ⚠️ Safety Notes

1. **Keep distance** – printer moves automatically at full speed
2. **Emergency stop** ready (Klipper/Marlin UI or physical switch)
3. **Dry run first** – raise `z_safe_height` and verify movement pattern
4. **Reset mode** leaves screws at ~10% depth – don't modify without understanding mechanics

## TODO

- `tactile.local` mDNS (add `avahi-daemon` + hostnamectl)
- Klipper migration (if printer is ever reflashed)
- Multi-color drawing canvas (currently grayscale)

## License

MIT – Use at your own risk.
