<img src="assets/icon.png" alt="" width="96" align="right">

# Mediaverse

Ein plattformübergreifender Media-Player für **Windows, macOS und Linux** auf Basis von
**Electron**. Das Bedienkonzept orientiert sich am Windows Media Player (Mediathek,
Disc-Wiedergabe, CDs rippen) und an Apple Music (Seitenleiste, Cover-Raster, große
„Aktuelle Wiedergabe“).

![Alben](docs/screenshots/alben.png)

| Aktuelle Wiedergabe | Video mit Untertiteln | DVD |
|---|---|---|
| ![](docs/screenshots/wiedergabe.png) | ![](docs/screenshots/video.png) | ![](docs/screenshots/dvd.png) |

| Audio-CD | TV mit Programmführer | Programmübersicht |
|---|---|---|
| ![](docs/screenshots/cd.png) | ![](docs/screenshots/tv-epg.png) | ![](docs/screenshots/programm.png) |

| Mediatheken & Portale | Übergreifende Suche |
|---|---|
| ![](docs/screenshots/mediatheken.png) | ![](docs/screenshots/suche.png) |

## Funktionen

1. **Audio- und Videodateien in allen gängigen Formaten**
   MP3, AAC/M4A, FLAC, ALAC, WAV, AIFF, Ogg Vorbis/OGA, Opus, WMA, APE … sowie MP4, MKV, WebM, AVI,
   MOV, WMV, MPEG-2/TS/M2TS, FLV … und M3U/M3U8/PLS-Wiedergabelisten. Warteschlange,
   Zufallswiedergabe, Wiederholen, Tonspur- und Untertitelwahl, Kapitel, Wiedergabetempo,
   Vollbild, **Bild-in-Bild** (Video im kleinen, schwebenden Fenster), Drag & Drop.
2. **DVDs und Blu-rays** – vom Laufwerk, aus einem `VIDEO_TS`/`BDMV`-Ordner oder aus einem
   ISO-Abbild. Titelliste mit Dauer, Kapiteln und Sprachen (Hauptfilm wird erkannt, kurze
   Extras ausgeblendet), Kapitelsprung (Bild ↑/↓), **Fortsetzen** an der zuletzt gesehenen
   Stelle sowie bevorzugte Ton- und Untertitelsprache (Einstellungen → „Darstellung & Sprache“).
3. **Audio-CDs abspielen und rippen** nach **WAV, MP3, M4A (AAC), OGA (Ogg Vorbis)** und
   zusätzlich **FLAC**. Album- und Titelinformationen samt Cover kommen von
   [MusicBrainz](https://musicbrainz.org) und lassen sich bearbeiten. Qualitätsstufen
   128–320 kbit/s, Tags und Cover in den Dateien (ID3v2.3; bei WAV zusätzlich ein RIFF-INFO-Block
   so, wie ihn der Windows-Explorer erwartet), gerippte Titel landen automatisch in der Mediathek. Dateien heißen
   standardmäßig wie der Titel (`Interpret/Album/Titel.mp3`); die Vorlage ist änderbar, unzulässige
   Zeichen werden automatisch entfernt bzw. durch Leerzeichen ersetzt. Enthält die verwendete libmpv keine CD-Unterstützung
   (z. B. unter Windows), liest Mediaverse die Audiodaten selbst vom Laufwerk.
4. **Mediathek** für Ordner auf dem eigenen Computer, aufgeteilt in **Audio** (*Titel*, *Alben*,
   *Interpreten*, *Zuletzt hinzugefügt*) und **Video** (*Alle Videos* mit Vorschaubildern,
   *Zuletzt hinzugefügt*); Suche, Sortierung, Wiedergabezähler, eigene Wiedergabelisten mit M3U-Export.
5. **Konvertieren** von Audio- und Videodateien mit ffmpeg: nach MP3, M4A (AAC), Ogg Vorbis, Opus,
   FLAC und WAV (bei Videos wird der Ton extrahiert) sowie nach MP4 (H.264 oder H.265), MKV und
   WebM, wahlweise verkleinert auf 2160p/1080p/720p/480p, in drei Qualitätsstufen. „Nur Container
   wechseln“ packt Videos ohne Neukodierung nach MP4/MKV um. Dateien kommen per Dialog, Drag & Drop
   oder „Konvertieren …“ im Kontextmenü der Mediathek; Aufträge laufen nacheinander im Hintergrund.
6. **Radio und Fernsehen** über frei zugängliche Streams:
   * Radio: über 40 000 Sender aus dem freien Verzeichnis [radio-browser.info](https://www.radio-browser.info)
     und der [Kodinerds-Liste](https://github.com/jnk22/kodinerds-iptv), filterbar nach Land, Genre und Name, mit Anzeige des laufenden Titels. Dazu Sammlungen:
     Hochschulradios (z. B. Radio Q), Lokalradios NRW (z. B. Antenne Münster), Landes- und
     Regionalprogramme, Irland, Vereinigtes Königreich sowie Studentenradios UK & Irland.
   * TV: frei empfangbare Live-Streams nach Land oder Kategorie aus den öffentlichen Listen von
     [iptv-org](https://github.com/iptv-org/iptv), [Free-TV](https://github.com/Free-TV/IPTV) und
     [Kodinerds](https://github.com/jnk22/kodinerds-iptv),
     dazu die offiziellen Livestreams der SRG (SRF, RTS, RSI – nur in der Schweiz) und SAT.1 (sofern der
     Stream des Weiterverbreiters erreichbar ist); eigene M3U-Listen
     und Sender-URLs möglich.
   * **Ein Eintrag pro Sender:** Alle Streams eines Senders – aus verschiedenen Listen, in
     verschiedenen Qualitäten oder als regionale Varianten (z. B. die WDR-Lokalzeiten) – stehen unter
     einem Eintrag, der sich aufklappen lässt. Zusammengefasst wird nur, was wirklich zusammengehört:
     gleicher Name abgesehen von Qualitätsangaben wie „HD“ oder „(720p)“ im selben Land, oder dieselbe
     Kanal-ID der Senderlisten; BBC One/BBC Two oder WDR 3/WDR 5 bleiben getrennt. Ein Klick spielt
     den **Standard-Stream** (wählbar im Kontextmenü, mit Häkchen markiert); läuft er nicht, schaltet
     Mediaverse automatisch auf die übrigen Streams um. Sender und einzelne Streams lassen sich
     **ausblenden** und unter Einstellungen → **Sender** wieder einblenden. Radiosender, die in diesen Listen auftauchen, werden erkannt und
     standardmäßig ausgeblendet („Radiosender anzeigen“); Streams ohne Bild laufen automatisch
     über die Audio-Wiedergabe.
   * **Mitschnitte** von Radio- und TV-Sendern ohne Qualitätsverlust (Taste R), auch mehrere
     gleichzeitig und unabhängig von der Wiedergabe.
   * **Programmführer (EPG)** im XMLTV-Format: „Jetzt läuft“ in der Senderliste, „Jetzt/Danach“
     in der Wiedergabe und eine Programmübersicht. Standardquellen für DE, AT, CH, UK und IE
     (epgshare01), EPG-Adressen aus M3U-Listen (`x-tvg-url`) und eigene Quellen.
   * Favoriten für Radio- und TV-Sender.
7. **Mediatheken & Portale:** über 40 Angebote, nach Regionen geordnet –
   * International: YouTube, **Twitch** (Livestreams, Videos, Clips), Dailymotion, Vimeo, Kick, Internet
     Archive, PeerTube, SoundCloud, Mixcloud
   * Deutschland: ARD Mediathek, ZDF Mediathek, ARD Sounds, 3sat, ARTE, phoenix, KiKA
   * Österreich & Schweiz: ORF ON, Play SRF, Play RTS, Play RSI, Play Suisse
   * Westeuropa: NPO Start, VRT MAX, france.tv, TV5MONDEplus, BBC iPlayer, BBC Sounds
   * Süd-, Nord-, Mittel- und Osteuropa: RaiPlay, RTVE Play, RTP Play, ERTFLIX, SVT Play, NRK TV, DRTV,
     Yle Areena, ČT iVysílání, TVP VOD
   * Übersee: PBS, CBC Gem, ABC iview, SBS On Demand

   Die Portale werden in der App angezeigt; „In Mediaverse abspielen“ übernimmt die geöffnete Sendung in
   den eigenen Player (Warteschlange, Bild-in-Bild, Vollbild). Die **übergreifende Suche** durchsucht auf
   einmal die Mediatheken von ARD, ZDF, ORF, SRF, 3sat, ARTE, KiKA, phoenix u. a. (über
   [MediathekViewWeb](https://mediathekviewweb.de)), YouTube, Dailymotion, das Internet Archive und
   PeerTube; Treffer laufen per Doppelklick. **Herunterladen** lassen sich geöffnete Sendungen und
   Suchtreffer als Video (MP4) oder nur als Ton (M4A), mit Fortschrittsanzeige in der Seitenleiste und
   wahlweise direkt in die Mediathek. Grundlage ist [yt-dlp](https://github.com/yt-dlp/yt-dlp);
   Electron dient dabei als JavaScript-Laufzeit für YouTube.

Helles und dunkles Erscheinungsbild, standardmäßig wie im System eingestellt:

![Helles Design](docs/screenshots/hell.png)

## Aufbau

Chromium – und damit Electron – kann weder DVDs, Blu-rays und CDs lesen noch viele gängige
Formate abspielen (AVI, WMV/WMA, AC3/DTS-Ton, MPEG-2 …). Deshalb besteht die App aus zwei Teilen:

```
┌──────────────────────── Electron ────────────────────────┐
│ Oberfläche (HTML/CSS/JS)            <video>-Element       │
│  Mediathek · Disc · Radio · TV      ▲ direkt (MP4/WebM)   │
│  Warteschlange · Player-Leiste       ▲ hls.js (TV-Streams)│
│                                      ▲ Live-Umwandlung    │
└──────────────┬───────────────────────┼────────────────────┘
               │ HTTP + Ereignisse (nur 127.0.0.1, mit Token)
┌──────────────▼───────────────────────┴────────────────────┐
│ Python-Backend                                            │
│  Mediathek (SQLite) · Laufwerke · CD-Inhaltsverzeichnis    │
│  MusicBrainz · Rippen · Radio-/TV-Verzeichnisse            │
│  Portale/Suche (yt-dlp)                                    │
│  libmpv: Audio-Wiedergabe (Musik, CD, Radio)               │
│  libmpv/ffmpeg: Video → fragmentiertes MP4 (H.264/AAC)     │
└───────────────────────────────────────────────────────────┘
```

* **Audio** (Musik, Audio-CD, Radio) spielt das Backend direkt mit libmpv ab – alle Formate,
  lückenlose Übergänge.
* **Video** zeigt die Oberfläche im `<video>`-Element:
  * direkt, wenn Chromium das Format kann (MP4/WebM mit H.264/VP9/AV1),
  * über **hls.js** bei HLS-Streams (die meisten TV-Sender),
  * sonst über die **Live-Umwandlung** des Backends: libmpv wandelt die Quelle (auch `dvd://`
    und `bd://`) fortlaufend in fragmentiertes MP4 um; Untertitel werden dabei eingebrannt.
    Ist das Video bereits H.264 und nur der Ton inkompatibel, packt ffmpeg (falls installiert)
    nur um, ohne das Bild neu zu kodieren. Kann der Browser das umgepackte Video nicht abspielen,
    wird es vollständig neu kodiert.

```
electron/            Hauptprozess (startet Backend, Fenster, Menü, Dateidialoge) und Preload
renderer/            Oberfläche: index.html, css/, js/ (Player, Seiten, Bausteine)
mediaverse/core/     Mediathek, Laufwerke, CD/MusicBrainz, CD-Sektorleser, Rippen, Radio/TV, EPG,
                     Portale und Suche
assets/              App-Symbol (icon.svg als Quelle, icon.png für die Pakete)
mediaverse/server/   HTTP-API, Audio-Engine, Video-Analyse, Live-Umwandlung und Konvertieren
packaging/           PyInstaller-Build des Backends
tests/               pytest (Backend) und tests/e2e/smoke.js (Electron-App mit Playwright)
```

## Entwicklung starten

Voraussetzungen: **Node.js 22+**, **Python 3.11+** und **libmpv**. Optional, aber empfohlen:
**ffmpeg** (Video-Vorschaubilder, schnelleres Umpacken von H.264-Videos).

### Linux

```bash
sudo apt install python3-venv libmpv2 ffmpeg
```

Fedora: `sudo dnf install mpv-libs ffmpeg`. Für kopiergeschützte DVDs zusätzlich `libdvdcss2`,
für fehlerkorrigierendes Rippen `cdparanoia`.

### macOS

```bash
brew install python node mpv ffmpeg
```

### Windows

Python und Node.js von python.org bzw. nodejs.org installieren. libmpv herunterladen, z. B. ein
`mpv-dev-x86_64-….7z` von
[sourceforge.net/projects/mpv-player-windows/files/libmpv](https://sourceforge.net/projects/mpv-player-windows/files/libmpv/),
und die enthaltene `libmpv-2.dll` in den Projektordner (neben `package.json`) legen.

### Starten (alle Systeme)

```bash
pip install -r requirements.txt
```

```bash
npm install
```

```bash
npm start
```

Electron startet das Python-Backend automatisch (`python -m mediaverse.server`). Ein anderer
Python-Interpreter lässt sich über die Umgebungsvariable `MEDIAVERSE_PYTHON` wählen.

## Installationspakete bauen

```bash
pip install pyinstaller
```

```bash
npm run build:backend
```

```bash
npm run dist
```

`build:backend` erzeugt das eigenständige Backend in `dist-backend/` (unter Windows und macOS
inklusive libmpv, sofern gefunden oder per `python packaging/build_backend.py --libmpv PFAD`
angegeben). `dist` packt alles mit electron-builder in `dist/`: Windows-Installer (NSIS) und ZIP,
macOS-DMG und ZIP, Linux-AppImage und DEB.

Über **Actions → CI → Run workflow** baut GitHub die Pakete für alle drei Systeme. Für Windows
muss dazu die Repository-Variable `LIBMPV_WINDOWS_URL` auf ein `mpv-dev-x86_64-*.7z`-Archiv zeigen.
Die Pakete sind nicht signiert; macOS und Windows zeigen beim ersten Start daher eine Warnung.

## Bedienung

| Taste | Funktion |
|---|---|
| Leertaste | Wiedergabe / Pause |
| ← / → | 10 Sekunden zurück / vor |
| Strg/⌘ + ← / → | Vorheriger / nächster Titel |
| Strg/⌘ + ↑ / ↓ | Lauter / leiser |
| M | Stumm |
| F, F11, Doppelklick aufs Video | Vollbild (Esc beendet) |
| P | Bild-in-Bild ein/aus |
| R | Mitschnitt des aktuellen Senders starten/beenden |
| Bild ↑ / Bild ↓ | Vorheriges / nächstes Kapitel |
| Strg/⌘ + O / U | Datei / Stream-URL öffnen |
| Strg/⌘ + F | Suchen |
| F5 | Mediathek aktualisieren |
| Strg/⌘ + 1 … 8 | Wiedergabe, Audio, Video, Disc, Konvertieren, Radio, Fernsehen, Mediatheken & Portale |
| → / ← (Senderliste) | Streams eines Senders auf-/zuklappen |

Medientasten der Tastatur werden ebenfalls unterstützt. Dateien, Ordner und URLs können beim
Start übergeben oder ins Fenster gezogen werden.

Daten (Mediathek, Einstellungen, Cover-Cache) liegen unter `%APPDATA%\Mediaverse` (Windows),
`~/Library/Application Support/Mediaverse` (macOS) bzw. `~/.local/share/mediaverse` (Linux).

Das App-Symbol wird aus `assets/icon.svg` erzeugt (`node packaging/render_icon.js`, benötigt
Playwright mit Chromium).

## Hinweise und Grenzen

* **Kopierschutz:** Kommerzielle DVDs benötigen meist `libdvdcss`, Blu-rays `libaacs` samt
  Schlüsseldatei. Diese Bibliotheken werden nicht mitgeliefert; bitte die jeweils geltende
  Rechtslage beachten. Das Rippen ist für eigene CDs im Rahmen der Privatkopie gedacht.
* **DVD-/Blu-ray-Menüs** werden nicht angezeigt; der Hauptfilm startet automatisch, weitere
  Titel und Kapitel sind wählbar.
* **Umgewandelte Videos** (z. B. MKV mit AC3-Ton, DVDs) benötigen Rechenleistung für die
  H.264-Kodierung. Bilder größer als Full HD werden dabei auf 1920 Pixel Breite verkleinert.
  Beim Spulen in nicht gepufferte Bereiche startet die Umwandlung an der neuen Stelle neu.
  Der Encoder wird automatisch gewählt (libx264, sonst VideoToolbox/Media Foundation/NVENC/QSV/AMF,
  zuletzt ffmpeg); H.264-Streams werden ohne Neukodierung umverpackt.
* **Fehlerprotokoll:** Hilfe → „Fehlerprotokoll anzeigen“ öffnet `mediaverse.log` im
  Datenordner (u. a. mit den Ursachen fehlgeschlagener Umwandlungen).
* **Streams:** Senderlisten stammen aus Community-Verzeichnissen. Einzelne Streams können
  zeitweise offline oder geografisch eingeschränkt sein. Radio-Sammlungen werden per Namenssuche
  aufgelöst; Sender, die im Verzeichnis fehlen, erscheinen nicht.
* **Videoportale und Mediatheken** ändern ihre Seiten regelmäßig; dann muss yt-dlp aktualisiert
  werden. Inhalte mit Kopierschutz (DRM, z. B. große Teile von NPO Start) lassen sich nicht abspielen.
  Viele ausländische Mediatheken sind nur im jeweiligen Land abrufbar (BBC iPlayer, RaiPlay, SVT Play,
  PBS, ABC iview …), einige verlangen eine kostenlose Anmeldung. Die übergreifende Suche umfasst nur
  Quellen mit frei zugänglicher Suchschnittstelle (Twitch und die ausländischen Mediatheken nicht).
* **Private Sender** (SAT.1, ProSieben, sixx, SAT.1 Gold …) bieten selbst keine frei zugänglichen
  Livestreams an (nur über Joyn mit Anmeldung und Kopierschutz). Die Einträge in den Community-Listen
  stammen von Weiterverbreitern, z. B. den Teststreams des slowakischen Kabelnetzbetreibers Antik, und
  können jederzeit verschwinden. Mitschnitte sind nur für den privaten Gebrauch gestattet.
* **Programmführer:** Die Daten stammen aus Community-Quellen; nicht jeder Sender ist enthalten.
  Für Radiosender gibt es kaum EPG-Daten – angezeigt wird dort vor allem der laufende Titel.
* **Getestet** ist die App automatisiert unter Linux: Wiedergabe von Musik, direkt
  abspielbaren und umgewandelten Videos, Untertiteln, HLS- und Audio-Streams, einer
  DVD-Ordnerstruktur samt Kapitelsprung, Rippen in alle Formate, Mediathek und
  Wiedergabelisten, Bild-in-Bild, EPG mit lokalen XMLTV-Daten und eine simulierte Audio-CD mit
  30 Titeln (Anzeige, Wiedergabe, Rippen), auch als fertig gepackte App. Das direkte Lesen von
  CD-Sektoren ist mit simulierten Daten getestet, aber nicht mit einem echten Laufwerk. Die Laufwerkserkennung für Windows und
  macOS ist implementiert, aber ohne physisches Laufwerk nicht automatisiert getestet.

## Tests

```bash
pip install pytest
```

```bash
python -m pytest
```

```bash
xvfb-run -a npm run test:e2e
```

Der zweite Befehl startet die echte Electron-App und spielt erzeugte Testmedien ab (benötigt
ffmpeg und libmpv; `xvfb-run` nur unter Linux ohne Bildschirm; mit `dvdauthor` wird zusätzlich
eine DVD getestet). Mit `SCREENSHOT_DIR=…` entstehen Bildschirmfotos aller Seiten, mit
`E2E_EXECUTABLE=dist/linux-unpacked/mediaverse` wird die fertig gepackte App geprüft.
