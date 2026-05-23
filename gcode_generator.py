"""
G-Code Generator for Tactile Image Display
Generates G-Code for screw relief printing + stores RGB color per screw for LEDs
"""
import numpy as np
from PIL import Image


class GCodeGenerator:
    def __init__(self):
        # Screw grid
        self.screw_count_x = 7
        self.screw_count_y = 7

        # Position on bed
        self.screw_spacing = 18.0
        self.start_x = 294.0
        self.start_y = 265.0

        # Screw mechanics
        self.screw_pitch = 5.0
        self.max_screw_depth = 20.0

        # Motor configuration
        self.e_per_rotation = 7.54
        self.invert_rotation = True

        # Z heights
        self.z_safe_height = 80.0
        self.initial_screw_height = 33.0
        self.z_pressure_offset = 3.0

        # Speeds
        self.speed_travel = 5300
        self.speed_lower = 2500
        self.speed_screw = 800

        # Image processing
        self.crop_mode = "center"
        self.invert_image = True

        # Data
        self.depth_matrix = None       # float32 H×W, values 0.0–1.0
        self.color_matrix = None       # uint8  H×W×3, RGB values 0–255

    def set_parameters(self, screw_count_x, screw_count_y, screw_spacing, start_x, start_y,
                       screw_pitch, max_screw_depth, e_per_rotation, invert_rotation,
                       z_safe_height, initial_screw_height, z_pressure_offset,
                       speed_travel, speed_lower, speed_screw, crop_mode, invert_image):
        self.screw_count_x = int(screw_count_x)
        self.screw_count_y = int(screw_count_y)
        self.screw_spacing = float(screw_spacing)
        self.start_x = float(start_x)
        self.start_y = float(start_y)
        self.screw_pitch = float(screw_pitch)
        self.max_screw_depth = float(max_screw_depth)
        self.e_per_rotation = float(e_per_rotation)
        self.invert_rotation = bool(invert_rotation)
        self.z_safe_height = float(z_safe_height)
        self.initial_screw_height = float(initial_screw_height)
        self.z_pressure_offset = float(z_pressure_offset)
        self.speed_travel = int(speed_travel)
        self.speed_lower = int(speed_lower)
        self.speed_screw = int(speed_screw)
        self.crop_mode = str(crop_mode)
        self.invert_image = bool(invert_image)

    def load_and_process_image(self, image_path):
        """Load image, extract RGB color matrix and grayscale depth matrix."""
        img_rgb = Image.open(image_path).convert('RGB')

        # Crop to target size
        if self.crop_mode == "center":
            img_rgb = self._crop_center(img_rgb)
        elif self.crop_mode == "stretch":
            img_rgb = self._crop_stretch(img_rgb)
        elif self.crop_mode == "fit":
            img_rgb = self._crop_fit(img_rgb)

        # Original colors for LEDs – always unmodified
        self.color_matrix = np.array(img_rgb, dtype=np.uint8)

        # Grayscale → depth: black = screw turns, white = skip
        img_gray = img_rgb.convert('L')
        img_array = np.array(img_gray, dtype=np.float32) / 255.0

        if self.invert_image:
            img_array = 1.0 - img_array

        self.depth_matrix = img_array

    def process_drawn_image(self, drawn_image):
        """Process drawn image from Gradio editor."""
        if isinstance(drawn_image, dict):
            img_data = drawn_image.get('composite')
            if img_data is None:
                img_data = drawn_image.get('background')
            if img_data is None:
                raise ValueError("No image data in drawn image dict")
            img = Image.fromarray(img_data.astype('uint8'))
        elif isinstance(drawn_image, np.ndarray):
            img = Image.fromarray(drawn_image.astype('uint8'))
        else:
            img = drawn_image

        # Resize to screw grid (1 pixel = 1 screw); LANCZOS averages blocks properly
        img = img.resize((self.screw_count_x, self.screw_count_y), Image.LANCZOS)

        img_rgb = img.convert('RGB')

        self.color_matrix = np.array(img_rgb, dtype=np.uint8)

        img_gray = img.convert('L')
        img_array = np.array(img_gray, dtype=np.float32) / 255.0

        if self.invert_image:
            img_array = 1.0 - img_array

        self.depth_matrix = img_array

    # ── Crop helpers ─────────────────────────────────────────────────────────

    def _crop_center(self, img):
        w, h = img.size
        tw, th = self.screw_count_x, self.screw_count_y
        if (w / h) > (tw / th):
            nw = int(h * tw / th)
            left = (w - nw) // 2
            img = img.crop((left, 0, left + nw, h))
        else:
            nh = int(w * th / tw)
            top = (h - nh) // 2
            img = img.crop((0, top, w, top + nh))
        return img.resize((tw, th), Image.LANCZOS)

    def _crop_stretch(self, img):
        return img.resize((self.screw_count_x, self.screw_count_y), Image.LANCZOS)

    def _crop_fit(self, img):
        w, h = img.size
        tw, th = self.screw_count_x, self.screw_count_y
        if (w / h) > (tw / th):
            nw, nh = tw, int(tw * h / w)
        else:
            nw, nh = int(th * w / h), th
        img = img.resize((nw, nh), Image.LANCZOS)
        result = Image.new('RGB', (tw, th), (0, 0, 0))
        result.paste(img, ((tw - nw) // 2, (th - nh) // 2))
        return result

    # ── G-Code generation ────────────────────────────────────────────────────

    def generate_start_gcode(self):
        lines = [
            "; ============================================",
            "; Tactile Image Display G-Code",
            "; ============================================",
            f"; Screw Grid: {self.screw_count_x} x {self.screw_count_y}",
            f"; Initial Screw Height: {self.initial_screw_height} mm",
            f"; Start Position: X{self.start_x} Y{self.start_y}",
            "; ============================================",
            "",
            "; Initialization",
            "M302 S0",   # Allow cold extrusion
            "G90",       # Absolute positioning
            "M83",       # Relative extruder
            "G28",       # Home all
            f"G0 Z{self.z_safe_height} F{self.speed_lower}",
            "",
            "; Processing screws",
            "",
        ]
        return lines

    def generate_end_gcode(self):
        return [
            "; Finish",
            f"G0 Z{self.z_safe_height}",
            "G28 X Y",
            "M84",
        ]

    def generate_vibration_reset_gcode(self, duration_s=5, amplitude_mm=2.0, freq_hz=50):
        """
        Vibrate the Y-axis (bed) at ~freq_hz for duration_s seconds.
        Screws unscrew themselves via gravity + vibration.

        Speed per half-move: amplitude_mm / (1 / (2*freq_hz)) = amplitude * 2 * freq_hz mm/s
        e.g. 2mm * 2 * 50Hz = 200 mm/s = 12000 mm/min
        """
        lines = [
            "; ============================================",
            "; Vibration Reset",
            f"; {freq_hz} Hz, amplitude {amplitude_mm} mm, {duration_s} s",
            "; ============================================",
            "M302 S0",
            "G90",
            f"G0 Z{self.z_safe_height} F{self.speed_lower}",
            "G28 X Y",
        ]

        # Park head at center of screw grid, safely above
        center_x = self.start_x + (self.screw_count_x - 1) * self.screw_spacing / 2
        center_y = self.start_y + (self.screw_count_y - 1) * self.screw_spacing / 2
        lines.append(f"G0 X{round(center_x, 1)} Y{round(center_y, 1)} F{self.speed_travel}")

        # Speed: amplitude_mm in half a cycle
        # half_period = 1 / (2 * freq_hz)  seconds
        # speed = amplitude_mm / half_period  mm/s  → * 60 for mm/min
        speed_mmmin = int(amplitude_mm * 2 * freq_hz * 60)
        speed_mmmin = max(1000, min(speed_mmmin, 20000))

        y_lo = round(center_y - amplitude_mm / 2, 2)
        y_hi = round(center_y + amplitude_mm / 2, 2)

        n_cycles = int(duration_s * freq_hz)
        lines.append(f"; {n_cycles} cycles at {speed_mmmin} mm/min")
        for _ in range(n_cycles):
            lines.append(f"G0 Y{y_lo} F{speed_mmmin}")
            lines.append(f"G0 Y{y_hi} F{speed_mmmin}")

        lines += [
            f"G0 Y{round(center_y, 2)} F{self.speed_travel}",
            f"G0 Z{self.z_safe_height}",
            "G28 X Y",
            "M84",
        ]
        return lines

    def screw(self, x, y, reverse_mode):
        """
        Generate G-Code lines for one screw.
        Appends M400 as the LAST command – the 'ok' response from M400
        signals that the screw is physically finished (used for LED trigger).
        """
        lines = []
        depth_normalized = float(self.depth_matrix[y, x])

        screw_x = self.start_x + x * self.screw_spacing
        screw_y = self.start_y + y * self.screw_spacing
        grid_num = y * self.screw_count_x + x + 1

        if reverse_mode:
            target_frac = 0.10
            if depth_normalized <= target_frac:
                return lines

            reverse_frac = depth_normalized - target_frac
            reverse_mm = reverse_frac * self.max_screw_depth
            rotations = reverse_mm / self.screw_pitch
            e_value = rotations * self.e_per_rotation
            e_value = abs(e_value) if self.invert_rotation else -abs(e_value)

            current_depth_mm = depth_normalized * self.max_screw_depth
            z_contact = self.initial_screw_height - current_depth_mm
            z_pressure = z_contact - self.z_pressure_offset
            z_end = self.initial_screw_height - (target_frac * self.max_screw_depth)

            lines.append(f"; RESET Screw #{grid_num} - Grid[{y},{x}]")
            lines.append(f"G0 X{round(screw_x,2)} Y{round(screw_y,2)} F{self.speed_travel}")
            lines.append(f"G0 Z{round(z_contact,2)} F{self.speed_lower}")
            if self.z_pressure_offset > 0:
                lines.append(f"G1 Z{round(z_pressure,2)} F{self.speed_lower}")
            lines.append(f"G1 Z{round(z_end,2)} E{round(e_value,4)} F{self.speed_screw}")
            lines.append(f"G0 Z{self.z_safe_height} F{self.speed_lower}")
        else:
            if depth_normalized < 0.01:
                return lines

            target_depth = depth_normalized * self.max_screw_depth
            rotations = target_depth / self.screw_pitch
            e_value = rotations * self.e_per_rotation
            if self.invert_rotation:
                e_value = -e_value

            z_start = self.initial_screw_height
            z_pressure = z_start - self.z_pressure_offset
            z_end = z_start - target_depth

            lines.append(f"; Screw #{grid_num} - Grid[{y},{x}]")
            lines.append(f"G0 X{round(screw_x,2)} Y{round(screw_y,2)} F{self.speed_travel}")
            lines.append(f"G0 Z{round(z_start,2)} F{self.speed_lower}")
            if self.z_pressure_offset > 0:
                lines.append(f"G1 Z{round(z_pressure,2)} F{self.speed_lower}")
            lines.append(f"G1 Z{round(z_end,2)} E{round(e_value,4)} F{self.speed_screw}")
            lines.append(f"G0 Z{self.z_safe_height} F{self.speed_lower}")

        # M400 is the synchronisation point: Marlin sends 'ok' only after all
        # buffered moves are physically done. The serial layer uses this 'ok'
        # as the trigger to light up the LED for this screw.
        lines.append("M400")
        lines.append("")

        return lines

    def generate_gcode(self, output_path, reverse_mode):
        """Generate complete G-Code file (used for export / preview)."""
        all_lines = self.generate_start_gcode()
        count = 0
        for y in range(self.screw_count_y):
            x_range = range(self.screw_count_x) if y % 2 == 0 else range(self.screw_count_x - 1, -1, -1)
            for x in x_range:
                screw_lines = self.screw(x, y, reverse_mode)
                if screw_lines:
                    count += 1
                    all_lines.extend(screw_lines)

        all_lines.append(f"; Total screws processed: {count}")
        all_lines.extend(self.generate_end_gcode())
        all_lines.append("")

        with open(output_path, 'w') as f:
            f.write('\n'.join(all_lines) + '\n')

        return output_path

    def get_serpentine_order(self, reverse_mode=False):
        """Return list of (x, y) tuples in serpentine print order."""
        order = []
        for y in range(self.screw_count_y):
            x_range = range(self.screw_count_x) if y % 2 == 0 else range(self.screw_count_x - 1, -1, -1)
            for x in x_range:
                order.append((x, y))
        return order

    def generate_preview_image(self, output_path):
        img_array = (self.depth_matrix * 255.0).astype(np.uint8)
        img = Image.fromarray(img_array, mode='L')
        # Upscale so each screw pixel fills ~300px / screw_count display pixels.
        scale = max(1, 300 // max(self.screw_count_x, self.screw_count_y))
        img = img.resize(
            (img.width * scale, img.height * scale),
            Image.NEAREST,  # nearest-neighbour → crisp squares, no blur
        )
        img.save(output_path)
        return output_path


if __name__ == "__main__":
    print("Use ui_app.py for the web interface.")
