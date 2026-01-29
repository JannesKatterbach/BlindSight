"""
Beispiel: Direkte Verwendung ohne UI
=====================================

Dieses Script zeigt, wie man gcode_generator.py direkt verwenden kann,
ohne das Web-Interface zu nutzen.
"""

from gcode_generator import generate_gcode_from_image
import os

# ============================================================================
# KONFIGURATION - Hier anpassen!
# ============================================================================

# Pfad zu deinem Bild (WICHTIG: Anpassen!)
INPUT_IMAGE = "beispiel_bild.png"  # <-- Dein Bild hier

# Ausgabe-Dateien
OUTPUT_GCODE = "output.gcode"
OUTPUT_PREVIEW = "output_preview.png"

# Schrauben-Raster
SCREW_COUNT_X = 28
SCREW_COUNT_Y = 28

# Mechanische Einstellungen (Advanced)
SCREW_SPACING = 5.0      # mm zwischen Schrauben
START_X = 20.0           # mm - Position erste Schraube
START_Y = 20.0           # mm
SCREW_PITCH = 1.0        # mm pro Umdrehung
MAX_DEPTH = 10.0         # mm maximale Tiefe

# Bildverarbeitung
CROP_MODE = "center"     # "center", "stretch", oder "fit"
INVERT_IMAGE = True      # True = Schwarz ist tief

# ============================================================================
# HAUPTPROGRAMM
# ============================================================================

def main():
    print("=" * 70)
    print("Taktiles Bild-Display Generator")
    print("=" * 70)
    print()
    
    # Prüfe ob Bild existiert
    if not os.path.exists(INPUT_IMAGE):
        print(f"❌ FEHLER: Bild nicht gefunden: {INPUT_IMAGE}")
        print()
        print("Bitte erstelle ein Testbild oder ändere INPUT_IMAGE im Script.")
        return
    
    print(f"📁 Eingabe:  {INPUT_IMAGE}")
    print(f"📄 G-Code:   {OUTPUT_GCODE}")
    print(f"🖼️  Vorschau: {OUTPUT_PREVIEW}")
    print()
    print(f"🔧 Schrauben: {SCREW_COUNT_X} × {SCREW_COUNT_Y} = {SCREW_COUNT_X * SCREW_COUNT_Y}")
    print()
    
    # Berechne physikalische Dimensionen
    width_mm = (SCREW_COUNT_X - 1) * SCREW_SPACING
    height_mm = (SCREW_COUNT_Y - 1) * SCREW_SPACING
    print(f"📏 Größe: {width_mm:.1f} mm × {height_mm:.1f} mm")
    print()
    
    print("⏳ Generiere G-Code...")
    
    try:
        # G-Code generieren
        gcode_path, preview_path = generate_gcode_from_image(
            image_path=INPUT_IMAGE,
            output_gcode_path=OUTPUT_GCODE,
            output_preview_path=OUTPUT_PREVIEW,
            screw_count_x=SCREW_COUNT_X,
            screw_count_y=SCREW_COUNT_Y,
            screw_spacing=SCREW_SPACING,
            start_x=START_X,
            start_y=START_Y,
            screw_pitch=SCREW_PITCH,
            max_screw_depth=MAX_DEPTH,
            crop_mode=CROP_MODE,
            invert_image=INVERT_IMAGE
        )
        
        print()
        print("✅ Erfolgreich generiert!")
        print()
        print(f"📥 Dateien erstellt:")
        print(f"   - {gcode_path}")
        print(f"   - {preview_path}")
        print()
        
        # Zeige erste paar Zeilen G-Code
        print("📋 G-Code Vorschau (erste 10 Zeilen):")
        print("-" * 70)
        with open(gcode_path, 'r') as f:
            for i, line in enumerate(f):
                if i >= 10:
                    break
                print(line.rstrip())
        print("-" * 70)
        print()
        print("🎉 Fertig! Du kannst die Datei jetzt auf den Drucker laden.")
        
    except Exception as e:
        print()
        print(f"❌ FEHLER: {e}")
        print()
        import traceback
        traceback.print_exc()


if __name__ == "__main__":
    main()
