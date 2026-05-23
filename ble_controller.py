"""
ble_controller.py – BLE communication with the ESP32 LED controller.

Protocol (5-byte packets sent to a writable BLE characteristic):

  CMD_INIT        = 0x01  [CMD, total_screws, leds_per_screw]
                          → ESP32 allocates LED strip, clears all
  CMD_SET_COLOR   = 0x02  [CMD, screw_id, R, G, B]
                          → Pre-load color for a screw (LED stays off)
  CMD_CLEAR       = 0x03  [CMD]
                          → Turn off all LEDs, forget "done" state
  CMD_SCREW_DONE  = 0x04  [CMD, screw_id, brightness]
                          → Light up screw with its pre-loaded color
                            brightness: 0–255 (255 = full)
  CMD_BRIGHTNESS  = 0x05  [CMD, use_depth, default_brightness]
                          → Configure brightness mode:
                            use_depth=1 → caller supplies per-screw brightness
                            use_depth=0 → always use default_brightness

Reconnection:
  A background asyncio loop scans for the configured device name every 5 s
  and reconnects automatically. BLE writes from any thread are forwarded via
  asyncio.run_coroutine_threadsafe to keep everything on one event loop.
"""

import asyncio
import threading
import logging
import time
from typing import Callable, Optional
import numpy as np

logger = logging.getLogger(__name__)

# ── BLE UUIDs (must match ESP32 firmware) ────────────────────────────────────
SERVICE_UUID = "4fafc201-1fb5-459e-8fcc-c5c9c331914b"
CHAR_UUID    = "beb5483e-36e1-4688-b7f5-ea07361b26a8"

# ── Command bytes ─────────────────────────────────────────────────────────────
CMD_INIT       = 0x01
CMD_SET_COLOR  = 0x02
CMD_CLEAR      = 0x03
CMD_SCREW_DONE = 0x04
CMD_BRIGHTNESS = 0x05
CMD_PRINT_DONE = 0x06

try:
    from bleak import BleakClient, BleakScanner
    _BLEAK_OK = True
except ImportError:
    _BLEAK_OK = False
    logger.warning("bleak not installed – BLE disabled.  Run: pip install bleak")


class BLEController:
    def __init__(self):
        self.device_name: str = "TactileLED"
        self._client: Optional["BleakClient"] = None
        self._connected: bool = False
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._thread: Optional[threading.Thread] = None
        self._shutdown = threading.Event()

        # Brightness configuration
        self.use_depth_brightness: bool = False
        self.default_brightness: int = 255

        # Callbacks
        self.on_status_change: Optional[Callable[[str], None]] = None

    # ── Lifecycle ─────────────────────────────────────────────────────────────

    def start(self):
        """Start the BLE background event loop. Call once at application start."""
        if not _BLEAK_OK:
            return
        self._shutdown.clear()
        self._thread = threading.Thread(
            target=self._run_loop, daemon=True, name="ble-loop"
        )
        self._thread.start()

    def stop(self):
        self._shutdown.set()

    def _run_loop(self):
        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)
        self._loop.run_until_complete(self._connection_manager())

    # ── Connection management ─────────────────────────────────────────────────

    async def _connection_manager(self):
        while not self._shutdown.is_set():
            if not self._connected:
                await self._try_connect()
            await asyncio.sleep(5)

    async def _try_connect(self):
        try:
            logger.info(f"BLE: Scanning for '{self.device_name}'…")
            device = await BleakScanner.find_device_by_name(
                self.device_name, timeout=8.0
            )
            if device is None:
                logger.info("BLE: Device not found")
                self._notify("disconnected")
                return

            self._client = BleakClient(
                device, disconnected_callback=self._on_disconnect
            )
            await self._client.connect()
            self._connected = True
            self._notify("connected")
            logger.info(f"BLE: Connected to {self.device_name} ({device.address})")
        except Exception as exc:
            logger.warning(f"BLE connect failed: {exc}")
            self._connected = False
            self._notify("disconnected")

    def _on_disconnect(self, _client):
        self._connected = False
        self._notify("disconnected")
        logger.info("BLE disconnected – will retry in 5 s")

    @property
    def connected(self) -> bool:
        return self._connected

    # ── Low-level write ───────────────────────────────────────────────────────

    def _send(self, data: bytes):
        """Thread-safe BLE write. Silently drops if not connected."""
        if not self._connected or not self._loop:
            return
        asyncio.run_coroutine_threadsafe(self._async_write(data), self._loop)

    async def _async_write(self, data: bytes):
        try:
            await self._client.write_gatt_char(CHAR_UUID, data, response=False)
        except Exception as exc:
            logger.warning(f"BLE write failed: {exc}")
            self._connected = False
            self._notify("disconnected")

    # ── High-level commands ───────────────────────────────────────────────────

    def send_init(self, total_screws: int, leds_per_screw: int, screws_per_row: int = 0):
        """Tell ESP32 the grid size and clear all LEDs."""
        self._send(bytes([CMD_INIT, total_screws & 0xFF, leds_per_screw & 0xFF, screws_per_row & 0xFF]))

    def send_set_color(self, screw_id: int, r: int, g: int, b: int):
        """Pre-load color for a screw without lighting it."""
        self._send(bytes([
            CMD_SET_COLOR,
            screw_id & 0xFF,
            r & 0xFF, g & 0xFF, b & 0xFF,
        ]))

    def send_clear(self):
        """Turn off all LEDs and reset done-state on ESP32."""
        self._send(bytes([CMD_CLEAR]))

    def send_print_done(self):
        """Notify ESP32 that the print is complete → triggers NVS save."""
        self._send(bytes([CMD_PRINT_DONE]))

    def send_screw_done(self, screw_id: int, depth_normalized: float = 1.0):
        """
        Light up screw. brightness derived from depth if use_depth_brightness,
        else uses default_brightness (255).
        """
        if self.use_depth_brightness:
            brightness = max(30, int(depth_normalized * 255))
        else:
            brightness = self.default_brightness
        self._send(bytes([CMD_SCREW_DONE, screw_id & 0xFF, brightness & 0xFF]))

    def send_brightness_config(self):
        """Push brightness mode to ESP32."""
        self._send(bytes([
            CMD_BRIGHTNESS,
            1 if self.use_depth_brightness else 0,
            self.default_brightness & 0xFF,
        ]))

    # ── Bulk operations ───────────────────────────────────────────────────────

    def upload_all_colors(
        self,
        color_matrix: np.ndarray,
        depth_matrix: np.ndarray,
        leds_per_screw: int,
    ):
        """
        Send INIT followed by one SET_COLOR packet per screw.
        Called once after image is loaded and before printing starts.
        color_matrix: uint8 H×W×3
        depth_matrix: float32 H×W
        """
        if not self._connected:
            logger.info("BLE not connected – skipping color upload")
            return

        h, w = depth_matrix.shape
        total = h * w

        self.send_init(total, leds_per_screw, screws_per_row=w)
        time.sleep(0.05)
        self.send_brightness_config()
        time.sleep(0.05)

        for y in range(h):
            for x in range(w):
                screw_id = y * w + x
                r = int(color_matrix[y, x, 0])
                g = int(color_matrix[y, x, 1])
                b = int(color_matrix[y, x, 2])
                self.send_set_color(screw_id, r, g, b)
                time.sleep(0.015)   # Stay within BLE connection interval

        logger.info(f"BLE: Uploaded colors for {total} screws")

    def flash_test(self, total_screws: int, leds_per_screw: int, screws_per_row: int = 0, color=(255, 255, 255), on_time_s: float = 3.0, brightness: int = 128):
        """
        Light up every LED in `color` for `on_time_s` seconds, then clear.

        Two-phase approach:
          Phase 1 – upload all colors (SET_COLOR) and wait for them to arrive.
          Phase 2 – light up all screws (SCREW_DONE).
        This prevents SCREW_DONE from firing before SET_COLOR arrives, which
        would cause the ESP32 to use stale colors from the last image upload.
        """
        if not self._connected:
            logger.info("BLE not connected – skipping LED test")
            return

        bval = brightness & 0xFF
        r, g, b = color

        # ── Phase 1: init + load all colors ──────────────────────────────────
        self.send_init(total_screws, leds_per_screw, screws_per_row=screws_per_row)
        time.sleep(0.15)
        self._send(bytes([CMD_BRIGHTNESS, 0, bval]))
        time.sleep(0.05)

        for screw_id in range(total_screws):
            self.send_set_color(screw_id, r, g, b)
            time.sleep(0.015)

        # Wait for all SET_COLOR packets to be received and processed
        time.sleep(max(0.3, total_screws * 0.005))

        # ── Phase 2: light up all screws ──────────────────────────────────────
        for screw_id in range(total_screws):
            self._send(bytes([CMD_SCREW_DONE, screw_id & 0xFF, bval]))
            time.sleep(0.015)

        # Hold then clear
        time.sleep(on_time_s)
        self.send_clear()
        logger.info("BLE LED test complete")

    # ── Helper ────────────────────────────────────────────────────────────────

    def _notify(self, status: str):
        if self.on_status_change:
            try:
                self.on_status_change(status)
            except Exception:
                pass
