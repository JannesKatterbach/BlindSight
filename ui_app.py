"""
ui_app.py – Tactile Image Display Web Interface
Runs on Raspberry Pi, accessible from local network.
"""

import gradio as gr
import numpy as np
import os
import json
import re
import socket
import threading
import logging
import time
import base64
from io import BytesIO
from pathlib import Path
from PIL import Image

from gcode_generator import GCodeGenerator
from printer_serial import PrinterSerial
from ble_controller import BLEController

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%H:%M:%S",
)
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)
logging.getLogger("gradio").setLevel(logging.WARNING)
logging.getLogger("uvicorn").setLevel(logging.WARNING)
logging.getLogger("bleak").setLevel(logging.WARNING)
logging.getLogger("asyncio").setLevel(logging.WARNING)
logger = logging.getLogger(__name__)

SETTINGS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "settings.json")
OUTPUT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "output")
os.makedirs(OUTPUT_DIR, exist_ok=True)

# ── Global state ──────────────────────────────────────────────────────────────

gen = GCodeGenerator()
printer = PrinterSerial()
ble = BLEController()

# Shared state dict – updated by background threads, read by UI
state = {
    "serial_status": "disconnected",
    "ble_status":    "disconnected",
    "print_running": False,
    "print_log":     [],
    "leds_per_screw": 2,
}

# ── Callbacks from background threads ────────────────────────────────────────

def _on_serial_status(status: str):
    state["serial_status"] = status

def _on_ble_status(status: str):
    state["ble_status"] = status

printer.on_status_change = _on_serial_status
ble.on_status_change     = _on_ble_status

# ── Settings persistence ──────────────────────────────────────────────────────

DEFAULT_SETTINGS = {
    "screw_count_x": 7, "screw_count_y": 7,
    "screw_spacing": 18.0,
    "start_x": 294.0, "start_y": 265.0,
    "screw_pitch": 5.0, "max_screw_depth": 20.0,
    "e_per_rotation": 7.54, "invert_rotation": True,
    "z_safe_height": 80.0, "initial_screw_height": 38.0,
    "z_pressure_offset": 3.0,
    "speed_travel": 5300, "speed_lower": 2500, "speed_screw": 800,
    "crop_mode": "center", "invert_image": True,
    # Serial
    "serial_port": "/dev/ttyUSB1", "serial_baudrate": 115200,
    # BLE
    "ble_device_name": "TactileLED",
    # LED
    "leds_per_screw": 1, "use_depth_brightness": False,
    "led_enabled": True, "led_brightness": 50,
}

def load_settings() -> dict:
    if os.path.exists(SETTINGS_FILE):
        try:
            with open(SETTINGS_FILE) as f:
                data = json.load(f)
            return {**DEFAULT_SETTINGS, **data}
        except Exception:
            pass
    return dict(DEFAULT_SETTINGS)

def load_all_ui_values():
    """Return all settings in the order of all_settings_inputs for demo.load."""
    s = load_settings()
    return (
        s["screw_count_x"], s["screw_count_y"], s["screw_spacing"],
        s["start_x"], s["start_y"],
        s["screw_pitch"], s["max_screw_depth"], s["e_per_rotation"], s["invert_rotation"],
        s["z_safe_height"], s["initial_screw_height"], s["z_pressure_offset"],
        s["speed_travel"], s["speed_lower"], s["speed_screw"],
        s["crop_mode"], s["invert_image"],
        s["serial_port"], str(s["serial_baudrate"]), s["ble_device_name"],
        s["leds_per_screw"], s["use_depth_brightness"],
        s.get("led_enabled", True), s.get("led_brightness", 50),
    )

def save_settings(s: dict) -> str:
    with open(SETTINGS_FILE, 'w') as f:
        json.dump(s, f, indent=2)
    return "✓ Settings saved"

# ── Network helpers ───────────────────────────────────────────────────────────

def get_local_ip() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"

LOCAL_IP = get_local_ip()
PORT = 7860

# ── Apply parameters helper ───────────────────────────────────────────────────

def apply_params(
    sx, sy, spacing, ox, oy,
    pitch, depth, erot, inv_rot,
    zsafe, zscrew, zpres,
    spd_t, spd_l, spd_s,
    crop, inv_img,
):
    gen.set_parameters(
        sx, sy, spacing, ox, oy,
        pitch, depth, erot, inv_rot,
        zsafe, zscrew, zpres,
        spd_t, spd_l, spd_s,
        crop, inv_img,
    )

# ── Image processing ──────────────────────────────────────────────────────────

def process_upload(image_path, *params):
    if image_path is None:
        return None, None, "No image uploaded."
    apply_params(*params)
    try:
        gen.load_and_process_image(image_path)
        preview_path = os.path.join(OUTPUT_DIR, "preview.png")
        gen.generate_preview_image(preview_path)
        return preview_path, image_path, f"✓ Image loaded – {gen.screw_count_x}×{gen.screw_count_y} screws"
    except Exception as exc:
        return None, None, f"Error: {exc}"

def process_draw_canvas(b64_data: str):
    """Called from the custom HTML canvas; b64_data is a data:image/png;base64,... URL."""
    if not b64_data or not isinstance(b64_data, str) or not b64_data.startswith("data:image"):
        recv = repr(b64_data)[:60] if b64_data is not None else "None"
        logger.warning(f"process_draw_canvas: invalid input: {recv}")
        return None, f"Canvas not ready (got: {recv[:40]}). Paint something first, then click again."
    try:
        header, payload = b64_data.split(",", 1)
        img = Image.open(BytesIO(base64.b64decode(payload))).convert("RGB")
        gen.process_drawn_image(img)
        preview_path = os.path.join(OUTPUT_DIR, "preview.png")
        gen.generate_preview_image(preview_path)
        return preview_path, f"✓ Drawing processed – {gen.screw_count_x}×{gen.screw_count_y} screws"
    except Exception as exc:
        return None, f"Error processing drawing: {exc}"

# ── Serial connection ─────────────────────────────────────────────────────────

def connect_serial(port, baudrate):
    # Auto-detect port if field is empty
    if not port or not port.strip():
        port = printer.find_port()
        if not port:
            return "🔴 No serial port found (/dev/ttyUSB* or /dev/ttyACM*)"
    ok, msg = printer.connect(port, int(baudrate))
    status = f"🟢 Connected: {port}" if ok else f"🔴 {msg}"
    return status

def disconnect_serial():
    printer.disconnect()
    return "⚫ Disconnected"

# ── BLE connection ────────────────────────────────────────────────────────────

def apply_ble_settings(device_name):
    ble.device_name = device_name
    return f"BLE device name set to: {device_name}"

def test_leds(leds_per_screw, screw_count_x, screw_count_y, led_enabled, led_brightness):
    if not ble.connected:
        return "🔴 BLE not connected"
    if not led_enabled:
        return "⚫ LEDs disabled"
    w = int(screw_count_x)
    h = int(screw_count_y)
    total = w * h
    bval = int(led_brightness / 100 * 255)
    threading.Thread(
        target=ble.flash_test,
        args=(total, int(leds_per_screw), w),
        kwargs={"brightness": bval},
        daemon=True,
    ).start()
    return f"💡 Flashing {w}×{h}={total} screws @ {led_brightness}%…"

def led_off():
    if not ble.connected:
        return "🔴 BLE not connected"
    ble.send_clear()
    return "⚫ LEDs off"

# ── Print / Reset ─────────────────────────────────────────────────────────────

def _run_print(reverse_mode: bool, leds_per_screw: int, use_depth_brightness: bool,
               print_target: str = "Printer & LEDs", led_brightness: int = 50):
    """Background thread: send G-Code and/or trigger LEDs screw-by-screw.
    print_target: 'Printer & LEDs' | 'Printer only' | 'LEDs only'
    """
    use_printer = print_target in ("Printer & LEDs", "Printer only")
    use_leds    = print_target in ("Printer & LEDs", "LEDs only")

    state["print_running"] = True
    state["print_log"] = []
    log = state["print_log"]

    def append(msg):
        log.append(msg)
        logger.info(msg)

    try:
        logger.info(f"[PRINT START] target={print_target}  printer.connected={printer.connected}  "
                    f"depth_matrix={'loaded' if gen.depth_matrix is not None else 'None'}")

        if gen.depth_matrix is None:
            append("❌ No image loaded!")
            return

        # BLE setup
        ble.use_depth_brightness = use_depth_brightness
        ble.default_brightness = int(led_brightness / 100 * 255)
        state["leds_per_screw"] = leds_per_screw

        # ── LEDs only mode ────────────────────────────────────────────────────
        if not use_printer:
            if not ble.connected:
                append("❌ BLE not connected!")
                return
            if gen.color_matrix is None:
                append("❌ No image loaded!")
                return
            append("📡 Uploading LED colors via BLE…")
            ble.upload_all_colors(gen.color_matrix, gen.depth_matrix, leds_per_screw)
            append("📡 Colors uploaded – lighting LEDs…")
            total = gen.screw_count_x * gen.screw_count_y
            order = gen.get_serpentine_order(reverse_mode)
            for i, (x, y) in enumerate(order):
                if not state["print_running"]:
                    append("⏹️  Cancelled")
                    ble.send_clear()
                    return
                screw_id   = y * gen.screw_count_x + x
                depth_norm = float(gen.depth_matrix[y, x])
                ble.send_screw_done(screw_id, depth_norm)
                append(f"[{i + 1}/{total}] 💡 LED #{screw_id + 1}")
                time.sleep(0.02)
            append("✅ LEDs done!")
            if ble.connected:
                ble.send_print_done()
                append("💾 Image saved to ESP")
            return

        # ── Printer (+ optional LEDs) mode ───────────────────────────────────
        if not printer.connected:
            append("❌ Printer not connected!")
            return

        if use_leds and ble.connected and gen.color_matrix is not None:
            append("📡 Uploading LED colors via BLE…")
            ble.upload_all_colors(gen.color_matrix, gen.depth_matrix, leds_per_screw)
            append("📡 LED colors uploaded")

        append("🖨️  Sending start G-Code…")
        ok = printer.send_lines(gen.generate_start_gcode())
        if not ok:
            append("❌ Start G-Code failed!")
            return

        total = gen.screw_count_x * gen.screw_count_y
        done = 0
        aborted = False

        for y in range(gen.screw_count_y):
            if not state["print_running"]:
                append("⏹️  Print cancelled")
                aborted = True
                break

            x_range = (range(gen.screw_count_x) if y % 2 == 0
                       else range(gen.screw_count_x - 1, -1, -1))

            for x in x_range:
                if not state["print_running"]:
                    aborted = True
                    break

                screw_id   = y * gen.screw_count_x + x
                depth_norm = float(gen.depth_matrix[y, x])
                screw_lines = gen.screw(x, y, reverse_mode)

                if not screw_lines:
                    if use_leds:
                        ble.send_screw_done(screw_id, depth_norm)
                    done += 1
                    continue

                def on_screw_done(sx, sy, _screw_id=screw_id, _depth=depth_norm):
                    if use_leds:
                        ble.send_screw_done(_screw_id, _depth)
                    append(f"   ✓ Screw #{_screw_id + 1} done")

                ok = printer.send_screw(screw_lines, x, y, on_done=on_screw_done)
                if not ok:
                    append(f"❌ Serial error at screw #{screw_id + 1}")
                    state["print_running"] = False
                    aborted = True
                    break

                done += 1
                append(f"[{done}/{total}] Screw #{screw_id + 1} ({x},{y})")

        if aborted:
            if use_leds:
                ble.send_clear()
            append("💡 LEDs cleared")

        append("🏁 Sending end G-Code…")
        printer.send_lines(gen.generate_end_gcode())
        if not aborted:
            append("✅ Print complete!")
            if use_leds and ble.connected:
                ble.send_print_done()
                append("💾 Image saved to ESP")
        else:
            append("⏹️  Stopped.")

    except Exception as exc:
        append(f"❌ Exception: {exc}")
        logger.exception("Print thread error")
        if use_leds:
            ble.send_clear()
    finally:
        state["print_running"] = False


def start_print(leds_per_screw, use_depth_brightness, print_target, led_brightness):
    if state["print_running"]:
        return "⚠️ Already printing!"
    t = threading.Thread(
        target=_run_print,
        args=(False, int(leds_per_screw), use_depth_brightness, print_target, int(led_brightness)),
        daemon=True,
    )
    t.start()
    return "▶ Print started"

def start_reset(leds_per_screw, use_depth_brightness, led_enabled, led_brightness):
    if state["print_running"]:
        return "⚠️ Already running!"
    t = threading.Thread(
        target=_run_print,
        args=(True, int(leds_per_screw), use_depth_brightness, led_enabled, int(led_brightness)),
        daemon=True,
    )
    t.start()
    return "↺ Reset started"

def start_vibration_reset(duration, amplitude, freq):
    if state["print_running"]:
        return "⚠️ Already running!"
    if not printer.connected:
        return "🔴 Printer not connected!"

    def _run():
        state["print_running"] = True
        state["print_log"] = []
        log = state["print_log"]
        def append(msg):
            log.append(msg)
            logger.info(msg)
        try:
            append(f"📳 Vibration Reset: {freq} Hz, {amplitude} mm, {duration} s")
            lines = gen.generate_vibration_reset_gcode(
                duration_s=float(duration),
                amplitude_mm=float(amplitude),
                freq_hz=float(freq),
            )
            ok = printer.send_lines(lines)
            if ok:
                append("✅ Vibration Reset complete!")
                ble.send_clear()
            else:
                append("❌ Serial error during vibration reset")
        except Exception as exc:
            append(f"❌ Exception: {exc}")
            logger.exception("Vibration reset error")
        finally:
            state["print_running"] = False

    threading.Thread(target=_run, daemon=True).start()
    return "📳 Vibration Reset started"

def stop_print():
    state["print_running"] = False
    return "⏹ Stop requested"

def get_log():
    return "\n".join(state["print_log"][-80:])  # Last 80 lines

def get_connection_status():
    s_icon = "🟢" if state["serial_status"] == "connected" else "🔴"
    b_icon = "🟢" if state["ble_status"]    == "connected" else "🔴"
    running = "⏳ Printing…" if state["print_running"] else "Idle"
    return (
        f"{s_icon} Serial: {state['serial_status'].capitalize()}\n"
        f"{b_icon} BLE:    {state['ble_status'].capitalize()}\n"
        f"Printer: {running}"
    )

def export_gcode(reverse_mode, *params):
    if gen.depth_matrix is None:
        return None, "No image loaded."
    apply_params(*params)
    path = os.path.join(OUTPUT_DIR, "reset.gcode" if reverse_mode else "print.gcode")
    gen.generate_gcode(path, reverse_mode)
    return path, f"✓ Exported: {os.path.basename(path)}"

# ── Pixel-art library ─────────────────────────────────────────────────────────

LIBRARY_DIR = os.path.join(OUTPUT_DIR, "library")

def list_library_sizes() -> list:
    if not os.path.exists(LIBRARY_DIR):
        return []
    sizes = [d for d in os.listdir(LIBRARY_DIR)
             if os.path.isdir(os.path.join(LIBRARY_DIR, d)) and 'x' in d]
    return sorted(sizes, key=lambda x: int(x.split('x')[0]))

def _load_preset_names(size: str) -> list:
    if not size:
        return []
    d = os.path.join(LIBRARY_DIR, size)
    if not os.path.exists(d):
        return []
    names = []
    for f in sorted(os.listdir(d)):
        if not f.endswith('.json'):
            continue
        try:
            with open(os.path.join(d, f)) as fp:
                data = json.load(fp)
            names.append(data.get('name', f[:-5]))
        except Exception:
            names.append(f[:-5])
    return names

def list_size_presets(size: str):
    names = _load_preset_names(size)
    return gr.update(choices=names, value=names[0] if names else None)

def load_library_preset(size: str, preset_name: str):
    if not size or not preset_name:
        return "", "No preset selected"
    d = os.path.join(LIBRARY_DIR, size)
    if not os.path.exists(d):
        return "", f"❌ Folder not found: {size}"
    for f in sorted(os.listdir(d)):
        if not f.endswith('.json'):
            continue
        try:
            with open(os.path.join(d, f)) as fp:
                data = json.load(fp)
            if data.get('name') == preset_name:
                return json.dumps(data), f"✓ Loaded: {preset_name} ({size})"
        except Exception:
            continue
    return "", f"❌ Not found: {preset_name}"

def get_library_gallery(size: str):
    """Return list of (PIL thumbnail, caption) for gr.Gallery."""
    if not size:
        return []
    d = os.path.join(LIBRARY_DIR, size)
    if not os.path.exists(d):
        return []
    items = []
    for f in sorted(os.listdir(d)):
        if not f.endswith('.json'):
            continue
        try:
            with open(os.path.join(d, f)) as fp:
                data = json.load(fp)
            w, h = data['width'], data['height']
            small = Image.new('RGB', (w, h))
            for i, rgb in enumerate(data['pixels']):
                small.putpixel((i % w, i // w), tuple(rgb))
            thumb = small.resize((84, 84), Image.NEAREST)
            items.append((thumb, data.get('name', f[:-5])))
        except Exception:
            continue
    return items

def load_and_apply_preset(size: str, preset_name: str):
    """Load preset, process it server-side, return (json_str, preview_path, status)."""
    json_str, msg = load_library_preset(size, preset_name)
    if not json_str:
        return "", None, msg
    try:
        data = json.loads(json_str)
        w, h = data['width'], data['height']
        img = Image.new('RGB', (w, h))
        for i, rgb in enumerate(data['pixels']):
            img.putpixel((i % w, i // w), tuple(rgb))
        gen.process_drawn_image(img)
        preview_path = os.path.join(OUTPUT_DIR, "preview.png")
        gen.generate_preview_image(preview_path)
        return json_str, preview_path, f"✓ {preset_name} ({size}) – ready to print"
    except Exception as exc:
        return json_str, None, f"✓ Loaded {preset_name} (preview error: {exc})"

def on_gallery_select(evt: gr.SelectData, size: str):
    names = _load_preset_names(size)
    if evt.index >= len(names):
        return "", None, f"❌ Index {evt.index} out of range"
    return load_and_apply_preset(size, names[evt.index])

def save_to_library(canvas_data: str, size: str, name: str):
    current = get_library_gallery(size) if size else []
    if not canvas_data or not size or not name or not name.strip():
        return current, "❌ Missing canvas data, size, or name"
    name = name.strip()
    try:
        w, h = [int(x) for x in size.split('x')]
    except Exception:
        return current, f"❌ Invalid size: {size}"
    try:
        _header, payload = canvas_data.split(",", 1)
        img = Image.open(BytesIO(base64.b64decode(payload))).convert("RGB")
        img = img.resize((w, h), Image.NEAREST)
        pixels = [[img.getpixel((x, y))[0], img.getpixel((x, y))[1], img.getpixel((x, y))[2]]
                  for y in range(h) for x in range(w)]
    except Exception as exc:
        return current, f"❌ Error processing canvas: {exc}"
    os.makedirs(os.path.join(LIBRARY_DIR, size), exist_ok=True)
    slug = re.sub(r'[^a-z0-9_]', '', name.lower().replace(' ', '_')) or "preset"
    path = os.path.join(LIBRARY_DIR, size, f"{slug}.json")
    with open(path, 'w') as f:
        json.dump({"name": name, "width": w, "height": h, "pixels": pixels}, f, separators=(',', ':'))
    return get_library_gallery(size), f"✓ Saved: {name} ({size})"

# ── Gradio UI ─────────────────────────────────────────────────────────────────

CSS = """
body { background: #0d0d0f; }
.gr-button { border-radius: 6px !important; }
.status-box textarea { font-family: 'JetBrains Mono', monospace; font-size: 12px; }
.log-box textarea { font-family: 'JetBrains Mono', monospace; font-size: 11px;
                    background: #111 !important; color: #aaffaa !important; }
footer { display: none !important; }

/* ── Drawing canvas (zinc/cyan – matches Gradio theme) ── */
#tac-wrap { display:inline-flex; flex-direction:column; gap:8px; padding:12px;
  background:#18181b; border:1px solid #3f3f46; border-radius:8px; max-width:100%; }
#tac-cv { display:block; width:300px; height:300px; box-sizing:border-box;
  image-rendering:pixelated; image-rendering:crisp-edges; image-rendering:-moz-crisp-edges;
  border:2px solid #3f3f46; cursor:crosshair; touch-action:none; background:white; }
.tac-row { display:flex; align-items:center; gap:8px; }
.tac-btn { padding:4px 12px; font-size:12px; border-radius:4px; border:1px solid #3f3f46;
  cursor:pointer; background:#27272a; color:#d4d4d8; user-select:none; }
.tac-btn.on  { background:#06b6d4; border-color:#06b6d4; color:#fff; }
.tac-btn.er  { background:#dc2626; border-color:#dc2626; color:#fff; }
#tac-cursor  { position:fixed; pointer-events:none; display:none;
  z-index:9999; box-sizing:border-box; }
.tac-sw { width:22px; height:22px; border-radius:3px; cursor:pointer; flex-shrink:0;
  border:2px solid transparent; box-sizing:border-box; }
.tac-sw:hover  { border-color:#a1a1aa; }
.tac-sw.active { border-color:#06b6d4 !important; }
.tac-sw[data-col="#ffff00"] { border-color:#71710e; }
.tac-sw[data-col="#ffffff"] { border-color:#52525b; }
"""

# Canvas JS injected via launch(js=…) — creates a real <script> tag.
# gr.HTML / innerHTML never executes scripts in Gradio 6.
# IIFE format: runs immediately when Gradio adds the tag to the page.
_CANVAS_INIT_JS = """
(function () {
    var _obs;
    function initCanvas() {
        var cv = document.getElementById('tac-cv');
        if (!cv || cv._ti) return;
        var sl = document.getElementById('tac-sl');
        var sv = document.getElementById('tac-sv');
        var cl = document.getElementById('tac-col');
        var pv = document.getElementById('tac-prev');
        var cr = document.getElementById('tac-cursor');
        var bd = document.getElementById('tac-bd');
        var be = document.getElementById('tac-be');
        var bc = document.getElementById('tac-bc');
        var bp = document.getElementById('tac-bp');
        if (!sl || !sv || !cl || !pv || !cr || !bd || !be || !bc || !bp) return;
        cv._ti = true;
        if (_obs) { _obs.disconnect(); _obs = null; }

        var dc  = cv.getContext('2d'), pc = pv.getContext('2d');
        var bmax = Math.max(cv.width, cv.height);
        var mode = 'draw', dn = false;

        // Fill main canvas white
        dc.fillStyle = '#fff'; dc.fillRect(0, 0, cv.width, cv.height);

        // Resize preview to bmax×bmax (1px = 1 screw) then CSS-zoom by integer factor
        // so every brush square aligns exactly to the screw grid.
        var pscale = Math.max(2, Math.floor(56 / bmax));
        pv.width   = bmax;  pv.height  = bmax;
        pv.style.width  = (bmax * pscale) + 'px';
        pv.style.height = (bmax * pscale) + 'px';
        pc.imageSmoothingEnabled = false;

        function updPrev() {
            var sz = +sl.value;
            sv.textContent = sz + ' px';
            pc.fillStyle = '#fff'; pc.fillRect(0, 0, bmax, bmax);
            // Same centering as paint(): offset = floor(sz/2)
            var o = Math.floor((bmax - sz) / 2);
            pc.fillStyle = mode === 'erase' ? '#d1d5db' : cl.value;
            pc.fillRect(o, o, sz, sz);
        }

        function gpos(e) {
            var r  = cv.getBoundingClientRect();
            var kx = cv.width / r.width, ky = cv.height / r.height;
            var ex = e.touches ? e.touches[0].clientX : e.clientX;
            var ey = e.touches ? e.touches[0].clientY : e.clientY;
            return [Math.floor((ex - r.left) * kx), Math.floor((ey - r.top) * ky)];
        }

        function paint(x, y) {
            var sz = +sl.value, o = Math.floor(sz / 2);
            dc.fillStyle = mode === 'erase' ? '#fff' : cl.value;
            dc.fillRect(x - o, y - o, sz, sz);
        }

        function moveCur(e) {
            if (mode === 'pick') { cr.style.display = 'none'; return; }
            var r   = cv.getBoundingClientRect();
            var ppx = r.width / cv.width;          // display px per canvas pixel
            var sz  = +sl.value;
            var ex  = e.touches ? e.touches[0].clientX : e.clientX;
            var ey  = e.touches ? e.touches[0].clientY : e.clientY;
            var ins = ex >= r.left && ex <= r.right && ey >= r.top && ey <= r.bottom;
            if (ins) {
                // Snap to same canvas pixel as gpos()/paint() so cursor aligns exactly
                var cx  = Math.floor((ex - r.left) * (cv.width  / r.width));
                var cy  = Math.floor((ey - r.top)  * (cv.height / r.height));
                var off = Math.floor(sz / 2);
                var dx  = r.left + (cx - off) * ppx;
                var dy  = r.top  + (cy - off) * ppx;
                var ds  = Math.max(ppx, sz * ppx);
                var col = cl.value;
                var cr2 = parseInt(col.slice(1,3),16), cg2 = parseInt(col.slice(3,5),16), cb2 = parseInt(col.slice(5,7),16);
                var bc2 = mode === 'erase' ? 'rgba(220,50,50,0.85)' : 'rgba(0,0,0,0.75)';
                var bg2 = mode === 'erase' ? 'rgba(220,50,50,0.15)' : 'rgba('+cr2+','+cg2+','+cb2+',0.2)';
                cr.style.cssText =
                    'position:fixed;pointer-events:none;z-index:9999;box-sizing:border-box;display:block;' +
                    'width:' + ds + 'px;height:' + ds + 'px;' +
                    'left:' + dx + 'px;top:' + dy + 'px;' +
                    'border:2px solid ' + bc2 + ';background:' + bg2 + ';';
            } else {
                cr.style.display = 'none';
            }
        }

        function pickColor(x, y) {
            var d = dc.getImageData(x, y, 1, 1).data;
            var hex = '#' + [d[0],d[1],d[2]].map(function(v){ return ('0'+v.toString(16)).slice(-2); }).join('');
            cl.value = hex;
            document.querySelectorAll('#tac-wrap .tac-sw').forEach(function(s){ s.classList.remove('active'); });
            updPrev();
            setMode('draw');
        }

        cv.addEventListener('mousedown',  function(e) {
            var p = gpos(e);
            if (mode === 'pick') { pickColor(p[0], p[1]); e.preventDefault(); return; }
            dn = true; paint(p[0], p[1]); e.preventDefault();
        });
        cv.addEventListener('mousemove',  function(e) { moveCur(e); if (dn) { var p = gpos(e); paint(p[0],p[1]); } });
        function syncCanvas() {
            var ta = document.querySelector('#tac-canvas-data textarea');
            if (!ta) return;
            ta.value = cv.toDataURL('image/png');
            ta.dispatchEvent(new Event('input',  {bubbles: true}));
            ta.dispatchEvent(new Event('change', {bubbles: true}));
        }
        cv.addEventListener('mouseup',    function()  { dn = false; syncCanvas(); });
        cv.addEventListener('mouseleave', function()  { dn = false; cr.style.display = 'none'; });
        cv.addEventListener('touchstart', function(e) {
            var p = gpos(e);
            if (mode === 'pick') { pickColor(p[0], p[1]); e.preventDefault(); return; }
            dn = true; paint(p[0], p[1]); e.preventDefault();
        }, {passive:false});
        cv.addEventListener('touchmove',  function(e) { if (dn) { var p = gpos(e); paint(p[0],p[1]); } e.preventDefault(); }, {passive:false});
        cv.addEventListener('touchend',   function()  { dn = false; syncCanvas(); });

        sl.addEventListener('input', updPrev);
        cl.addEventListener('input', updPrev);

        function setMode(m) {
            mode = m;
            bd.className = m === 'draw'  ? 'tac-btn on' : 'tac-btn';
            be.className = m === 'erase' ? 'tac-btn er' : 'tac-btn';
            bp.className = m === 'pick'  ? 'tac-btn on' : 'tac-btn';
            if (m !== 'pick') cr.style.display = 'none';
            updPrev();
        }
        bd.addEventListener('click', function() { setMode('draw');  });
        be.addEventListener('click', function() { setMode('erase'); });
        bp.addEventListener('click', function() { setMode('pick');  });
        bc.addEventListener('click', function() { dc.fillStyle = '#fff'; dc.fillRect(0, 0, cv.width, cv.height); });

        // Colour swatches
        var sws = document.querySelectorAll('#tac-wrap .tac-sw');
        sws.forEach(function(sw) {
            sw.addEventListener('click', function() {
                cl.value = sw.getAttribute('data-col');
                sws.forEach(function(s) { s.classList.remove('active'); });
                sw.classList.add('active');
                setMode('draw');
                updPrev();
            });
        });
        // Deselect swatches when a custom colour is picked
        cl.addEventListener('input', function() {
            sws.forEach(function(s) { s.classList.remove('active'); });
        });

        window.tExport = function() { return cv.toDataURL('image/png'); };
        updPrev();
        console.log('[TacDraw] ready', cv.width + 'x' + cv.height, 'preview scale', pscale);
    }

    // ── Preset loader (polling – Gradio doesn't fire native input/change events) ──
    var _lastLoadVal = '';
    function checkAndApplyPreset() {
        var ld = document.querySelector('#tac-load-data textarea');
        if (!ld || !ld.value || ld.value === _lastLoadVal) return;
        _lastLoadVal = ld.value;
        try {
            var d = JSON.parse(ld.value);
            if (!d.pixels || !d.width || !d.height) return;
            var cv = document.getElementById('tac-cv');
            if (!cv) return;
            cv.width = d.width; cv.height = d.height;
            var dc = cv.getContext('2d');
            var img = dc.createImageData(d.width, d.height);
            for (var i = 0; i < d.pixels.length; i++) {
                var p = d.pixels[i];
                img.data[i*4]=p[0]; img.data[i*4+1]=p[1];
                img.data[i*4+2]=p[2]; img.data[i*4+3]=255;
            }
            dc.putImageData(img, 0, 0);
            var sl = document.getElementById('tac-sl');
            if (sl) { sl.max = Math.max(d.width, d.height); if (+sl.value > +sl.max) sl.value = 1; }
            var pv = document.getElementById('tac-prev');
            if (pv) {
                var ps = Math.max(2, Math.floor(56 / Math.max(d.width, d.height)));
                pv.width = Math.max(d.width, d.height); pv.height = Math.max(d.width, d.height);
                pv.style.width  = (Math.max(d.width, d.height) * ps) + 'px';
                pv.style.height = (Math.max(d.width, d.height) * ps) + 'px';
            }
            console.log('[TacDraw] preset applied', d.width + 'x' + d.height);
        } catch(e) { console.error('[TacDraw] preset error', e); }
    }
    setInterval(checkAndApplyPreset, 120);

    _obs = new MutationObserver(function() { initCanvas(); });
    _obs.observe(document.body, {childList: true, subtree: true});
    initCanvas();
    [80, 250, 600, 1400].forEach(function(t) { setTimeout(initCanvas, t); });
})();
"""


def build_ui(s: dict):
    # ── Drawing canvas HTML (pure markup – no <style>/<script>: Gradio 6 doesn't
    #    execute scripts inserted via innerHTML / {@html}. CSS lives in CSS constant,
    #    JS lives in _canvas_init_js below, injected via demo.load(fn=None, js=…). ──
    _sx = s["screw_count_x"]
    _sy = s["screw_count_y"]
    _bmax = max(_sx, _sy)
    _draw_canvas_html = f"""
<div id="tac-wrap">
  <canvas id="tac-cv" width="{_sx}" height="{_sy}"></canvas>
  <div class="tac-row">
    <span style="color:#a1a1aa;font-size:12px;flex-shrink:0">Size</span>
    <input id="tac-sl" type="range" min="1" max="{_bmax}" value="1" step="1"
      style="flex:1;min-width:60px">
    <span id="tac-sv"
      style="color:#d4d4d8;font-size:12px;min-width:36px;text-align:right">1 px</span>
    <canvas id="tac-prev" width="1" height="1"
      style="border:1px solid #3f3f46;background:white;
             flex-shrink:0;image-rendering:pixelated;image-rendering:crisp-edges"></canvas>
  </div>
  <div class="tac-row" style="flex-wrap:wrap;gap:4px">
    <div class="tac-sw active" data-col="#000000" style="background:#000000" title="Black"></div>
    <div class="tac-sw" data-col="#ff0000" style="background:#ff0000" title="Red"></div>
    <div class="tac-sw" data-col="#ff8000" style="background:#ff8000" title="Orange"></div>
    <div class="tac-sw" data-col="#ffff00" style="background:#ffff00" title="Yellow"></div>
    <div class="tac-sw" data-col="#00ff00" style="background:#00ff00" title="Green"></div>
    <div class="tac-sw" data-col="#00ffff" style="background:#00ffff" title="Cyan"></div>
    <div class="tac-sw" data-col="#0000ff" style="background:#0000ff" title="Blue"></div>
    <div class="tac-sw" data-col="#8000ff" style="background:#8000ff" title="Violet"></div>
    <div class="tac-sw" data-col="#ff00ff" style="background:#ff00ff" title="Magenta"></div>
    <div class="tac-sw" data-col="#ffffff" style="background:#ffffff" title="White"></div>
    <input type="color" id="tac-col" value="#000000" title="Custom color"
      style="width:22px;height:22px;border:2px solid #52525b;border-radius:3px;
             cursor:pointer;padding:0;flex-shrink:0;box-sizing:border-box">
  </div>
  <div class="tac-row">
    <button class="tac-btn on" id="tac-bd">&#9998; Draw</button>
    <button class="tac-btn"    id="tac-be">&#9633; Erase</button>
    <button class="tac-btn"    id="tac-bp">&#9676; Pick</button>
    <button class="tac-btn"    id="tac-bc"
      style="margin-left:auto;border-color:#52525b">&#10005; Clear</button>
  </div>
</div>
<div id="tac-cursor"></div>"""

    # _canvas_init_js lives at module level as _CANVAS_INIT_JS and is passed to
    # demo.launch(js=…) — the only mechanism in Gradio 6 that injects a real <script>.

    with gr.Blocks(
        title="Tactile Image Display",
    ) as demo:

        # ── Header ──────────────────────────────────────────────────────────
        gr.Markdown(
            f"""
# 🖐 Tactile Image Display
**Web Interface** &nbsp;|&nbsp; `http://{LOCAL_IP}:{PORT}`
            """
        )

        with gr.Row():
            status_box = gr.Textbox(
                label="Connection Status",
                value=get_connection_status(),
                lines=3,
                elem_classes=["status-box"],
            )

        # ── Tabs ────────────────────────────────────────────────────────────
        with gr.Tabs():

            # ── 1. Image Upload ──────────────────────────────────────────
            with gr.Tab("📷 Image"):
                upload_img = gr.Image(
                    label="Upload Image",
                    type="filepath",
                    sources=["upload"],
                )
                btn_process_upload = gr.Button("⚙ Process Upload", variant="primary")
                with gr.Row():
                    preview_img_upload = gr.Image(label="Preview", interactive=False, height=320)
                    img_status_upload = gr.Textbox(label="Status", lines=1)

            # ── 2. Draw ──────────────────────────────────────────────────
            with gr.Tab("✏ Draw"):
                gr.HTML(_draw_canvas_html)
                btn_process_draw = gr.Button("⚙ Process Drawing", variant="primary")
                with gr.Row():
                    preview_img_draw = gr.Image(label="Preview", interactive=False, height=320)
                    img_status_draw = gr.Textbox(label="Status", lines=1)

                gr.Markdown("---")
                gr.Markdown("### 📚 Pixel-Art Library")

                _lib_sizes  = list_library_sizes()
                _def_lib_sz = f"{s['screw_count_x']}x{s['screw_count_y']}"
                if _def_lib_sz not in _lib_sizes:
                    _def_lib_sz = _lib_sizes[0] if _lib_sizes else None

                with gr.Row():
                    lib_size_dd = gr.Dropdown(
                        label="Grid Size",
                        choices=_lib_sizes,
                        value=_def_lib_sz,
                        interactive=True,
                        scale=1,
                    )
                    lib_save_name = gr.Textbox(
                        label="Name (to save)",
                        placeholder="My Drawing",
                        scale=2,
                    )
                    btn_lib_save = gr.Button("💾 Save", variant="secondary", scale=1)
                    btn_lib_refresh = gr.Button("🔄 Refresh", variant="secondary", scale=1)

                lib_gallery = gr.Gallery(
                    label="📂 Load Preset – click a thumbnail",
                    value=get_library_gallery(_def_lib_sz) if _def_lib_sz else [],
                    columns=5,
                    height=420,
                    object_fit="contain",
                    allow_preview=False,
                    interactive=False,
                )
                lib_status = gr.Textbox(label="", lines=1)

            # ── 3. Print / Control ───────────────────────────────────────
            with gr.Tab("▶ Print"):
                gr.Markdown("### Print Controls")
                with gr.Row():
                    with gr.Column(scale=1):
                        leds_per_screw_ctrl = gr.Slider(
                            label="LEDs per Screw",
                            minimum=1, maximum=8, step=1,
                            value=s.get("leds_per_screw", 2),
                        )
                        use_depth_bright = gr.Checkbox(
                            label="LED Brightness = Screw Depth",
                            value=s.get("use_depth_brightness", False),
                            info="OFF = always full brightness (recommended)",
                        )
                        print_target_ctrl = gr.Radio(
                            choices=["Printer & LEDs", "Printer only", "LEDs only"],
                            value="Printer & LEDs",
                            label="Print Target",
                        )
                        btn_print = gr.Button("▶ PRINT", variant="primary", size="lg")
                        btn_stop  = gr.Button("⏹ STOP", variant="stop")
                        gr.Markdown("---")
                        gr.Markdown("**Reset (Vibration)**")
                        vib_duration  = gr.Slider(label="Duration (s)",   minimum=1, maximum=30, step=1,   value=5)
                        vib_amplitude = gr.Slider(label="Amplitude (mm)", minimum=0.1, maximum=10, step=0.1, value=0.5)
                        vib_freq      = gr.Slider(label="Frequency (Hz)", minimum=10, maximum=500, step=5, value=250)
                        btn_vib_reset = gr.Button("📳 VIBRATION RESET", variant="secondary")
                        gr.Markdown("---")
                        btn_reset = gr.Button("↺ Screw-by-Screw Reset", variant="secondary")

                    with gr.Column(scale=2):
                        log_box = gr.Textbox(
                            label="Print Log",
                            lines=20,
                            max_lines=20,
                            elem_classes=["log-box"],
                        )
                        btn_refresh_log = gr.Button("🔄 Refresh Log")

                print_status = gr.Textbox(label="", lines=1)

                btn_vib_reset.click(
                    fn=start_vibration_reset,
                    inputs=[vib_duration, vib_amplitude, vib_freq],
                    outputs=[print_status],
                )
                btn_stop.click(fn=stop_print, outputs=[print_status])
                btn_refresh_log.click(fn=get_log, outputs=[log_box])

            # ── 4. Serial Settings ───────────────────────────────────────
            with gr.Tab("🔌 Serial"):
                with gr.Row():
                    serial_port = gr.Textbox(
                        label="Port",
                        value=s.get("serial_port", "/dev/ttyUSB0"),
                    )
                    serial_baud = gr.Dropdown(
                        label="Baudrate",
                        choices=["9600","115200","250000"],
                        value=str(s.get("serial_baudrate", 115200)),
                    )
                with gr.Row():
                    btn_connect_serial = gr.Button("🔌 Connect", variant="primary")
                    btn_disconnect_serial = gr.Button("⛔ Disconnect")
                serial_status_out = gr.Textbox(label="Serial Status", lines=1)

                gr.Markdown("#### Export G-Code (optional, for manual use)")
                with gr.Row():
                    btn_export_print = gr.Button("💾 Export Print G-Code")
                    btn_export_reset = gr.Button("💾 Export Reset G-Code")
                export_file = gr.File(label="Download")
                export_status = gr.Textbox(label="", lines=1)

                btn_connect_serial.click(
                    fn=connect_serial,
                    inputs=[serial_port, serial_baud],
                    outputs=[serial_status_out],
                )
                btn_disconnect_serial.click(fn=disconnect_serial, outputs=[serial_status_out])

            # ── 5. BLE Settings ──────────────────────────────────────────
            with gr.Tab("📡 BLE"):
                ble_name = gr.Textbox(
                    label="ESP32 BLE Device Name",
                    value=s.get("ble_device_name", "TactileLED"),
                    info="Must match DEVICE_NAME in the ESP32 sketch",
                )
                btn_apply_ble = gr.Button("Apply BLE Settings", variant="primary")
                ble_status_out = gr.Textbox(label="BLE Status", lines=1)
                btn_apply_ble.click(
                    fn=apply_ble_settings,
                    inputs=[ble_name],
                    outputs=[ble_status_out],
                )

                gr.Markdown("---")
                gr.Markdown("### 💡 LED Test")
                with gr.Row():
                    led_test_lps = gr.Slider(
                        label="LEDs per Screw (for test)",
                        minimum=1, maximum=8, step=1,
                        value=s.get("leds_per_screw", 2),
                    )
                    btn_led_test = gr.Button("💡 Flash All LEDs", variant="secondary", size="lg")
                led_test_status = gr.Textbox(label="", lines=1)

                gr.Markdown("---")
                gr.Markdown("### ⚫ Turn off LEDs")
                btn_led_off = gr.Button("⚫ Turn off LEDs now", variant="stop")

                gr.Markdown(
                    """
**BLE reconnects automatically.** The background scanner retries every 5 s.

**ESP32 Pin:** GPIO configured in firmware (`LED_PIN`)
- ⚠️ GPIO 1 is shared with UART0 TX on the ESP32.
  If you see glitches during programming, switch to GPIO 4 or GPIO 16.

**Protocol:** 5-byte packets over a single writable BLE characteristic.
                    """
                )

            # ── 6. Printer Parameters ────────────────────────────────────
            with gr.Tab("⚙ Parameters"):
                with gr.Row():
                    sx = gr.Number(label="Screws X", value=s["screw_count_x"], precision=0)
                    sy = gr.Number(label="Screws Y", value=s["screw_count_y"], precision=0)
                    spacing = gr.Number(label="Spacing (mm)", value=s["screw_spacing"], precision=None)
                with gr.Row():
                    ox = gr.Number(label="Start X (mm)", value=s["start_x"], precision=None)
                    oy = gr.Number(label="Start Y (mm)", value=s["start_y"], precision=None)
                with gr.Row():
                    pitch = gr.Number(label="Screw Pitch (mm/rot)", value=s["screw_pitch"], precision=None)
                    maxd  = gr.Number(label="Max Depth (mm)", value=s["max_screw_depth"], precision=None)
                    erot  = gr.Number(label="E per Rotation", value=s["e_per_rotation"], precision=None)
                    inv_rot = gr.Checkbox(label="Invert Rotation", value=s["invert_rotation"])
                with gr.Row():
                    zsafe = gr.Number(label="Safe Z (mm)", value=s["z_safe_height"], precision=None)
                    zscrew = gr.Number(label="Screw Head Z (mm)", value=s["initial_screw_height"], precision=None)
                    zpres  = gr.Number(label="Z Pressure Offset (mm)", value=s["z_pressure_offset"], precision=None)
                with gr.Row():
                    spd_t = gr.Number(label="Travel Speed", value=s["speed_travel"], precision=0)
                    spd_l = gr.Number(label="Lower Speed",  value=s["speed_lower"], precision=0)
                    spd_s = gr.Number(label="Screw Speed",  value=s["speed_screw"], precision=0)
                with gr.Row():
                    crop = gr.Dropdown(
                        label="Crop Mode",
                        choices=["center","stretch","fit"],
                        value=s["crop_mode"],
                    )
                    inv_img = gr.Checkbox(label="Invert Image", value=s["invert_image"])

                gr.Markdown("---")
                gr.Markdown("### 💡 LED Settings")
                with gr.Row():
                    led_enabled_ctrl = gr.Checkbox(
                        label="LEDs enabled",
                        value=s.get("led_enabled", True),
                    )
                    led_brightness_ctrl = gr.Slider(
                        label="LED Brightness (%)",
                        minimum=0, maximum=100, step=1,
                        value=s.get("led_brightness", 50),
                    )

                btn_save = gr.Button("💾 Save Settings", variant="primary")
                save_status = gr.Textbox(label="", lines=1)

                params_inputs = [sx, sy, spacing, ox, oy, pitch, maxd, erot, inv_rot,
                                 zsafe, zscrew, zpres, spd_t, spd_l, spd_s, crop, inv_img]

                # Export buttons (use current params)
                btn_export_print.click(
                    fn=lambda *p: export_gcode(False, *p),
                    inputs=params_inputs,
                    outputs=[export_file, export_status],
                )
                btn_export_reset.click(
                    fn=lambda *p: export_gcode(True, *p),
                    inputs=params_inputs,
                    outputs=[export_file, export_status],
                )

        # ── Save all settings (needs components from all tabs) ───────────────
        all_settings_inputs = (
            params_inputs
            + [serial_port, serial_baud, ble_name, leds_per_screw_ctrl, use_depth_bright,
               led_enabled_ctrl, led_brightness_ctrl]
        )

        def save_all(*vals):
            keys = [
                "screw_count_x","screw_count_y","screw_spacing","start_x","start_y",
                "screw_pitch","max_screw_depth","e_per_rotation","invert_rotation",
                "z_safe_height","initial_screw_height","z_pressure_offset",
                "speed_travel","speed_lower","speed_screw","crop_mode","invert_image",
                "serial_port","serial_baudrate","ble_device_name",
                "leds_per_screw","use_depth_brightness","led_enabled","led_brightness",
            ]
            data = dict(zip(keys, vals))
            apply_params(*vals[:17])  # apply mechanical params to gen immediately
            return save_settings(data)

        btn_save.click(fn=save_all, inputs=all_settings_inputs, outputs=[save_status])

        # Print / Reset (wired here so led_enabled_ctrl and led_brightness_ctrl are in scope)
        btn_print.click(
            fn=start_print,
            inputs=[leds_per_screw_ctrl, use_depth_bright, print_target_ctrl, led_brightness_ctrl],
            outputs=[print_status],
        )
        btn_reset.click(
            fn=start_reset,
            inputs=[leds_per_screw_ctrl, use_depth_bright, led_enabled_ctrl, led_brightness_ctrl],
            outputs=[print_status],
        )
        btn_led_off.click(fn=led_off, outputs=[led_test_status])

        # LED test needs current grid size and brightness from other tabs
        btn_led_test.click(
            fn=test_leds,
            inputs=[led_test_lps, sx, sy, led_enabled_ctrl, led_brightness_ctrl],
            outputs=[led_test_status],
        )

        # ── Load saved settings into UI on every page load ───────────────────
        demo.load(fn=load_all_ui_values, outputs=all_settings_inputs)

        # ── Status auto-refresh ──────────────────────────────────────────────
        # Initial load
        demo.load(fn=get_connection_status, outputs=[status_box])
        demo.load(fn=get_log, outputs=[log_box])
        # Periodic refresh via Timer (Gradio 6+)
        status_timer = gr.Timer(value=2)
        status_timer.tick(fn=get_connection_status, outputs=[status_box])
        log_timer = gr.Timer(value=2)
        log_timer.tick(fn=get_log, outputs=[log_box])

        # ── Image processing wiring ──────────────────────────────────────────
        btn_process_upload.click(
            fn=process_upload,
            inputs=[upload_img] + params_inputs,
            outputs=[preview_img_upload, upload_img, img_status_upload],
        )
        _canvas_slot = gr.Textbox(visible=False, value="", elem_id="tac-canvas-data")
        btn_process_draw.click(
            fn=process_draw_canvas,
            inputs=[_canvas_slot],
            outputs=[preview_img_draw, img_status_draw],
            js="(cur) => { var cv = document.getElementById('tac-cv'); return cv ? [cv.toDataURL('image/png')] : [cur]; }",
        )

        # ── Library wiring ────────────────────────────────────────────────────
        tac_load_slot = gr.Textbox(visible=False, value="", elem_id="tac-load-data")

        lib_size_dd.change(
            fn=get_library_gallery,
            inputs=[lib_size_dd],
            outputs=[lib_gallery],
        )
        lib_gallery.select(
            fn=on_gallery_select,
            inputs=[lib_size_dd],
            outputs=[tac_load_slot, preview_img_draw, img_status_draw],
        )
        btn_lib_save.click(
            fn=save_to_library,
            inputs=[_canvas_slot, lib_size_dd, lib_save_name],
            outputs=[lib_gallery, lib_status],
            js="(cs, sz, nm) => { var cv = document.getElementById('tac-cv'); return cv ? [cv.toDataURL('image/png'), sz, nm] : [cs, sz, nm]; }",
        )
        btn_lib_refresh.click(
            fn=get_library_gallery,
            inputs=[lib_size_dd],
            outputs=[lib_gallery],
        )

    return demo


# ── Entry point ───────────────────────────────────────────────────────────────

if __name__ == "__main__":
    settings = load_settings()

    # Apply saved settings to generator
    gen.set_parameters(
        settings["screw_count_x"], settings["screw_count_y"],
        settings["screw_spacing"],
        settings["start_x"], settings["start_y"],
        settings["screw_pitch"], settings["max_screw_depth"],
        settings["e_per_rotation"], settings["invert_rotation"],
        settings["z_safe_height"], settings["initial_screw_height"],
        settings["z_pressure_offset"],
        settings["speed_travel"], settings["speed_lower"], settings["speed_screw"],
        settings["crop_mode"], settings["invert_image"],
    )

    # Apply saved BLE settings
    ble.device_name = settings.get("ble_device_name", "TactileLED")
    ble.use_depth_brightness = settings.get("use_depth_brightness", False)

    # Start BLE background loop
    ble.start()
    logger.info(f"BLE scanning for '{ble.device_name}'…")

    print(f"\n{'='*50}")
    print(f"  Tactile Image Display")
    print(f"  Web UI:  http://{LOCAL_IP}:{PORT}")
    print(f"{'='*50}\n")

    demo = build_ui(settings)
    demo.launch(
        server_name="0.0.0.0",
        server_port=PORT,
        show_error=True,
        theme=gr.themes.Base(
            primary_hue="cyan",
            neutral_hue="zinc",
            font=[gr.themes.GoogleFont("Space Mono"), "monospace"],
        ),
        css=CSS,
        js=_CANVAS_INIT_JS,
    )
