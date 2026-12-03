"""Programmführer (XMLTV) und Sender-Sammlungen."""

import gzip
import time
from datetime import datetime, timezone

from mediaverse.core import epg, streams
from mediaverse.core.streams import Station


def xmltv_time(ts):
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y%m%d%H%M%S +0000")


def sample_xmltv(now):
    def prog(ch, start, stop, title):
        return (f'<programme start="{xmltv_time(start)}" stop="{xmltv_time(stop)}" channel="{ch}">'
                f'<title lang="de">{title}</title><desc>Beschreibung {title}</desc></programme>')
    progs = [
        prog("Das.Erste.de", now - 1800, now + 900, "Tagesschau"),
        prog("Das.Erste.de", now + 900, now + 5400, "Tatort"),
        prog("Das.Erste.de", now - 10 * 86400, now - 9 * 86400, "Alt"),          # außerhalb des Fensters
        prog("ZDF.de", now - 600, now + 600, "heute"),
        prog("BBC.One.uk", now - 60, now + 3600, "EastEnders"),
    ]
    xml = ('<?xml version="1.0" encoding="UTF-8"?><tv>'
           '<channel id="Das.Erste.de"><display-name>Das Erste</display-name></channel>'
           '<channel id="ZDF.de"><display-name>ZDF</display-name></channel>'
           '<channel id="BBC.One.uk"><display-name>BBC One</display-name></channel>'
           + "".join(progs) + "</tv>")
    return gzip.compress(xml.encode("utf-8"))


def test_parse_time_with_offset():
    assert epg.parse_time("20261203201500 +0100") == datetime(2026, 12, 3, 19, 15, tzinfo=timezone.utc).timestamp()


def test_store_matches_ids_and_names_and_caches(tmp_path):
    now = time.time()
    calls = []
    store = epg.EpgStore(tmp_path, downloader=lambda url: calls.append(url) or sample_xmltv(now))
    store.load("https://epg.example/de.xml.gz")
    # iptv-org-ID mit Qualitätszusatz ↔ epgshare-ID
    info = store.now_next("DasErste.de@SD", "Das Erste HD", now)
    assert info["now"]["title"] == "Tagesschau" and info["next"]["title"] == "Tatort"
    # nur über den Namen
    assert store.now_next("", "ZDF HD", now)["now"]["title"] == "heute"
    assert store.now_next("", "BBC One", now)["now"]["title"] == "EastEnders"
    assert store.now_next("", "Unbekannter Sender", now) is None
    assert [p["title"] for p in store.schedule("Das.Erste.de")["programmes"]] == ["Tagesschau", "Tatort"]
    # zweiter Start: aus dem Zwischenspeicher, ohne erneuten Download
    store2 = epg.EpgStore(tmp_path, downloader=lambda url: (_ for _ in ()).throw(AssertionError("Download")))
    store2.load("https://epg.example/de.xml.gz")
    assert store2.now_next("", "Das Erste", now)["now"]["title"] == "Tagesschau"
    assert calls == ["https://epg.example/de.xml.gz"]


def test_ensure_loads_in_background(tmp_path):
    now = time.time()
    store = epg.EpgStore(tmp_path, downloader=lambda url: sample_xmltv(now))
    done = []
    store.ensure(["u1"], on_done=lambda url, err: done.append((url, err)))
    for _ in range(100):
        if done:
            break
        time.sleep(0.05)
    assert done == [("u1", None)]
    assert store.ensure(["u1"]) == []          # bereits geladen


def test_m3u_epg_header():
    text = '#EXTM3U x-tvg-url="https://a.example/epg.xml.gz,https://b.example/e.xml"\n#EXTINF:-1,X\nhttp://x/1\n'
    assert streams.m3u_epg_urls(text) == ["https://a.example/epg.xml.gz", "https://b.example/e.xml"]


def test_free_tv_filter_and_merge():
    text = ('#EXTM3U\n#EXTINF:-1 group-title="Germany" tvg-id="DasErste.de",Das Erste\nhttps://a/1.m3u8\n'
            '#EXTINF:-1 group-title="UK",BBC One\nhttps://b/1.m3u8\n'
            '#EXTINF:-1 group-title="Ireland",RTÉ One\nhttps://c/1.m3u8\n')
    stations = streams.stations_from_m3u(text)
    de = streams.filter_free_tv(stations, streams.FREE_TV_GROUPS["de"])
    assert [s.name for s in de] == ["Das Erste"] and de[0].epg_id == "DasErste.de"
    assert [s.name for s in streams.filter_free_tv(stations, streams.FREE_TV_GROUPS["uk"])] == ["BBC One"]
    merged = streams.merge_stations(de, [Station("Das Erste HD", "https://other/x.m3u8"), Station("ZDF", "https://z")])
    assert [s.name for s in merged] == ["Das Erste", "ZDF"]


class FakeRadioBrowser:
    def __init__(self):
        self.catalog = [
            Station("Radio Queen", "https://q/1", popularity=900), Station("Radio Q 90,9", "https://q/2", popularity=5),
            Station("Antenne Münster 95,4", "https://am/1", popularity=50),
            Station("Kanal C", "https://kc/1", tags="hochschulradio"),
            Station("Campus X", "https://cx/1", tags="campusradio", popularity=3),
        ]

    def search(self, name="", country="", tag="", limit=200):
        res = self.catalog
        if name:
            res = [s for s in res if name.lower().split()[0] in s.name.lower()]
        if tag:
            res = [s for s in res if tag in s.tags]
        return [Station(**s.to_dict()) for s in res]


def test_collection_resolves_names_and_tags():
    col = streams.Collection("t", "Test", "DE", ("Radio Q", "Antenne Münster", "Gibt es nicht"),
                             ("hochschulradio", "campusradio"))
    result = streams.fetch_collection(FakeRadioBrowser(), col)
    assert [s.name for s in result] == ["Radio Q 90,9", "Antenne Münster 95,4", "Campus X", "Kanal C"]
    assert all(s.group == "Test" for s in result)


def test_builtin_collections_cover_requested_regions():
    cols = streams.RADIO_COLLECTIONS
    assert "Radio Q" in cols["de-campus"].names and "Antenne Münster" in cols["de-local-nrw"].names
    assert cols["ie"].country == "IE" and cols["uk"].country == "GB"


def test_free_tv_markers_and_youtube_entries():
    text = ('#EXTM3U\n#EXTINF:-1 tvg-id="ZDF.de" group-title="Germany",ZDF Ⓖ\nhttps://z/1.m3u8\n'
            '#EXTINF:-1 group-title="Germany",Sender Ⓢ\nhttps://s/1.m3u8\n'
            '#EXTINF:-1 group-title="Germany",Kanal Ⓨ\nhttps://www.youtube.com/@kanal/live\n')
    stations = streams.stations_from_m3u(text)
    assert [(s.name, s.tags) for s in stations] == [
        ("ZDF", "Germany, Geoblocking"), ("Sender", "Germany, nicht rund um die Uhr")]
