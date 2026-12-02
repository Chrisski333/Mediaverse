# Mediaverse Player

Ein plattformübergreifender Media-Player für **Windows, macOS und Linux**. Das Bedienkonzept
orientiert sich am Windows Media Player (Mediathek, Disc-Wiedergabe, CDs rippen) und an Apple
Music (Seitenleiste, Cover-Raster, große „Aktuelle Wiedergabe“).

![Alben](docs/screenshots/alben.png)

| Aktuelle Wiedergabe | Video | CD rippen |
|---|---|---|
| ![](docs/screenshots/wiedergabe.png) | ![](docs/screenshots/video.png) | ![](docs/screenshots/cd-rippen.png) |

## Funktionen

1. **Audio- und Videodateien in allen gängigen Formaten abspielen**
   MP3, AAC/M4A, FLAC, ALAC, WAV, AIFF, Ogg Vorbis/OGA, Opus, WMA, APE, MKA …
   MP4, MKV, WebM, AVI, MOV, WMV, MPEG-TS/M2TS, FLV, OGV … sowie M3U/M3U8/PLS-Wiedergabelisten.
   Hardware-Videodekodierung, Ton- und Untertitelspuren, Kapitel, Wiedergabetempo, Vollbild,
   Bildschirmfotos, Drag & Drop.
2. **DVDs und Blu-rays abspielen** – direkt vom Laufwerk, aus einem `VIDEO_TS`/`BDMV`-Ordner
   oder aus einem ISO-Abbild. Titel, Kapitel, Tonspuren und Untertitel sind während der
   Wiedergabe wählbar.
3. **Audio-CDs abspielen und rippen** nach **WAV, MP3, M4A (AAC), OGA (Ogg Vorbis)** und
   zusätzlich **FLAC**. Album- und Titelinformationen inkl. Cover werden automatisch über
   [MusicBrainz](https://musicbrainz.org) ermittelt (manuell editierbar). Qualitätsstufen
   128–320 kbit/s, frei definierbares Dateinamensschema, Tags und Cover werden in die Dateien
   geschrieben, gerippte Titel landen automatisch in der Mediathek.
4. **Mediathek** – überwacht beliebige Ordner und organisiert die Dateien nach *Titel*,
   *Alben*, *Interpreten*, *Videos* und *Zuletzt hinzugefügt*. Suche, Sortierung,
   Wiedergabezähler, eigene Wiedergabelisten (inkl. M3U-Export), Warteschlange mit
   „Als Nächstes abspielen“, Zufallswiedergabe und Wiederholen.
5. **Radio und Fernsehen** über frei zugängliche Streams:
   * Radio: über 40 000 Sender aus dem freien Verzeichnis [radio-browser.info](https://www.radio-browser.info),
     filterbar nach Land, Genre und Name; Anzeige des aktuell gespielten Songs (ICY-Metadaten).
   * TV: frei empfangbare Live-Streams nach Land oder Kategorie aus den öffentlichen Listen von
     [iptv-org](https://github.com/iptv-org/iptv); eigene M3U-Listen und eigene Sender-URLs möglich.
   * Favoriten für Radio- und TV-Sender.

Helles und dunkles Erscheinungsbild (folgt standardmäßig dem System):

![Helles Design](docs/screenshots/hell.png)

## Technik

| Bereich | Umsetzung |
|---|---|
| Oberfläche | Python 3 + Qt 6 ([PySide6](https://doc.qt.io/qtforpython-6/)) |
| Wiedergabe | [libmpv](https://mpv.io) über `python-mpv` – Dateien, `dvd://`, `bd://`, `cdda://`, HTTP/HLS-Streams |
| Videoausgabe | libmpv-Render-API in einem `QOpenGLWidget` (funktioniert auf allen drei Systemen) |
| CD rippen | Inhaltsverzeichnis per ioctl (Linux), `DeviceIoControl` (Windows) bzw. `.TOC.plist` (macOS); Kodierung mit dem Encoding-Modus von libmpv (Fallback: ffmpeg); optional `cdparanoia` unter Linux |
| Tags | [mutagen](https://mutagen.readthedocs.io) |
| Mediathek | SQLite |

```
mediaverse/
├── app.py               Programmstart
├── player.py            Wiedergabe-Steuerung (Warteschlange, Zufall, Wiederholen, mpv-Ereignisse)
├── core/                GUI-unabhängige Logik
│   ├── library.py       Mediathek (SQLite, Ordner-Scan, Metadaten, Wiedergabelisten)
│   ├── discs.py         Erkennung optischer Laufwerke (CD/DVD/Blu-ray)
│   ├── cd.py            CD-Inhaltsverzeichnis, MusicBrainz-Disc-ID und -Abfrage
│   ├── ripper.py        Rippen nach WAV/MP3/M4A/OGA/FLAC inkl. Tags und Cover
│   ├── streams.py       Radio-Browser-API und IPTV-Senderlisten
│   └── playlist_files.py  M3U/PLS lesen
└── ui/                  Qt-Oberfläche (Hauptfenster, Seiten, Player-Leiste, Video-Widget)
```

## Installation

Voraussetzung ist **Python 3.10 oder neuer** sowie **libmpv**.

### Linux

```bash
sudo apt install python3-venv libmpv2          # Debian/Ubuntu (Fedora: sudo dnf install mpv-libs)
```

```bash
python3 -m venv .venv && . .venv/bin/activate && pip install -r requirements.txt
```

```bash
python -m mediaverse
```

Optional: `ffmpeg` (Video-Vorschaubilder, Dauer von MKV-Dateien), `cdparanoia` (fehlerkorrigierendes
Rippen), `libdvdcss2` (kopiergeschützte DVDs). Damit DVDs/CDs gelesen werden können, muss der
Benutzer Zugriff auf `/dev/sr0` haben (üblicherweise Gruppe `cdrom`).

### macOS

```bash
brew install python mpv
```

```bash
python3 -m venv .venv && . .venv/bin/activate && pip install -r requirements.txt
```

```bash
python -m mediaverse
```

Optional: `brew install ffmpeg libdvdcss`.

### Windows

1. Python von [python.org](https://www.python.org/downloads/) installieren.
2. libmpv herunterladen, z. B. ein `mpv-dev-x86_64-….7z` von
   [sourceforge.net/projects/mpv-player-windows/files/libmpv](https://sourceforge.net/projects/mpv-player-windows/files/libmpv/),
   und die enthaltene `libmpv-2.dll` in den Projektordner (neben `README.md`) kopieren.
3. In der Eingabeaufforderung:

```bash
py -m venv .venv
```

```bash
.venv\Scripts\pip install -r requirements.txt
```

```bash
.venv\Scripts\python -m mediaverse
```

Optional: [ffmpeg](https://www.gyan.dev/ffmpeg/builds/) im `PATH` für Video-Vorschaubilder.

### Eigenständiges Programmpaket erstellen

```bash
pip install pyinstaller
```

```bash
python packaging/build.py
```

Das Ergebnis liegt in `dist/`. Unter Windows und macOS wird libmpv automatisch mit eingepackt,
wenn sie gefunden wird (oder per `--libmpv PFAD` angegeben ist). Über den GitHub-Workflow
**CI → Run workflow** werden die Pakete für alle drei Systeme gebaut. Für Linux liegt unter
`packaging/mediaverse.desktop` ein Starter für das Anwendungsmenü bei.

## Bedienung

| Taste | Funktion |
|---|---|
| Leertaste | Wiedergabe / Pause |
| ← / → | 10 Sekunden zurück / vor |
| Strg + ← / → | Vorheriger / nächster Titel |
| Strg + ↑ / ↓ | Lauter / leiser |
| M | Stumm |
| F, F11, Doppelklick aufs Video | Vollbild (Esc beendet) |
| Strg + O / Strg + U | Datei / Stream-URL öffnen |
| Strg + F | Suchen |
| F5 | Mediathek aktualisieren |
| Strg + 1 … 5 | Wiedergabe, Mediathek, Disc, Radio, Fernsehen |

Dateien, Ordner, Wiedergabelisten und URLs lassen sich auch beim Start übergeben:

```bash
python -m mediaverse ~/Musik/Album "https://beispiel.de/stream.mp3"
```

Daten (Mediathek, Einstellungen, Cover-Cache) liegen unter `%APPDATA%\Mediaverse` (Windows),
`~/Library/Application Support/Mediaverse` (macOS) bzw. `~/.local/share/mediaverse` (Linux).

## Hinweise und Grenzen

* **Kopierschutz:** Kommerzielle DVDs benötigen meist `libdvdcss`, Blu-rays `libaacs` samt
  Schlüsseldatei. Diese Bibliotheken werden nicht mitgeliefert; bitte die jeweils geltende
  Rechtslage beachten. Das Rippen ist für eigene CDs im Rahmen der Privatkopie gedacht.
* **DVD-/Blu-ray-Menüs** werden von libmpv nicht unterstützt. Stattdessen startet der Hauptfilm
  automatisch; weitere Titel und Kapitel sind über die Leiste oberhalb des Videos wählbar.
* **Streams:** Senderlisten stammen aus Community-Verzeichnissen. Einzelne Streams können
  zeitweise offline oder geografisch eingeschränkt sein.
* **Plattformen:** Entwickelt und automatisiert getestet unter Linux (Wiedergabe, Videoausgabe,
  Rippen aus Dateiquellen, Mediathek). Die Laufwerkserkennung für Windows und macOS ist
  implementiert, aber ohne physisches Laufwerk nicht automatisiert getestet.

## Tests

```bash
pip install pytest
```

```bash
python -m pytest
```

Die Tests prüfen u. a. die Mediathek, die MusicBrainz-Disc-ID (Referenzwert von libdiscid),
das Rippen in alle Formate inkl. Tags sowie die Warteschlange des Players mit echter libmpv.
Tests, die libmpv oder ffmpeg benötigen, werden übersprungen, wenn diese fehlen.
