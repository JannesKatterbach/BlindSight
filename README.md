# 🖼️ Taktiles Bild-Display Generator

Dieses Projekt wandelt Bilder in G-Code um, der einen modifizierten 3D-Drucker steuert, um ein **fühlbares Relief** aus Schrauben zu erstellen. Entwickelt für einen Wettbewerb, um blinden Menschen Bilder zugänglich zu machen.

## 🎯 Konzept

Ein umgebauter Bedslinger-3D-Drucker mit Klipper:
- **Schrauben-Matrix** auf dem Druckbett (z.B. 28×28 Schrauben)
- **Extruder-Motor** dreht Schrauben am hinteren Ende
- **Z-Achse** fährt synchron runter (Pitch-basiert)
- **Ergebnis:** Schrauben stehen unterschiedlich weit heraus → fühlbares Bild

## 📁 Projekt-Struktur

```
.
├── gcode_generator.py   # Kern-Logik: Bildverarbeitung + G-Code
├── ui_app.py           # Gradio Web-Interface
├── requirements.txt    # Python Dependencies
└── README.md          # Diese Datei
```

## 🚀 Installation

### Voraussetzungen
- Python 3.8 oder höher
- pip (Python Package Manager)

### Schritt 1: Repository klonen oder Dateien herunterladen

```bash
# Falls Git verfügbar:
git clone <repository-url>
cd <projekt-ordner>

# Oder: Dateien manuell in einen Ordner kopieren
```

### Schritt 2: Dependencies installieren

```bash
pip install -r requirements.txt
```

Das installiert:
- `numpy` - Für Bild-Matrizen
- `Pillow` - Für Bildverarbeitung
- `gradio` - Für das Web-Interface

## 🎮 Verwendung

### Web-Interface starten

```bash
python ui_app.py
```

Das öffnet automatisch einen Browser mit dem Interface auf `http://localhost:7860`

### Workflow

1. **Bild hochladen** (PNG, JPG, etc.)
2. **Schrauben-Anzahl** einstellen (z.B. 28×28)
3. **Crop-Modus** wählen:
   - `center` (Standard): Bild wird zentriert beschnitten
   - `stretch`: Bild wird gestreckt
   - `fit`: Bild wird eingepasst mit schwarzen Balken
4. **"Schwarz = Tief"** aktivieren/deaktivieren
5. Optional: **Advanced Settings** anpassen (nur beim ersten Mal nötig!)
6. **"Generate G-Code"** klicken
7. **G-Code herunterladen** und auf den Drucker laden

## ⚙️ Einstellungen erklärt

### Basis-Einstellungen (häufig geändert)

| Einstellung | Bedeutung | Standard |
|-------------|-----------|----------|
| Schrauben X/Y | Anzahl Schrauben in Breite/Tiefe | 28×28 |
| Crop-Modus | Wie Bild angepasst wird | center |
| Schwarz = Tief | Invertierung der Höhen | An |

### Advanced Settings (einmalig konfigurieren)

#### 📐 Mechanische Abmessungen

| Einstellung | Bedeutung | Standard |
|-------------|-----------|----------|
| Schrauben-Abstand | Abstand zwischen Schrauben-Mitten (mm) | 5.0 |
| Start X/Y Position | Wo liegt die erste Schraube? (mm) | 20.0 / 20.0 |
| Schrauben-Pitch | Gewindesteigung (mm/Umdrehung) | 1.0 |
| Max. Schrauben-Tiefe | Maximale Bewegung (mm) | 10.0 |

#### 🔄 Motor & Rotation

| Einstellung | Bedeutung | Standard |
|-------------|-----------|----------|
| E-Einheiten pro Umdrehung | Extruder-Kalibrierung | 1.0 |
| Drehrichtung invertieren | E-Werte negativ machen | Aus |

#### 📏 Z-Achsen Höhen

| Einstellung | Bedeutung | Standard |
|-------------|-----------|----------|
| Sichere Z-Höhe | Höhe für schnelle Bewegungen | 20.0 mm |
| Z Schraubenkopf-Kontakt | Wo Bit die Schraube berührt | 5.0 mm |
| Z Druck-Offset | Extra Druck auf TPU-Federung | 0.5 mm |

#### ⚡ Geschwindigkeiten

| Einstellung | Bedeutung | Standard |
|-------------|-----------|----------|
| Verfahrgeschwindigkeit | Schnelle XY-Bewegungen | 3000 mm/min |
| Absenkgeschwindigkeit | Z-Achse hoch/runter | 1500 mm/min |
| Schraubgeschwindigkeit | Langsam für Kraft | 300 mm/min |

## 🔧 Technische Details

### G-Code Ablauf pro Schraube

1. **Positionieren:** `G0 X... Y...` - Über Schraube fahren
2. **Absenken:** `G0 Z...` - Auf Schraubenkopf
3. **Druck aufbauen:** `G1 Z...` - Optional, für TPU-Federung
4. **Schrauben:** `G1 Z... E...` - Synchronisiert Z + Extruder
5. **Hochfahren:** `G0 Z...` - Zurück auf Sicherheitshöhe

### Wichtige G-Code Befehle

```gcode
M302 S0     ; WICHTIG: Erlaubt Extruder ohne Heizen (Klipper)
G90         ; Absolute Positionierung (X/Y/Z)
M83         ; Relative Extrusion (E-Werte)
G28         ; Homing
```

### Snake-Pattern

Um Fahrwege zu minimieren, fährt der Drucker im Schlangenlinien-Muster:
```
Zeile 0: → → → →
Zeile 1: ← ← ← ←
Zeile 2: → → → →
```

## 🐛 Troubleshooting

### Problem: Extruder dreht nicht

**Lösung:** Überprüfe ob `M302 S0` im G-Code Header steht. Ohne diesen Befehl blockiert Klipper Extruder-Bewegungen ohne Heizen.

### Problem: Schrauben werden nicht tief genug gedreht

**Lösungen:**
1. Erhöhe `Maximale Schrauben-Tiefe`
2. Reduziere `Schrauben-Pitch` (falls Pitch falsch kalibriert)
3. Aktiviere `Drehrichtung invertieren` (falls Motor falsch herum dreht)

### Problem: Bit trifft Schraubenkopf nicht

**Lösungen:**
1. Passe `Z Schraubenkopf-Kontakt` an
2. Überprüfe `Start X/Y Position` und `Schrauben-Abstand`

### Problem: Bild ist unleserlich

**Tipps:**
1. Verwende **einfache Bilder** mit hohem Kontrast
2. Probiere verschiedene **Crop-Modi**
3. Teste mit **mehr Schrauben** (höhere Auflösung)
4. Vorher in Bildbearbeitung vereinfachen (hoher Kontrast, dicke Linien)

## 📊 Beispiel-Dimensionen

Bei 28×28 Schrauben mit 5mm Abstand:
- **Breite:** (28-1) × 5 = 135 mm
- **Höhe:** (28-1) × 5 = 135 mm
- **Gesamt-Fläche:** ~13.5 × 13.5 cm

## 💡 Tipps für beste Ergebnisse

1. **Beginne klein:** Teste erst mit 5×5 oder 10×10 Schrauben
2. **Einfache Motive:** Gesichter, Icons, geometrische Formen
3. **Hoher Kontrast:** Schwarz-Weiß Bilder funktionieren am besten
4. **Bildbearbeitung:** Vorher Kontrast erhöhen, Details vereinfachen
5. **Kalibrierung:** Messe Pitch und Z-Höhen genau aus

## 🔐 Sicherheit

- **Immer beaufsichtigen:** Nie Drucker unbeaufsichtigt laufen lassen
- **Geschwindigkeiten testen:** Beginne mit niedrigen Werten
- **Endstops prüfen:** Stelle sicher dass Homing funktioniert
- **Notaus bereit:** Wisse wo der Emergency Stop ist

## 📝 Lizenz

Dieses Projekt wurde für einen Wettbewerb entwickelt. Bei Verwendung bitte erwähnen.

## 🤝 Beitragen

Verbesserungsvorschläge und Bug-Reports sind willkommen!

## 📞 Support

Bei Fragen oder Problemen, siehe **Troubleshooting** Sektion oder kontaktiere den Entwickler.

---

**Viel Erfolg mit dem Projekt! 🎉**
