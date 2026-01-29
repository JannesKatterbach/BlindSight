"""
G-Code Generator für taktiles Bild-Display
===========================================

Dieses Modul wandelt Bilder in G-Code um, der einen 3D-Drucker steuert,
um Schrauben in unterschiedliche Tiefen zu drehen und so ein fühlbares Bild zu erzeugen.

Hauptfunktionen:
- Bildverarbeitung (Cropping, Skalierung, Graustufen)
- G-Code Generierung für Schrauben-Matrix
"""

import os
import numpy as np
from PIL import Image
from typing import Tuple, Optional
from enum import Enum


class CropMode(Enum):
    """Definiert die verschiedenen Cropping-Modi für Bilder"""
    CENTER = "center"      # Zentriert beschneiden
    STRETCH = "stretch"    # Strecken ohne Beschneiden
    FIT = "fit"           # Einpassen mit schwarzen Balken


class ImageProcessor:
    """
    Verarbeitet Bilder für die Schrauben-Matrix.
    
    Hauptaufgaben:
    1. Bild laden und croppen
    2. Auf Schrauben-Raster skalieren
    3. In Graustufen umwandeln
    4. Intensitätswerte normalisieren (0.0 bis 1.0)
    """
    
    @staticmethod
    def load_and_process_image(
        image_path: str,
        grid_width: int,
        grid_height: int,
        crop_mode: CropMode = CropMode.CENTER,
        invert: bool = True
    ) -> Tuple[np.ndarray, Image.Image]:
        """
        Lädt und verarbeitet ein Bild für die Schrauben-Matrix.
        
        Args:
            image_path: Pfad zum Eingabebild
            grid_width: Anzahl Schrauben in X-Richtung
            grid_height: Anzahl Schrauben in Y-Richtung
            crop_mode: Wie soll das Bild angepasst werden?
            invert: True = Schwarz wird tief (Standard)
            
        Returns:
            Tuple aus:
            - numpy array (grid_height x grid_width) mit Werten 0.0-1.0
            - PIL Image (verarbeitetes Schwarz-Weiß-Bild zur Vorschau)
        """
        if not os.path.exists(image_path):
            raise FileNotFoundError(f"Bild nicht gefunden: {image_path}")
        
        # Bild laden
        img = Image.open(image_path)
        
        # Aspect Ratio anpassen basierend auf Crop-Mode
        img = ImageProcessor._apply_crop_mode(img, grid_width, grid_height, crop_mode)
        
        # In Graustufen konvertieren
        img_gray = img.convert("L")
        
        # Auf exakte Schrauben-Anzahl skalieren
        # LANCZOS für beste Qualität beim Verkleinern
        img_resized = img_gray.resize((grid_width, grid_height), Image.Resampling.LANCZOS)
        
        # In numpy array umwandeln (0-255 -> 0.0-1.0)
        data = np.asarray(img_resized, dtype=np.float32) / 255.0
        
        # Invertieren falls gewünscht (Schwarz = tief)
        if invert:
            data = 1.0 - data
        
        return data, img_resized
    
    @staticmethod
    def _apply_crop_mode(
        img: Image.Image,
        target_width: int,
        target_height: int,
        mode: CropMode
    ) -> Image.Image:
        """
        Wendet den gewählten Crop-Modus auf das Bild an.
        
        Args:
            img: Eingabebild
            target_width: Ziel-Breite in Pixeln (Schrauben)
            target_height: Ziel-Höhe in Pixeln (Schrauben)
            mode: Crop-Modus
            
        Returns:
            Angepasstes Bild
        """
        if mode == CropMode.STRETCH:
            # Einfach strecken - keine Änderung nötig
            return img
        
        elif mode == CropMode.CENTER:
            # Zentriert beschneiden auf Ziel-Aspect-Ratio
            img_width, img_height = img.size
            target_ratio = target_width / target_height
            img_ratio = img_width / img_height
            
            if img_ratio > target_ratio:
                # Bild ist zu breit -> links/rechts abschneiden
                new_width = int(img_height * target_ratio)
                left = (img_width - new_width) // 2
                img = img.crop((left, 0, left + new_width, img_height))
            else:
                # Bild ist zu hoch -> oben/unten abschneiden
                new_height = int(img_width / target_ratio)
                top = (img_height - new_height) // 2
                img = img.crop((0, top, img_width, top + new_height))
            
            return img
        
        elif mode == CropMode.FIT:
            # Einpassen mit schwarzen Balken
            img_width, img_height = img.size
            target_ratio = target_width / target_height
            img_ratio = img_width / img_height
            
            # Neues Bild mit schwarzem Hintergrund
            if img_ratio > target_ratio:
                # Horizontale Balken oben/unten
                new_height = int(img_width / target_ratio)
                new_img = Image.new('RGB', (img_width, new_height), (0, 0, 0))
                offset = (new_height - img_height) // 2
                new_img.paste(img, (0, offset))
            else:
                # Vertikale Balken links/rechts
                new_width = int(img_height * target_ratio)
                new_img = Image.new('RGB', (new_width, img_height), (0, 0, 0))
                offset = (new_width - img_width) // 2
                new_img.paste(img, (offset, 0))
            
            return new_img
        
        return img
    
    @staticmethod
    def save_preview_image(img: Image.Image, output_path: str):
        """
        Speichert das verarbeitete Schwarz-Weiß-Bild als Vorschau.
        
        Args:
            img: PIL Image zum Speichern
            output_path: Zielpfad
        """
        img.save(output_path)


class GCodeGenerator:
    """
    Generiert G-Code für die Schrauben-Matrix.
    
    Der G-Code steuert einen modifizierten 3D-Drucker:
    - X/Y-Achsen: Positionierung über dem Schraubenfeld
    - Z-Achse: Runterfahren auf Schraube (Pitch-basiert)
    - Extruder: Dreht die Schraube
    """
    
    def __init__(self, config: dict):
        """
        Initialisiert den Generator mit Konfiguration.
        
        Args:
            config: Dictionary mit allen Einstellungen (siehe generate_gcode)
        """
        self.config = config
    
    def generate_gcode(self, intensity_grid: np.ndarray) -> str:
        """
        Generiert den kompletten G-Code aus dem Intensitäts-Raster.
        
        Args:
            intensity_grid: 2D numpy array mit Werten 0.0-1.0
                           0.0 = keine Schraube / flach
                           1.0 = maximale Tiefe
        
        Returns:
            G-Code als String
        """
        lines = []
        
        # Header mit Metadaten und Initialisierung
        lines.extend(self._generate_header(intensity_grid.shape))
        
        # Hauptschleife: Jede Schraube einzeln anfahren und drehen
        lines.extend(self._generate_screw_commands(intensity_grid))
        
        # Footer: Aufräumen und Drucker parken
        lines.extend(self._generate_footer())
        
        return "\n".join(lines)
    
    def _generate_header(self, grid_shape: Tuple[int, int]) -> list:
        """
        Erzeugt den G-Code Header mit Konfiguration und Initialisierung.
        
        Wichtige Befehle:
        - M302 S0: Erlaubt Extruder-Bewegung ohne Heizen (WICHTIG für Klipper!)
        - G90: Absolute Positionierung für X/Y/Z
        - M83: Relative Extruder-Werte (E)
        - G28: Homing aller Achsen
        """
        cfg = self.config
        rows, cols = grid_shape
        
        header = [
            "; =====================================================",
            "; Taktiles Bild-Display G-Code",
            "; =====================================================",
            f"; Schrauben-Raster: {cols} x {rows} ({cols * rows} Schrauben)",
            f"; Maximale Tiefe: {cfg['max_screw_depth']:.1f}mm",
            f"; Schrauben-Pitch: {cfg['screw_pitch']:.2f}mm/Umdrehung",
            f"; Schrauben-Abstand: {cfg['screw_spacing']:.1f}mm",
            "; =====================================================",
            "",
            "; --- Initialisierung ---",
            "M302 S0         ; Kalte Extrusion erlauben (WICHTIG!)",
            "G90             ; Absolute Positionierung (X/Y/Z)",
            "M83             ; Relative Extrusion (E-Werte)",
            "G28             ; Homing aller Achsen",
            f"G1 Z{cfg['z_safe_height']:.1f} F{cfg['speed_travel']} ; Auf Sicherheitshöhe",
            "",
            "; --- Schrauben-Programm startet ---",
            ""
        ]
        
        return header
    
    def _generate_screw_commands(self, intensity_grid: np.ndarray) -> list:
        """
        Generiert G-Code für alle Schrauben.
        
        Ablauf pro Schraube:
        1. Über Schraube fahren (X/Y)
        2. Auf Schraubenkopf absenken (Z)
        3. Optional: Druck aufbauen (Z extra runter)
        4. Schraube reindrehen (Z + E synchronisiert)
        5. Zurück auf Sicherheitshöhe
        
        Snake-Pattern: Hin und her, um Fahrwege zu minimieren
        """
        cfg = self.config
        rows, cols = intensity_grid.shape
        total_screws = rows * cols
        current_screw = 0
        
        commands = []
        
        for row in range(rows):
            # Y-Position dieser Zeile
            pos_y = cfg['start_y'] + (row * cfg['screw_spacing'])
            
            # Snake-Pattern: Gerade Zeilen vorwärts, ungerade rückwärts
            if row % 2 == 0:
                col_range = range(cols)
            else:
                col_range = range(cols - 1, -1, -1)
            
            for col in col_range:
                current_screw += 1
                intensity = intensity_grid[row, col]  # 0.0 bis 1.0
                
                # X-Position dieser Schraube
                pos_x = cfg['start_x'] + (col * cfg['screw_spacing'])
                
                # Wie tief soll diese Schraube? (in mm)
                screw_depth = intensity * cfg['max_screw_depth']
                
                # Nur verarbeiten wenn nennenswerte Tiefe (> 0.1mm)
                if screw_depth > 0.1:
                    commands.extend(
                        self._generate_single_screw(
                            screw_num=current_screw,
                            total=total_screws,
                            x=pos_x,
                            y=pos_y,
                            depth=screw_depth
                        )
                    )
        
        return commands
    
    def _generate_single_screw(
        self,
        screw_num: int,
        total: int,
        x: float,
        y: float,
        depth: float
    ) -> list:
        """
        Erzeugt G-Code für eine einzelne Schraube.
        
        Args:
            screw_num: Nummer dieser Schraube (für Kommentare)
            total: Gesamtanzahl Schrauben
            x, y: Position der Schraube
            depth: Gewünschte Schrauben-Tiefe in mm
            
        Returns:
            Liste von G-Code Zeilen
        """
        cfg = self.config
        
        # Z-Position wo Schraubendreher den Schraubenkopf berührt
        z_contact = cfg['z_screw_contact']
        
        # Z-Position mit Druck (falls konfiguriert)
        z_pressure = z_contact - cfg['z_pressure_offset']
        
        # Finale Z-Position nach dem Schrauben
        # Schraube wird REIN gedreht, also Z geht RUNTER
        z_final = z_contact - depth
        
        # Berechne Extruder-Drehung
        # depth / pitch = Anzahl Umdrehungen
        rotations = depth / cfg['screw_pitch']
        e_value = rotations * cfg['e_per_rotation']
        
        # Invertiere E-Wert falls konfiguriert
        if cfg['invert_rotation']:
            e_value = -e_value
        
        commands = [
            f"; Schraube {screw_num}/{total} - Tiefe: {depth:.2f}mm",
            "",
            f"G0 X{x:.3f} Y{y:.3f} F{cfg['speed_travel']}  ; Über Schraube fahren",
            f"G0 Z{z_contact:.3f} F{cfg['speed_lower']}     ; Auf Schraube absenken",
        ]
        
        # Optional: Druck aufbauen vor dem Drehen
        if cfg['z_pressure_offset'] > 0.01:
            commands.append(
                f"G1 Z{z_pressure:.3f} F{cfg['speed_screw']}    ; Druck aufbauen"
            )
        
        # Schraube REINDREHEN: Z runter + E drehen (synchronisiert!)
        commands.append(
            f"G1 Z{z_final:.3f} E{e_value:.4f} F{cfg['speed_screw']}  ; Schraube drehen"
        )
        
        # Zurück auf Sicherheitshöhe
        commands.append(
            f"G0 Z{cfg['z_safe_height']:.3f} F{cfg['speed_lower']}  ; Hochfahren"
        )
        commands.append("")
        
        return commands
    
    def _generate_footer(self) -> list:
        """
        Erzeugt G-Code Footer: Drucker parken und Motoren ausschalten.
        """
        cfg = self.config
        
        footer = [
            "; --- Programm beendet ---",
            "",
            f"G0 Z{cfg['z_safe_height'] + 20:.1f} F{cfg['speed_travel']}  ; Extra hoch",
            "G28 X0 Y0       ; X/Y parken",
            "M84             ; Motoren ausschalten",
            "",
            "; Fertig!",
            "; ====================================================="
        ]
        
        return footer


def generate_gcode_from_image(
    image_path: str,
    output_gcode_path: str,
    output_preview_path: Optional[str] = None,
    # Schrauben-Raster
    screw_count_x: int = 28,
    screw_count_y: int = 28,
    screw_spacing: float = 5.0,
    # Startposition
    start_x: float = 20.0,
    start_y: float = 20.0,
    # Mechanik
    screw_pitch: float = 1.0,
    max_screw_depth: float = 10.0,
    e_per_rotation: float = 1.0,
    invert_rotation: bool = False,
    # Z-Höhen
    z_safe_height: float = 20.0,
    z_screw_contact: float = 5.0,
    z_pressure_offset: float = 0.5,
    # Geschwindigkeiten
    speed_travel: int = 3000,
    speed_lower: int = 1500,
    speed_screw: int = 300,
    # Bildverarbeitung
    crop_mode: str = "center",
    invert_image: bool = True
) -> Tuple[str, str]:
    """
    Hauptfunktion: Generiert G-Code aus einem Bild.
    
    Args:
        image_path: Pfad zum Eingabebild
        output_gcode_path: Pfad für G-Code Datei
        output_preview_path: Pfad für Vorschau-Bild (optional)
        
        screw_count_x/y: Anzahl Schrauben in X/Y Richtung
        screw_spacing: Abstand zwischen Schrauben (mm)
        start_x/y: Position der ersten Schraube (mm)
        
        screw_pitch: Gewindesteigung (mm pro Umdrehung)
        max_screw_depth: Maximale Schrauben-Tiefe (mm)
        e_per_rotation: Extruder-Einheiten pro Umdrehung
        invert_rotation: E-Wert invertieren? (für andere Drehrichtung)
        
        z_safe_height: Sichere Höhe für Bewegungen (mm)
        z_screw_contact: Höhe wo Bit Schraube berührt (mm)
        z_pressure_offset: Extra runter für Druck (mm)
        
        speed_travel: Schnelle Bewegung (mm/min)
        speed_lower: Absenk-Geschwindigkeit (mm/min)
        speed_screw: Schraub-Geschwindigkeit (mm/min)
        
        crop_mode: "center", "stretch" oder "fit"
        invert_image: True = Schwarz ist tief
        
    Returns:
        Tuple aus (gcode_pfad, preview_pfad)
    """
    # Bild verarbeiten
    crop_mode_enum = CropMode(crop_mode)
    intensity_grid, preview_img = ImageProcessor.load_and_process_image(
        image_path=image_path,
        grid_width=screw_count_x,
        grid_height=screw_count_y,
        crop_mode=crop_mode_enum,
        invert=invert_image
    )
    
    # Vorschau speichern
    if output_preview_path is None:
        # Standard: Im gleichen Ordner wie Eingabebild
        base_name = os.path.splitext(os.path.basename(image_path))[0]
        output_dir = os.path.dirname(image_path)
        output_preview_path = os.path.join(output_dir, f"{base_name}_preview.png")
    
    ImageProcessor.save_preview_image(preview_img, output_preview_path)
    
    # Konfiguration zusammenstellen
    config = {
        'screw_spacing': screw_spacing,
        'start_x': start_x,
        'start_y': start_y,
        'screw_pitch': screw_pitch,
        'max_screw_depth': max_screw_depth,
        'e_per_rotation': e_per_rotation,
        'invert_rotation': invert_rotation,
        'z_safe_height': z_safe_height,
        'z_screw_contact': z_screw_contact,
        'z_pressure_offset': z_pressure_offset,
        'speed_travel': speed_travel,
        'speed_lower': speed_lower,
        'speed_screw': speed_screw
    }
    
    # G-Code generieren
    generator = GCodeGenerator(config)
    gcode = generator.generate_gcode(intensity_grid)
    
    # G-Code speichern
    with open(output_gcode_path, 'w', encoding='utf-8') as f:
        f.write(gcode)
    
    return output_gcode_path, output_preview_path


# Für direktes Ausführen als Script (ohne UI)
if __name__ == "__main__":
    print("Dieses Modul ist für die Verwendung mit ui_app.py gedacht.")
    print("Führe stattdessen 'python ui_app.py' aus.")
