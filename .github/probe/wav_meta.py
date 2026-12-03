"""Vorübergehende Prüfung: Welche WAV-Metadaten zeigt der Windows-Explorer an?"""
import json
import struct
import subprocess
import sys
import wave
from pathlib import Path

from mutagen.id3 import ID3, TALB, TCON, TDRC, TIT2, TPE1, TRCK
from mutagen.wave import WAVE

out = Path(sys.argv[1]).resolve()
out.mkdir(exist_ok=True)
FIELDS = {"INAM": "Über den Wolken", "IART": "Reinhard Mey", "IPRD": "Mädchen in Ängsten",
          "ICRD": "1974", "IGNR": "Chanson", "ITRK": "3", "IPRT": "3", "ICMT": "Test"}


def info_chunk(enc):
    body = b"INFO"
    for k, v in FIELDS.items():
        d = v.encode(enc, "replace") + b"\0"
        body += k.encode() + struct.pack("<I", len(d)) + d + (b"\0" if len(d) % 2 else b"")
    return b"LIST" + struct.pack("<I", len(body)) + body


def make(name, enc=None, id3=False, before=True):
    p = out / f"{name}.wav"
    with wave.open(str(p), "wb") as w:
        w.setnchannels(2); w.setsampwidth(2); w.setframerate(44100); w.writeframes(b"\0" * 44100 * 4)
    if id3:
        a = WAVE(str(p)); a.add_tags(); t = a.tags
        t.add(TIT2(encoding=1, text=FIELDS["INAM"])); t.add(TPE1(encoding=1, text=FIELDS["IART"]))
        t.add(TALB(encoding=1, text=FIELDS["IPRD"])); t.add(TDRC(encoding=1, text="1974"))
        t.add(TCON(encoding=1, text="Chanson")); t.add(TRCK(encoding=1, text="3/12"))
        a.save(v2_version=3)
    if enc:
        raw = p.read_bytes(); pos = 12; chunks = []
        while pos + 8 <= len(raw):
            cid, size = raw[pos:pos + 4], struct.unpack("<I", raw[pos + 4:pos + 8])[0]
            chunks.append((cid, raw[pos:pos + 8 + size + size % 2])); pos += 8 + size + size % 2
        body = b""
        for cid, c in chunks:
            if cid == b"data" and before:
                body += info_chunk(enc)
            body += c
        if not before:
            body += info_chunk(enc)
        p.write_bytes(b"RIFF" + struct.pack("<I", len(body) + 4) + b"WAVE" + body)


make("J_cp1252_id3_then_info", "cp1252", True, before=False)


def move_id3_last(name):
    p = out / f"{name}.wav"
    raw = p.read_bytes(); pos = 12; chunks = []
    while pos + 8 <= len(raw):
        cid, size = raw[pos:pos + 4], struct.unpack("<I", raw[pos + 4:pos + 8])[0]
        chunks.append((cid, raw[pos:pos + 8 + size + size % 2])); pos += 8 + size + size % 2
    body = b"".join(c for cid, c in chunks if cid != b"id3 ") + b"".join(c for cid, c in chunks if cid == b"id3 ")
    p.write_bytes(b"RIFF" + struct.pack("<I", len(body) + 4) + b"WAVE" + body)
    print(name, [cid for cid, _ in chunks if True])


make("K_cp1252_info_then_id3", "cp1252", True, before=False)
move_id3_last("K_cp1252_info_then_id3")

ps = r"""
$sh = New-Object -ComObject Shell.Application
$f = $sh.Namespace('%s')
$props = 'System.Title','System.Music.Artist','System.Music.AlbumTitle','System.Media.Year','System.Music.TrackNumber','System.Music.Genre','System.Comment'
foreach ($i in $f.Items()) {
  $vals = foreach ($p in $props) { $i.ExtendedProperty($p) }
  $codes = ($vals[0].ToCharArray() | ForEach-Object { [int]$_ }) -join ','
  Write-Output ($i.Name + ' | ' + ($vals -join ' | ') + ' | title-codes: ' + $codes)
}
""" % str(out)
r = subprocess.run(["powershell", "-NoProfile", "-Command",
                    "[Console]::OutputEncoding=[Text.Encoding]::UTF8;" + ps], capture_output=True, text=True,
                   encoding="utf-8")
print(r.stdout, r.stderr)
