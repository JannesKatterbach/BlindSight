"""
printer_serial.py – Serial communication with Marlin-based 3D printer.

Protocol:
  - Every G-Code line is terminated with \\n
  - Marlin responds with lines containing "ok" when a command is accepted
  - G0/G1 respond with "ok" immediately (movement is buffered, not yet done)
  - M400 blocks Marlin until all buffered moves finish, THEN responds "ok"
  → We send M400 at the end of each screw block; the M400 "ok" = screw done

Threading:
  - All serial I/O happens on a dedicated background thread
  - send_command() uses an Event to synchronise caller with the reader thread
  - Public methods are safe to call from any thread
"""

import glob
import serial
import threading
import logging
import time
from typing import Callable, Optional

logger = logging.getLogger(__name__)


class PrinterSerial:
    def __init__(self):
        self.port: str = "/dev/ttyUSB0"
        self.baudrate: int = 115200

        self._ser: Optional[serial.Serial] = None
        self._connected: bool = False
        self._lock = threading.Lock()        # protects serial write + _ok_event
        self._ok_event = threading.Event()   # set by reader when "ok" arrives
        self._reader_thread: Optional[threading.Thread] = None
        self._stop_reader = threading.Event()

        # Callbacks – set by UI / controller
        self.on_status_change: Optional[Callable[[str], None]] = None
        self.on_screw_done: Optional[Callable[[int, int], None]] = None
        self._pending_screw: Optional[tuple] = None

    # ── Port detection ───────────────────────────────────────────────────────

    @staticmethod
    def find_port() -> Optional[str]:
        """
        Find the printer port by looking for CH340-based devices (used by
        Anycubic Kobra Max and most Chinese 3D printers).
        Falls back to the first available port if no CH340 is found.
        """
        import subprocess, re

        candidates = sorted(glob.glob('/dev/ttyUSB*') + glob.glob('/dev/ttyACM*'))
        logger.info(f"Available serial ports: {candidates}")

        # Try to identify CH340 (printer) vs CP210x (ESP32 / other devices)
        ch340_ports = []
        for port in candidates:
            try:
                dev = port.replace('/dev/', '')
                result = subprocess.run(
                    ['udevadm', 'info', port],
                    capture_output=True, text=True, timeout=3
                )
                info = result.stdout
                vendor_id = re.search(r'ID_VENDOR_ID=(\w+)', info)
                model_id  = re.search(r'ID_MODEL_ID=(\w+)', info)
                vid = vendor_id.group(1) if vendor_id else ''
                mid = model_id.group(1)  if model_id  else ''
                # CH340: VID=1a86  CP210x (ESP32): VID=10c4
                logger.info(f"  {port} → VID={vid} PID={mid}")
                if vid == '1a86':   # QinHeng CH340 → printer
                    ch340_ports.append(port)
            except Exception as e:
                logger.warning(f"Could not identify {port}: {e}")

        if ch340_ports:
            logger.info(f"Printer (CH340) found on: {ch340_ports[0]}")
            return ch340_ports[0]

        # Fallback: return first port that is NOT the known ESP32 CP210x
        non_esp = [p for p in candidates if p not in ch340_ports]
        if non_esp:
            logger.warning(f"No CH340 found, using fallback: {non_esp[0]}")
            return non_esp[0]

        logger.warning("No serial ports found at all")
        return None

    # ── Connection ───────────────────────────────────────────────────────────

    def connect(self, port: str = None, baudrate: int = None) -> tuple[bool, str]:
        if port:
            self.port = port
        if baudrate:
            self.baudrate = int(baudrate)
        try:
            logger.info(f"Opening serial port {self.port} @ {self.baudrate} baud…")
            self._ser = serial.Serial(
                self.port,
                self.baudrate,
                timeout=1,          # Short timeout during startup drain
                write_timeout=5,
            )

            # ── Drain Marlin startup banner ──────────────────────────────────
            # USB connect causes a hardware reset on most Marlin boards.
            # Read everything until silent for 2 s (max 10 s total).
            logger.info("Draining Marlin startup banner…")
            deadline = time.time() + 10.0
            last_data = time.time()
            banner_lines = []
            while time.time() < deadline:
                raw = self._ser.read(self._ser.in_waiting or 1)
                if raw:
                    last_data = time.time()
                    text = raw.decode('ascii', errors='ignore')
                    for ch in text:
                        if ch == '\n':
                            line = ''.join(banner_lines).strip()
                            if line:
                                logger.info(f"STARTUP >> {line}")
                            banner_lines = []
                        else:
                            banner_lines.append(ch)
                elif time.time() - last_data >= 2.0:
                    break   # 2 s of silence → printer is done booting
                time.sleep(0.05)
            logger.info("Startup drain complete.")

            # Switch to long timeout for actual print moves
            self._ser.timeout = 60

            # ── Start reader thread ──────────────────────────────────────────
            self._connected = True
            self._stop_reader.clear()
            self._reader_thread = threading.Thread(
                target=self._reader_loop, daemon=True, name="serial-reader"
            )
            self._reader_thread.start()

            # ── Probe: confirm printer is responsive ─────────────────────────
            # M110 N0 resets the line counter – Marlin always replies with "ok"
            logger.info("Probing printer with M110 N0…")
            self._ok_event.clear()
            self._ser.write(b'M110 N0\n')
            self._ser.flush()
            ready = self._ok_event.wait(timeout=10.0)
            if ready:
                logger.info("Printer ready (M110 ok received).")
            else:
                logger.warning(
                    "Printer did NOT respond to M110 within 10 s. "
                    "Check baud rate and cable. Continuing anyway."
                )

            self._notify("connected")
            logger.info(f"Serial connected: {self.port} @ {self.baudrate}")
            return True, f"Connected: {self.port}"

        except Exception as exc:
            self._connected = False
            self._notify("disconnected")
            logger.error(f"Serial connect failed: {exc}")
            return False, str(exc)

    def disconnect(self):
        self._stop_reader.set()
        self._connected = False
        if self._ser and self._ser.is_open:
            try:
                self._ser.close()
            except Exception:
                pass
        self._notify("disconnected")
        logger.info("Serial disconnected")

    @property
    def connected(self) -> bool:
        return self._connected

    # ── Reader thread ────────────────────────────────────────────────────────

    def _reader_loop(self):
        """Continuously read lines from the printer and react to 'ok'."""
        logger.info("Serial reader thread started.")
        while not self._stop_reader.is_set():
            try:
                if not self._ser or not self._ser.is_open:
                    break
                raw = self._ser.readline()
                if not raw:
                    continue
                line = raw.decode('ascii', errors='ignore').strip()
                if line:
                    logger.info(f"PRINTER >> {line}")   # log ALL printer output
                if line.startswith('ok') or line == 'ok':
                    logger.info(">>> 'ok' received – unblocking send_command")
                    self._ok_event.set()
            except serial.SerialException as exc:
                logger.error(
                    f"!!! Serial read error – printer DISCONNECTED: {exc}\n"
                    f"    This is why printer.connected will be False on next print attempt."
                )
                self._connected = False
                self._notify("disconnected")
                break
            except Exception as exc:
                logger.warning(f"Reader exception: {exc}")
        logger.warning("!!! Serial reader thread stopped – printer.connected is now False")

    # ── Command sending ──────────────────────────────────────────────────────

    def send_command(self, cmd: str, timeout: float = 120.0) -> bool:
        """
        Send one G-Code command and block until 'ok' is received.
        Returns True on success, False on timeout or error.
        """
        if not self._connected or not self._ser:
            logger.warning(f"send_command called but not connected (cmd={cmd})")
            return False

        line = cmd.strip()
        if not line or line.startswith(';'):
            return True   # Comments / blanks – nothing to send

        with self._lock:
            self._ok_event.clear()
            try:
                self._ser.write((line + '\n').encode('ascii'))
                self._ser.flush()
                logger.info(f"PI >> {line}")
            except Exception as exc:
                logger.error(f"Serial write failed: {exc}")
                self._connected = False
                self._notify("disconnected")
                return False

        # Wait for reader to set the event
        logger.info(f"Waiting for 'ok' (timeout={timeout}s)…")
        got_ok = self._ok_event.wait(timeout=timeout)
        if not got_ok:
            logger.error(
                f"TIMEOUT after {timeout}s waiting for 'ok' after command: {line}\n"
                f"  → Check that the printer is connected and responding.\n"
                f"  → Try: screen {self.port} {self.baudrate}  then press Enter"
            )
        return got_ok

    def send_screw(
        self,
        gcode_lines: list[str],
        screw_x: int,
        screw_y: int,
        on_done: Optional[Callable[[int, int], None]] = None,
    ) -> bool:
        """
        Send all G-Code lines for one screw.
        The last line MUST be 'M400' (added by GCodeGenerator.screw()).
        After the M400 'ok', on_done(screw_x, screw_y) is called.
        Returns True if all commands succeeded.
        """
        m400_lines = [l for l in gcode_lines if l.strip() == 'M400']
        if not m400_lines:
            logger.warning("send_screw: no M400 found – screw completion may not be detected")

        for line in gcode_lines:
            stripped = line.strip()
            if not stripped or stripped.startswith(';'):
                continue

            ok = self.send_command(stripped)
            if not ok:
                return False

            if stripped == 'M400' and on_done:
                on_done(screw_x, screw_y)

        return True

    def send_lines(self, lines: list[str]) -> bool:
        """Send a list of G-Code lines (e.g. start/end blocks)."""
        for line in lines:
            stripped = line.strip()
            if not stripped or stripped.startswith(';'):
                continue
            if not self.send_command(stripped):
                return False
        return True

    # ── Helpers ──────────────────────────────────────────────────────────────

    def _notify(self, status: str):
        if self.on_status_change:
            try:
                self.on_status_change(status)
            except Exception:
                pass
