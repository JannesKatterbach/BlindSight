"""
Web-Interface für den taktilen Bild-Display Generator
======================================================

Gradio-basiertes Interface mit:
- Bild-Upload und Vorschau
- Einfache Einstellungen (häufig geändert)
- Advanced Settings (einmalige Konfiguration)
- Live-Vorschau des verarbeiteten Bildes
"""

import gradio as gr
import os
from gcode_generator import generate_gcode_from_image
from PIL import Image
import numpy as np


def process_and_generate(
    # Datei-Upload
    input_image,
    output_filename,
    # Basis-Einstellungen
    screw_count_x,
    screw_count_y,
    crop_mode,
    invert_image,
    # Advanced Settings
    screw_spacing,
    start_x,
    start_y,
    screw_pitch,
    max_screw_depth,
    e_per_rotation,
    invert_rotation,
    z_safe_height,
    z_screw_contact,
    z_pressure_offset,
    speed_travel,
    speed_lower,
    speed_screw
):
    """
    Hauptfunktion: Verarbeitet Bild und generiert G-Code.
    Wird von Gradio aufgerufen wenn User auf "Generate G-Code" klickt.
    
    Returns:
        Tuple aus (Original-Bild, Vorschau-Bild, G-Code Pfad, Status-Nachricht)
    """
    if input_image is None:
        return None, None, None, "❌ Bitte zuerst ein Bild hochladen!"
    
    try:
        # Temporäre Pfade erstellen
        input_path = input_image  # Gradio gibt bereits einen Pfad zurück
        
        # Output-Pfade bestimmen
        if not output_filename:
            output_filename = "output"
        
        # Sicherstellen dass .gcode Extension vorhanden ist
        if not output_filename.endswith('.gcode'):
            output_filename += '.gcode'
        
        # Im gleichen Verzeichnis wie Input speichern
        input_dir = os.path.dirname(input_path)
        output_gcode_path = os.path.join(input_dir, output_filename)
        
        # Vorschau-Pfad
        base_name = os.path.splitext(output_filename)[0]
        preview_path = os.path.join(input_dir, f"{base_name}_preview.png")
        
        # G-Code generieren
        gcode_path, preview_path = generate_gcode_from_image(
            image_path=input_path,
            output_gcode_path=output_gcode_path,
            output_preview_path=preview_path,
            screw_count_x=int(screw_count_x),
            screw_count_y=int(screw_count_y),
            screw_spacing=screw_spacing,
            start_x=start_x,
            start_y=start_y,
            screw_pitch=screw_pitch,
            max_screw_depth=max_screw_depth,
            e_per_rotation=e_per_rotation,
            invert_rotation=invert_rotation,
            z_safe_height=z_safe_height,
            z_screw_contact=z_screw_contact,
            z_pressure_offset=z_pressure_offset,
            speed_travel=int(speed_travel),
            speed_lower=int(speed_lower),
            speed_screw=int(speed_screw),
            crop_mode=crop_mode,
            invert_image=invert_image
        )
        
        # Bilder laden für Vorschau
        original_img = Image.open(input_path)
        preview_img = Image.open(preview_path)
        
        # Erfolgsmeldung mit Dimensionen
        width_mm = (screw_count_x - 1) * screw_spacing
        height_mm = (screw_count_y - 1) * screw_spacing
        
        status = f"""✅ Erfolgreich generiert!

📊 **Schrauben-Raster:** {screw_count_x} × {screw_count_y} = {screw_count_x * screw_count_y} Schrauben
📏 **Physikalische Größe:** {width_mm:.1f} mm × {height_mm:.1f} mm

💾 **Dateien erstellt:**
- G-Code: `{os.path.basename(gcode_path)}`
- Vorschau: `{os.path.basename(preview_path)}`

📂 **Speicherort:** `{input_dir}`
"""
        
        return original_img, preview_img, gcode_path, status
        
    except Exception as e:
        error_msg = f"❌ **Fehler:** {str(e)}\n\nBitte überprüfe die Einstellungen und das Bild."
        return None, None, None, error_msg


def create_ui():
    """
    Erstellt das Gradio Interface.
    """
    
    with gr.Blocks(
        title="Taktiles Bild-Display Generator",
        theme=gr.themes.Soft()
    ) as demo:
        
        gr.Markdown("""
        # 🖼️ Taktiles Bild-Display Generator
        
        Wandelt Bilder in G-Code um, um ein fühlbares Relief aus Schrauben zu erstellen.
        
        ### 📋 Schnellstart:
        1. Bild hochladen
        2. Schrauben-Anzahl einstellen (Standard: 28×28)
        3. Optional: Advanced Settings anpassen
        4. "Generate G-Code" klicken
        """)
        
        with gr.Row():
            with gr.Column(scale=1):
                # DATEI-UPLOAD
                gr.Markdown("### 📁 Bild Upload")
                input_image = gr.Image(
                    label="Eingabebild",
                    type="filepath",
                    height=300
                )
                
                output_filename = gr.Textbox(
                    label="G-Code Dateiname",
                    placeholder="output.gcode",
                    value="output.gcode",
                    info="Name der G-Code Datei (wird im Bild-Ordner gespeichert)"
                )
                
                # BASIS-EINSTELLUNGEN
                gr.Markdown("### ⚙️ Basis-Einstellungen")
                
                with gr.Row():
                    screw_count_x = gr.Slider(
                        minimum=5,
                        maximum=50,
                        value=28,
                        step=1,
                        label="Schrauben in X (Breite)",
                        info="Anzahl Schrauben horizontal"
                    )
                    screw_count_y = gr.Slider(
                        minimum=5,
                        maximum=50,
                        value=28,
                        step=1,
                        label="Schrauben in Y (Tiefe)",
                        info="Anzahl Schrauben vertikal"
                    )
                
                crop_mode = gr.Radio(
                    choices=["center", "stretch", "fit"],
                    value="center",
                    label="Crop-Modus",
                    info="center: Zentriert beschneiden | stretch: Strecken | fit: Einpassen mit Rand"
                )
                
                invert_image = gr.Checkbox(
                    value=True,
                    label="Schwarz = Tief (invertiert)",
                    info="An: Schwarze Bereiche werden tief | Aus: Weiße Bereiche werden tief"
                )
                
                # GENERATE BUTTON
                generate_btn = gr.Button(
                    "🚀 Generate G-Code",
                    variant="primary",
                    size="lg"
                )
            
            with gr.Column(scale=1):
                # VORSCHAU
                gr.Markdown("### 🔍 Bildvorschau")
                
                with gr.Row():
                    original_preview = gr.Image(
                        label="Original",
                        height=250
                    )
                    processed_preview = gr.Image(
                        label="Verarbeitet (Schwarz-Weiß)",
                        height=250
                    )
                
                # STATUS & DOWNLOAD
                status_output = gr.Markdown(
                    value="Warte auf Eingabe...",
                    label="Status"
                )
                
                gcode_file = gr.File(
                    label="📥 G-Code Download"
                )
        
        # ADVANCED SETTINGS (Accordion - zusammengeklappt)
        with gr.Accordion("🔧 Advanced Settings", open=False):
            gr.Markdown("""
            Diese Einstellungen müssen normalerweise nur **einmal beim Setup** konfiguriert werden.
            Sie definieren die physikalische Konfiguration deines Druckers und der Schrauben-Platte.
            """)
            
            with gr.Row():
                with gr.Column():
                    gr.Markdown("#### 📐 Mechanische Abmessungen")
                    
                    screw_spacing = gr.Slider(
                        minimum=1.0,
                        maximum=20.0,
                        value=5.0,
                        step=0.1,
                        label="Schrauben-Abstand (mm)",
                        info="Abstand zwischen den Mitten zweier Schrauben"
                    )
                    
                    start_x = gr.Slider(
                        minimum=0.0,
                        maximum=200.0,
                        value=20.0,
                        step=0.5,
                        label="Start X Position (mm)",
                        info="X-Koordinate der ersten Schraube"
                    )
                    
                    start_y = gr.Slider(
                        minimum=0.0,
                        maximum=200.0,
                        value=20.0,
                        step=0.5,
                        label="Start Y Position (mm)",
                        info="Y-Koordinate der ersten Schraube"
                    )
                    
                    screw_pitch = gr.Slider(
                        minimum=0.1,
                        maximum=5.0,
                        value=1.0,
                        step=0.05,
                        label="Schrauben-Pitch (mm/Umdrehung)",
                        info="Gewindesteigung - wie viel mm pro Umdrehung"
                    )
                    
                    max_screw_depth = gr.Slider(
                        minimum=1.0,
                        maximum=30.0,
                        value=10.0,
                        step=0.5,
                        label="Maximale Schrauben-Tiefe (mm)",
                        info="Wie weit dürfen Schrauben maximal rein/raus?"
                    )
                
                with gr.Column():
                    gr.Markdown("#### 🔄 Motor & Rotation")
                    
                    e_per_rotation = gr.Slider(
                        minimum=0.1,
                        maximum=10.0,
                        value=1.0,
                        step=0.1,
                        label="E-Einheiten pro Umdrehung",
                        info="Extruder-Kalibrierung (normalerweise 1.0)"
                    )
                    
                    invert_rotation = gr.Checkbox(
                        value=False,
                        label="Drehrichtung invertieren",
                        info="An: E-Werte werden negativ (andere Drehrichtung)"
                    )
                    
                    gr.Markdown("#### 📏 Z-Achsen Höhen")
                    
                    z_safe_height = gr.Slider(
                        minimum=5.0,
                        maximum=50.0,
                        value=20.0,
                        step=0.5,
                        label="Sichere Z-Höhe (mm)",
                        info="Höhe für schnelle Bewegungen (über Hindernissen)"
                    )
                    
                    z_screw_contact = gr.Slider(
                        minimum=0.0,
                        maximum=20.0,
                        value=5.0,
                        step=0.1,
                        label="Z Schraubenkopf-Kontakt (mm)",
                        info="Höhe wo Bit den Schraubenkopf berührt"
                    )
                    
                    z_pressure_offset = gr.Slider(
                        minimum=0.0,
                        maximum=5.0,
                        value=0.5,
                        step=0.1,
                        label="Z Druck-Offset (mm)",
                        info="Extra runter für Druck auf TPU-Federung (0 = kein Druck)"
                    )
            
            with gr.Row():
                with gr.Column():
                    gr.Markdown("#### ⚡ Geschwindigkeiten (mm/min)")
                    
                    speed_travel = gr.Slider(
                        minimum=100,
                        maximum=10000,
                        value=3000,
                        step=100,
                        label="Verfahrgeschwindigkeit",
                        info="Schnelle XY-Bewegungen"
                    )
                    
                    speed_lower = gr.Slider(
                        minimum=100,
                        maximum=5000,
                        value=1500,
                        step=100,
                        label="Absenkgeschwindigkeit",
                        info="Z-Achse runter/hoch"
                    )
                    
                    speed_screw = gr.Slider(
                        minimum=50,
                        maximum=1000,
                        value=300,
                        step=10,
                        label="Schraubgeschwindigkeit",
                        info="Langsam für Kraft beim Schrauben"
                    )
        
        # Event Handler: Button Click
        generate_btn.click(
            fn=process_and_generate,
            inputs=[
                input_image,
                output_filename,
                screw_count_x,
                screw_count_y,
                crop_mode,
                invert_image,
                screw_spacing,
                start_x,
                start_y,
                screw_pitch,
                max_screw_depth,
                e_per_rotation,
                invert_rotation,
                z_safe_height,
                z_screw_contact,
                z_pressure_offset,
                speed_travel,
                speed_lower,
                speed_screw
            ],
            outputs=[
                original_preview,
                processed_preview,
                gcode_file,
                status_output
            ]
        )
        
        # Footer
        gr.Markdown("""
        ---
        ### 💡 Tipps:
        - **Einfache Bilder** funktionieren am besten (hoher Kontrast, klare Formen)
        - **Advanced Settings** nur ändern wenn du die Hardware kennst
        - **G-Code testen** erst mit wenigen Schrauben (z.B. 5×5)
        - Bei Problemen: Überprüfe Z-Höhen und Pitch-Einstellungen
        
        🔧 **Klipper-spezifisch:** M302 S0 erlaubt Extruder-Bewegung ohne Heizen
        """)
    
    return demo


if __name__ == "__main__":
    print("🚀 Starte Taktiles Bild-Display Generator...")
    print("=" * 60)
    
    demo = create_ui()
    
    # Server starten
    demo.launch(
        server_name="0.0.0.0",  # Von außen erreichbar
        server_port=7860,
        share=False,  # Auf True setzen für öffentlichen Link
        inbrowser=True  # Browser automatisch öffnen
    )
