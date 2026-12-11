"""Programme guide (XMLTV) and station collections."""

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
        prog("Das.Erste.de", now - 10 * 86400, now - 9 * 86400, "Alt"),          # outside the time window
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
    # iptv-org ID with quality suffix ↔ epgshare ID
    info = store.now_next("DasErste.de@SD", "Das Erste HD", now)
    assert info["now"]["title"] == "Tagesschau" and info["next"]["title"] == "Tatort"
    # by name only
    assert store.now_next("", "ZDF HD", now)["now"]["title"] == "heute"
    assert store.now_next("", "BBC One", now)["now"]["title"] == "EastEnders"
    assert store.now_next("", "Unbekannter Sender", now) is None
    assert [p["title"] for p in store.schedule("Das.Erste.de")["programmes"]] == ["Tagesschau", "Tatort"]
    # second start: from the cache, without downloading again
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
    assert store.ensure(["u1"]) == []          # already loaded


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
    merged = streams.merge_stations(de, [Station("Das Erste HD", "https://other/x.m3u8", "tv", user_agent="UA"),
                                         Station("ZDF", "https://z", "tv")])
    assert [s.name for s in merged] == ["Das Erste", "ZDF"]
    # the stream of the later list is kept as alternative instead of being dropped
    assert merged[0].alternatives == [{"url": "https://other/x.m3u8", "user_agent": "UA", "referrer": ""}]


def test_tv_country_prefers_iptv_org_and_keeps_free_tv_as_alternative(monkeypatch):
    """As in the first versions, iptv-org's stream plays; Free-TV's (often geo-blocked) is the fallback."""
    monkeypatch.setattr(streams, "fetch_iptv_org_country", lambda code: [
        Station("Das Erste", "https://daserste/int/master.m3u8", "tv", country="de"),
        Station("ZDFneo", "https://a/zdfneo.m3u8", "tv", country="de"),
        Station("ZDFneo", "https://b/zdfneo.m3u8", "tv", country="de")])
    monkeypatch.setattr(streams, "fetch_free_tv", lambda code: [
        Station("Das Erste HD", "https://daserste/de/master.m3u8", "tv", country="de", tags="Geoblocking"),
        Station("Phoenix", "https://phoenix.m3u8", "tv", country="de")])
    monkeypatch.setattr(streams, "fetch_kodinerds", lambda kind, code="": [
        Station("Das Erste HD", "https://kodinerds/daserste.m3u8", "tv", country="de", source="Kodinerds")])
    monkeypatch.setattr(streams, "probe_candidates", lambda code, present: [])
    st = {s.name: s for s in streams.fetch_tv_country("de")}
    # all three streams of Das Erste, iptv-org first
    assert [x["url"] for x in st["Das Erste"].streams] == [
        "https://daserste/int/master.m3u8", "https://daserste/de/master.m3u8", "https://kodinerds/daserste.m3u8"]
    assert st["Das Erste"].url == "https://daserste/int/master.m3u8"
    assert [a["url"] for a in st["Das Erste"].alternatives] == ["https://daserste/de/master.m3u8",
                                                                 "https://kodinerds/daserste.m3u8"]
    assert st["ZDFneo"].url == "https://a/zdfneo.m3u8" and st["ZDFneo"].alternatives[0]["url"] == "https://b/zdfneo.m3u8"
    assert "Phoenix" in st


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


def test_srg_livestreams_and_resolve():
    import json

    import pytest

    lists = {
        "srf": {"mediaList": [{"title": "SRF 1", "urn": "urn:srf:video:1"}, {"title": "SRF zwei", "urn": "urn:srf:video:2"}]},
        "rts": {"mediaList": [{"title": "RTS 2", "urn": "urn:rts:video:2", "imageUrl": "https://img/rts2"}]},
        "rsi": {"mediaList": []},
    }
    comps = {
        "urn:srf:video:2": {"chapterUrn": "urn:srf:video:2", "chapterList": [{"urn": "urn:srf:video:2", "resourceList": [
            {"protocol": "DASH", "url": "https://x/manifest.mpd", "drmList": [{"type": "WIDEVINE"}]},
            {"protocol": "HLS", "quality": "SD", "url": "https://srf/sd.m3u8"},
            {"protocol": "HLS", "quality": "HD", "url": "https://srf/hd.m3u8?x=1", "tokenType": "AKAMAI"}]}]},
        "urn:rts:video:2": {"chapterList": [{"urn": "urn:rts:video:2", "blockReason": "GEOBLOCK", "resourceList": []}]},
        "urn:srf:video:1": {"chapterList": [{"urn": "urn:srf:video:1", "resourceList": [
            {"protocol": "HLS", "url": "https://srf/drm.m3u8", "drmList": [{"type": "FAIRPLAY"}]}]}]},
    }

    def fake_get(url):
        if "mediaList" in url:
            return json.dumps(lists[url.split("/2.0/")[1].split("/")[0]]).encode()
        if "akahd/token" in url:
            return json.dumps({"token": {"authparams": "hdnts=abc"}}).encode()
        urn = url.split("byUrn/")[1].removesuffix(".json")
        return json.dumps(comps[urn]).encode()

    stations = streams.fetch_srg_livestreams(get=fake_get)
    assert [(s.name, s.url) for s in stations] == [
        ("SRF 1", "srg:urn:srf:video:1"), ("SRF zwei", "srg:urn:srf:video:2"), ("RTS 2", "srg:urn:rts:video:2")]
    assert streams.resolve_srg("urn:srf:video:2", get=fake_get) == "https://srf/hd.m3u8?x=1&hdnts=abc"
    with pytest.raises(PermissionError, match="nur in der Schweiz"):
        streams.resolve_srg("urn:rts:video:2", get=fake_get)
    with pytest.raises(PermissionError, match="Kopierschutz"):
        streams.resolve_srg("urn:srf:video:1", get=fake_get)


def test_radio_stations_in_tv_lists_are_recognised():
    cases = {
        ("Today FM", "https://live-bauerie.sharp-stream.com/TDAAC"): True,
        ("Radio Nova", "https://playerservices.streamtheworld.com/api/livestream-redirect/RADIONOVA.mp3"): True,
        ("BBC Radio 2", "https://lsn.lv/bbcradio.m3u8?station=bbc_radio_two"): True,
        ("Dankó Rádió", "https://icast.connectmedia.hu/4747/mr7.aac"): True,
        ("Radio Bremen", "https://rbhlslive.akamaized.net/hls/live/2020435/rbfs/master.m3u8"): False,
        ("Radio Ibiza", "https://str48.fluid.stream/RadioIbizaTV/livestream/playlist.m3u8"): False,
        ("Rai Radio 2 Visual Radio", "https://mediapolis.rai.it/relinker/x"): False,
        ("Radio RAM (1080p)", "https://x.cdn77.org/live/RadioRAM/playlist.m3u8"): False,
        ("Antena 3", "http://177.10.184.193:8000/play/a06a/index.m3u8"): False,
        ("Das Erste", "https://daserste.akamaized.net/master.m3u8"): False,
    }
    for (name, url), expected in cases.items():
        assert streams.looks_like_radio(name, url) is expected, name
    text = ('#EXTM3U\n#EXTINF:-1,Today FM\nhttps://live-bauerie.sharp-stream.com/TDAAC\n'
            '#EXTINF:-1,Das Erste\nhttps://daserste.akamaized.net/master.m3u8\n')
    st = streams.stations_from_m3u(text, "tv")
    assert [(s.name, s.kind, "Radio" in s.tags) for s in st] == [("Today FM", "radio", True), ("Das Erste", "tv", False)]


def test_candidates_only_when_reachable():
    ok = "https://dash4.antik.sk/live/test_sat_eins_tizen/playlist.m3u8"

    def get(url):
        if url == ok:
            return b"#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=1\nx.m3u8\n"
        raise OSError("404")

    found = streams.probe_candidates("de", [streams.Station("SAT.1 Gold", "u", "tv")], get=get)
    assert [(s.name, s.url, s.epg_id) for s in found] == [("SAT.1", ok, "SAT1.de@SD")]
    assert streams.probe_candidates("de", [streams.Station("Sat.1 (720p)", "u", "tv")], get=get) == []
    assert streams.probe_candidates("de", [], get=lambda u: (_ for _ in ()).throw(OSError())) == []
