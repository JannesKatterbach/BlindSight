"""
ui_app.py – Tactile Image Display Web Interface
Runs on Raspberry Pi, accessible from local network.
"""

import gradio as gr
import numpy as np
import os
import json
import socket
import threading
import logging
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

def process_draw(drawn_img, *params):
    if drawn_img is None:
        return None, "No drawing."
    apply_params(*params)
    try:
        gen.process_drawn_image(drawn_img)
        preview_path = os.path.join(OUTPUT_DIR, "preview.png")
        gen.generate_preview_image(preview_path)
        return preview_path, f"✓ Drawing processed – {gen.screw_count_x}×{gen.screw_count_y} screws"
    except Exception as exc:
        return None, f"Error: {exc}"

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

def test_leds(leds_per_screw, screw_count_x, screw_count_y):
    if not ble.connected:
        return "🔴 BLE not connected"
    w = int(screw_count_x)
    h = int(screw_count_y)
    total = w * h
    threading.Thread(
        target=ble.flash_test,
        args=(total, int(leds_per_screw), w),
        daemon=True,
    ).start()
    return f"💡 Flashing {w}×{h} = {total} screws × {int(leds_per_screw)} LEDs…"

# ── Print / Reset ─────────────────────────────────────────────────────────────

def _run_print(reverse_mode: bool, leds_per_screw: int, use_depth_brightness: bool):
    """Background thread: send G-Code and trigger LEDs screw-by-screw."""
    state["print_running"] = True
    state["print_log"] = []
    log = state["print_log"]

    def append(msg):
        log.append(msg)
        logger.info(msg)

    try:
        logger.info(f"[PRINT START] printer.connected={printer.connected}  "
                    f"serial_status={state['serial_status']}  "
                    f"depth_matrix={'loaded' if gen.depth_matrix is not None else 'None'}")

        if gen.depth_matrix is None:
            append("❌ No image loaded!")
            return

        if not printer.connected:
            append("❌ Printer not connected!")
            logger.error(
                "printer.connected is False at print start. "
                "Check terminal above for Serial read error or disconnect event."
            )
            return

        # BLE: configure and upload colors before printing
        ble.use_depth_brightness = use_depth_brightness
        ble.default_brightness = 25   # 10% – temporary cap while tuning
        state["leds_per_screw"] = leds_per_screw

        if ble.connected and gen.color_matrix is not None:
            append("📡 Uploading LED colors via BLE…")
            ble.upload_all_colors(gen.color_matrix, gen.depth_matrix, leds_per_screw)
            append("📡 LED colors uploaded")

        # Send start G-Code
        append("🖨️  Sending start G-Code…")
        ok = printer.send_lines(gen.generate_start_gcode())
        if not ok:
            append("❌ Start G-Code failed!")
            return

        # Process all screws in serpentine order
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

                screw_id  = y * gen.screw_count_x + x
                depth_norm = float(gen.depth_matrix[y, x])
                screw_lines = gen.screw(x, y, reverse_mode)

                if not screw_lines:
                    # Screw has near-zero depth – skip movement but still light LED
                    ble.send_screw_done(screw_id, depth_norm)
                    done += 1
                    continue

                def on_screw_done(sx, sy, _screw_id=screw_id, _depth=depth_norm):
                    ble.send_screw_done(_screw_id, _depth)
                    append(f"   ✓ Screw #{_screw_id + 1} done  →  LED on")

                ok = printer.send_screw(
                    screw_lines, x, y, on_done=on_screw_done
                )
                if not ok:
                    append(f"❌ Serial error at screw #{screw_id + 1}")
                    state["print_running"] = False
                    aborted = True
                    break

                done += 1
                append(f"[{done}/{total}] Screw #{screw_id + 1} ({x},{y})")

        if aborted:
            ble.send_clear()
            append("💡 LEDs cleared")

        # Send end G-Code
        append("🏁 Sending end G-Code…")
        printer.send_lines(gen.generate_end_gcode())
        if not aborted:
            append("✅ Print complete!")
        else:
            append("⏹️  Stopped.")

    except Exception as exc:
        append(f"❌ Exception: {exc}")
        logger.exception("Print thread error")
        ble.send_clear()
    finally:
        state["print_running"] = False


def start_print(leds_per_screw, use_depth_brightness):
    if state["print_running"]:
        return "⚠️ Already printing!"
    t = threading.Thread(
        target=_run_print,
        args=(False, int(leds_per_screw), use_depth_brightness),
        daemon=True,
    )
    t.start()
    return "▶ Print started"

def start_reset(leds_per_screw, use_depth_brightness):
    if state["print_running"]:
        return "⚠️ Already running!"
    t = threading.Thread(
        target=_run_print,
        args=(True, int(leds_per_screw), use_depth_brightness),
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

# ── Gradio UI ─────────────────────────────────────────────────────────────────

CSS = """
body { background: #0d0d0f; }
.gr-button { border-radius: 6px !important; }
.status-box textarea { font-family: 'JetBrains Mono', monospace; font-size: 12px; }
.log-box textarea { font-family: 'JetBrains Mono', monospace; font-size: 11px;
                    background: #111 !important; color: #aaffaa !important; }
footer { display: none !important; }
"""

def build_ui(s: dict):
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

            # ── 1. Image Input ───────────────────────────────────────────
            with gr.Tab("📷 Image"):
                with gr.Row():
                    with gr.Column():
                        upload_img = gr.Image(
                            label="Upload Image",
                            type="filepath",
                            sources=["upload"],
                        )
                        btn_process_upload = gr.Button("⚙ Process Upload", variant="primary")
                    with gr.Column():
                        canvas_w = s["screw_count_x"] * 4
                        canvas_h = s["screw_count_y"] * 4
                        draw_img = gr.ImageEditor(
                            label=f"Draw ({s['screw_count_x']}×{s['screw_count_y']} screws, 4px/screw)",
                            type="numpy",
                            canvas_size=(canvas_w, canvas_h),
                        )
                        btn_process_draw = gr.Button("⚙ Process Drawing", variant="primary")

                with gr.Row():
                    preview_img = gr.Image(label="Depth Preview", interactive=False)
                    img_status = gr.Textbox(label="Status", lines=1)

            # ── 2. Print / Control ───────────────────────────────────────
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
                        gr.Markdown("---")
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

                btn_print.click(
                    fn=start_print,
                    inputs=[leds_per_screw_ctrl, use_depth_bright],
                    outputs=[print_status],
                )
                btn_vib_reset.click(
                    fn=start_vibration_reset,
                    inputs=[vib_duration, vib_amplitude, vib_freq],
                    outputs=[print_status],
                )
                btn_reset.click(
                    fn=start_reset,
                    inputs=[leds_per_screw_ctrl, use_depth_bright],
                    outputs=[print_status],
                )
                btn_stop.click(fn=stop_print, outputs=[print_status])
                btn_refresh_log.click(fn=get_log, outputs=[log_box])

            # ── 3. Serial Settings ───────────────────────────────────────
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

            # ── 4. BLE Settings ──────────────────────────────────────────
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

                gr.Markdown(
                    """
**BLE reconnects automatically.** The background scanner retries every 5 s.

**ESP32 Pin:** GPIO configured in firmware (`LED_PIN`)
- ⚠️ GPIO 1 is shared with UART0 TX on the ESP32.
  If you see glitches during programming, switch to GPIO 4 or GPIO 16.

**Protocol:** 5-byte packets over a single writable BLE characteristic.
                    """
                )

            # ── 5. Printer Parameters ────────────────────────────────────
            with gr.Tab("⚙ Parameters"):
                with gr.Row():
                    sx = gr.Number(label="Screws X", value=s["screw_count_x"])
                    sy = gr.Number(label="Screws Y", value=s["screw_count_y"])
                    spacing = gr.Number(label="Spacing (mm)", value=s["screw_spacing"])
                with gr.Row():
                    ox = gr.Number(label="Start X (mm)", value=s["start_x"])
                    oy = gr.Number(label="Start Y (mm)", value=s["start_y"])
                with gr.Row():
                    pitch = gr.Number(label="Screw Pitch (mm/rot)", value=s["screw_pitch"])
                    maxd  = gr.Number(label="Max Depth (mm)", value=s["max_screw_depth"])
                    erot  = gr.Number(label="E per Rotation", value=s["e_per_rotation"])
                    inv_rot = gr.Checkbox(label="Invert Rotation", value=s["invert_rotation"])
                with gr.Row():
                    zsafe = gr.Number(label="Safe Z (mm)", value=s["z_safe_height"])
                    zscrew = gr.Number(label="Screw Head Z (mm)", value=s["initial_screw_height"])
                    zpres  = gr.Number(label="Z Pressure Offset (mm)", value=s["z_pressure_offset"])
                with gr.Row():
                    spd_t = gr.Number(label="Travel Speed", value=s["speed_travel"])
                    spd_l = gr.Number(label="Lower Speed",  value=s["speed_lower"])
                    spd_s = gr.Number(label="Screw Speed",  value=s["speed_screw"])
                with gr.Row():
                    crop = gr.Dropdown(
                        label="Crop Mode",
                        choices=["center","stretch","fit"],
                        value=s["crop_mode"],
                    )
                    inv_img = gr.Checkbox(label="Invert Image", value=s["invert_image"])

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
            + [serial_port, serial_baud, ble_name, leds_per_screw_ctrl, use_depth_bright]
        )

        def save_all(*vals):
            keys = [
                "screw_count_x","screw_count_y","screw_spacing","start_x","start_y",
                "screw_pitch","max_screw_depth","e_per_rotation","invert_rotation",
                "z_safe_height","initial_screw_height","z_pressure_offset",
                "speed_travel","speed_lower","speed_screw","crop_mode","invert_image",
                "serial_port","serial_baudrate","ble_device_name",
                "leds_per_screw","use_depth_brightness",
            ]
            data = dict(zip(keys, vals))
            return save_settings(data)

        btn_save.click(fn=save_all, inputs=all_settings_inputs, outputs=[save_status])

        # LED test needs current grid size from Parameters tab
        btn_led_test.click(
            fn=test_leds,
            inputs=[led_test_lps, sx, sy],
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
            outputs=[preview_img, upload_img, img_status],
        )
        btn_process_draw.click(
            fn=process_draw,
            inputs=[draw_img] + params_inputs,
            outputs=[preview_img, img_status],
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
    )
