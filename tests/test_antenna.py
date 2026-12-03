"""DAB+ (welle-cli) und DVB-T2 (Kanallisten, Netzwerk-Tuner)."""

import json
import sys
from pathlib import Path

import pytest

from mediaverse.core import antenna, streams

FAKE = Path(__file__).parent / "fixtures" / "fake_welle_cli.py"


@pytest.mark.skipif(sys.platform == "win32", reason="Testskript mit Shebang")
def test_dab_scan_and_play_with_welle_cli(tmp_path, monkeypatch):
    import subprocess
    trace = tmp_path / "welle.log"
    monkeypatch.setenv("FAKE_WELLE_LOG", str(trace))
    # das Testskript mit demselben Python starten wie den Test (nicht über die Shebang-Zeile)
    rx = antenna.DabReceiver(tmp_path / "dab.json", lambda k, d="": str(FAKE) if k == "welle_cli_path" else d,
                             popen=lambda cmd, **kw: subprocess.Popen([sys.executable, *cmd], **kw), wait=1.2)
    assert rx.tool() == str(FAKE)
    rx.scan(["5A", "5C", "11D"])
    import time
    deadline = time.monotonic() + 30
    while rx.scan_state["running"] and time.monotonic() < deadline:
        time.sleep(0.2)
    assert rx.scan_state["error"] == "", trace.read_text() if trace.exists() else "kein Protokoll"
    assert [(s["name"], s["channel"], s["sid"]) for s in rx.stations] == [
        ("ANTENNE BAYERN", "11D", "0x1001"), ("Deutschlandfunk", "5C", "0xd210"), ("Dlf Kultur", "5C", "0xd220")]
    assert rx.stations[1]["ensemble"] == "DR Deutschland"
    assert json.loads((tmp_path / "dab.json").read_text())[0]["name"] == "ANTENNE BAYERN"
    assert not rx.running()                                   # nach dem Suchlauf beendet
    try:
        url = rx.play_url("5C", "0xd220")
        assert url.endswith("/mp3/0xd220") and rx.channel == "5C"
        assert rx.now_playing("0xd220") == "Konzert am Abend"
        rx.play_url("11D", "0x1001")                          # Kanalwechsel ohne Neustart
        assert rx.channel == "11D" and rx.now_playing("0x1001").startswith("Queen")
    finally:
        rx.stop()


def test_dab_without_tool(tmp_path, monkeypatch):
    monkeypatch.setattr(antenna.shutil, "which", lambda name: None)
    rx = antenna.DabReceiver(tmp_path / "dab.json", lambda k, d="": "/gibt/es/nicht" if k == "welle_cli_path" else d)
    if rx.tool() is None:
        with pytest.raises(RuntimeError, match="welle-cli"):
            rx.start("5C")


VDR = """Das Erste HD;ARD:474000:B8C23D12G19M10S1T16Y0:T:27500:5121=36:5122=deu@3,5123=mis@3:5124:0:11100:8468:11:0
ZDF HD;ZDFmobil:490000:B8C23D12G19M10S1T16Y0:T:27500:6121=36:6122=deu@3:6124:0:11110:8468:12:0
RTL HD;freenet TV:538000:B8C23D12G19M10S1T16Y0:T:27500:1281=36:1282=deu@3:0:1801,1802:12101:8468:14:0
Deutschlandfunk;ARD:474000:B8C23D12G19M10S1T16Y0:T:27500:0:5132=deu@3:0:0:11160:8468:11:0
"""


def test_channels_conf_vdr(tmp_path):
    st = antenna.parse_channels_conf(VDR, "/x/channels.conf")
    assert [(s["name"], s["kind"], s["encrypted"], s["group"]) for s in st] == [
        ("Das Erste HD", "tv", False, "ARD"), ("ZDF HD", "tv", False, "ZDFmobil"),
        ("RTL HD", "tv", True, "freenet TV"), ("Deutschlandfunk", "radio", False, "ARD")]
    assert st[0]["url"] == "dvb://Das Erste HD" and st[0]["options"] == {"dvbin-file": "/x/channels.conf"}
    src = tmp_path / "import.conf"
    src.write_text(VDR)
    tuner = antenna.DvbTuner(tmp_path)
    assert tuner.import_conf(str(src)) == 4
    assert (tmp_path / "channels.conf").read_text() == VDR
    assert antenna.DvbTuner(tmp_path).stations[0]["options"]["dvbin-file"] == str(tmp_path / "channels.conf")


def test_channels_conf_zap():
    st = antenna.parse_channels_conf("Das Erste:474000000:INVERSION_AUTO:BANDWIDTH_8_MHZ:FEC_AUTO:FEC_AUTO:"
                                     "QAM_AUTO:TRANSMISSION_MODE_AUTO:GUARD_INTERVAL_AUTO:HIERARCHY_NONE:5121:5122:11100\n",
                                     "c.conf")
    assert st[0]["name"] == "Das Erste" and st[0]["kind"] == "tv"


def test_w_scan2_scan(tmp_path, monkeypatch):
    monkeypatch.setattr(antenna, "find_scanner", lambda: "/usr/bin/w_scan2")
    calls = []

    class Res:
        stdout, stderr = VDR, ""

    tuner = antenna.DvbTuner(tmp_path, run=lambda cmd, **kw: calls.append(cmd) or Res())
    tuner.scan("de")
    import time
    while tuner.scan_state["running"]:
        time.sleep(0.05)
    assert calls[0][:4] == ["/usr/bin/w_scan2", "-ft", "-c", "DE"]
    assert tuner.scan_state == {"running": False, "error": "", "found": 4}


def test_network_tuners(tmp_path):
    lineup = [{"GuideNumber": "1", "GuideName": "Das Erste HD", "URL": "http://10.0.0.5:5004/auto/v1"},
              {"GuideNumber": "40", "GuideName": "RTL", "URL": "http://10.0.0.5:5004/auto/v40", "DRM": 1},
              {"GuideNumber": "101", "GuideName": "Dlf", "URL": "http://10.0.0.5:5004/auto/v101", "AudioOnly": 1}]
    tuner = antenna.DvbTuner(tmp_path)
    seen = []
    assert tuner.add_network("hdhomerun", "10.0.0.5",
                             http=lambda url, **kw: seen.append(url) or json.dumps(lineup).encode()) == 3
    assert seen == ["http://10.0.0.5/lineup.json"]
    assert [(s["name"], s["kind"], s["encrypted"]) for s in tuner.stations] == [
        ("Das Erste HD", "tv", False), ("RTL", "tv", True), ("Dlf", "radio", False)]

    assert antenna.tvheadend_playlist("raspberrypi") == "http://raspberrypi:9981/playlist/channels.m3u"
    assert antenna.tvheadend_playlist("http://u:p@tv.local:9981") == "http://u:p@tv.local:9981/playlist/channels.m3u"
    m3u = streams.stations_from_m3u('#EXTM3U\n#EXTINF:-1 tvg-id="ard",Das Erste\nhttp://tv.local:9981/stream/channelid/1\n')
    assert tuner.add_network("tvheadend", "tv.local", fetch_m3u=lambda url: (m3u, [])) == 1
    assert {s["source"] for s in tuner.stations} == {"hdhomerun", "tvheadend"}
    tvh = next(s for s in tuner.sources if s["kind"] == "tvheadend")
    assert tvh["epg"] == "http://tv.local:9981/xmltv/channels"
    tuner.remove_source("hdhomerun:10.0.0.5")
    assert [s["source"] for s in antenna.DvbTuner(tmp_path).stations] == ["tvheadend"]
