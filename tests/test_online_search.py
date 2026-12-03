"""Übergreifende Suche in Mediatheken und Portalen (ohne Netz, mit nachgebildeten Antworten)."""

import json
import urllib.parse

from mediaverse.core import online, online_search


def fake(responses):
    calls = []

    def fetch(req):
        calls.append(req)
        for key, value in responses.items():
            if key in req.full_url:
                if isinstance(value, Exception):
                    raise value
                return json.dumps(value).encode()
        raise OSError("unerwartete Adresse " + req.full_url)
    fetch.calls = calls
    return fetch


MVW = {"result": {"results": [
    {"channel": "ZDF", "topic": "Terra X", "title": "Die Alpen", "timestamp": 1764000000, "duration": 2640,
     "url_video": "https://x/zdf.mp4", "url_video_hd": "https://x/zdf_hd.mp4", "url_website": "https://zdf.de/alpen"},
    {"channel": "ARD", "topic": "Tagesschau", "title": "20 Uhr", "timestamp": 1764000000, "duration": 900,
     "url_video": "https://x/master.m3u8", "url_website": "https://ardmediathek.de/x"},
    {"channel": "ORF", "title": "ohne Video"},
]}, "err": None}


def test_mediathek_results_play_directly():
    fetch = fake({"mediathekviewweb.de": MVW})
    res = online_search.search_mediathek("Alpen", fetch)
    req = fetch.calls[0]
    assert req.get_method() == "POST" and json.loads(req.data)["queries"][0]["query"] == "Alpen"
    assert [r["title"] for r in res] == ["Die Alpen", "20 Uhr"]
    first = res[0]
    assert first["url"] == "https://zdf.de/alpen" and first["subtitle"] == "ZDF · Terra X"
    assert first["stream"]["url"] == "https://x/zdf_hd.mp4" and first["duration"] == 2640
    assert res[1]["stream"]["protocol"].startswith("m3u8")


def test_other_sources_and_failures_are_independent():
    fetch = fake({
        "api.dailymotion.com": {"list": [{"id": "x8abc", "title": "Clip", "duration": 61, "owner.screenname": "Kanal",
                                          "url": "https://www.dailymotion.com/video/x8abc", "created_time": 1764000000}]},
        "archive.org": {"response": {"docs": [{"identifier": "night_of_the_living_dead", "title": "Night",
                                               "mediatype": "movies", "creator": ["Romero"], "date": "1968-10-01T00:00:00Z"}]}},
        "sepiasearch.org": {"data": [{"name": "Vortrag", "url": "https://tube.example/w/abc", "duration": 3600,
                                      "thumbnailPath": "/static/t.jpg", "account": {"displayName": "Uni", "host": "tube.example"},
                                      "publishedAt": "2026-01-02T10:00:00Z"}]},
        "mediathekviewweb.de": OSError("Zeitüberschreitung"),
    })
    res = online_search.search("Test", ["mediathek", "dailymotion", "archive", "peertube", "gibtsnicht"], fetch)
    assert list(res["results"]) == ["mediathek", "dailymotion", "archive", "peertube"]
    assert res["errors"] == {"mediathek": "Zeitüberschreitung"}
    assert res["results"]["dailymotion"][0]["url"] == "https://www.dailymotion.com/video/x8abc"
    arch = res["results"]["archive"][0]
    assert arch["url"] == "https://archive.org/details/night_of_the_living_dead" and arch["date"] == "01.10.1968"
    pt = res["results"]["peertube"][0]
    assert pt["thumbnail"] == "https://tube.example/static/t.jpg" and pt["subtitle"] == "Uni"
    dm = next(c.full_url for c in fetch.calls if "dailymotion" in c.full_url)
    assert urllib.parse.parse_qs(urllib.parse.urlparse(dm).query)["search"] == ["Test"]
    assert online_search.search("  ", None, fetch) == {"results": {}, "errors": {}}


def test_portals_have_groups_and_twitch_is_playable():
    keys = [p["key"] for p in online.PORTALS]
    assert len(keys) == len(set(keys)) and "twitch" in keys
    assert all(p.get("group") for p in online.PORTALS)
    for url in ("https://www.twitch.tv/somechannel", "https://www.twitch.tv/videos/1234567890",
                "https://clips.twitch.tv/FunnyClipName"):
        assert online.supported_site(url), url
