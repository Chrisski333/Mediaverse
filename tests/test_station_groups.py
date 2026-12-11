"""Grouping the streams of a station (streams.group_stations) and the extra sources."""

from mediaverse.core import streams
from mediaverse.core.streams import Station


def tv(name, url, epg_id="", country="de", source="iptv-org"):
    return Station(name, url, "tv", country=country, epg_id=epg_id, source=source)


def names(groups):
    return {g.name: [x["name"] for x in g.streams] for g in groups}


def test_quality_and_remarks_are_one_station():
    groups = streams.group_stations(
        [tv("ZDF (720p) [Geo-blocked]", "https://a"), tv("ZDF HD", "https://b"), tv("ZDF", "https://c")])
    assert names(groups) == {"ZDF": ["ZDF (720p) [Geo-blocked]", "ZDF HD", "ZDF"]}
    assert groups[0].url == "https://a" and [a["url"] for a in groups[0].alternatives] == ["https://b", "https://c"]


def test_different_stations_stay_apart():
    groups = streams.group_stations([
        tv("BBC One", "https://1", "BBCOne.uk@SD", "uk"), tv("BBC Two", "https://2", "BBCTwo.uk@SD", "uk"),
        tv("BBC One HD", "https://3", "", "uk"),
        tv("WDR 3", "https://4"), tv("WDR 5", "https://5"), tv("ZDF Event 1", "https://6"),
        tv("ZDF Event 10", "https://7")])
    assert names(groups) == {"BBC One": ["BBC One", "BBC One HD"], "BBC Two": ["BBC Two"], "WDR 3": ["WDR 3"],
                             "WDR 5": ["WDR 5"], "ZDF Event 1": ["ZDF Event 1"], "ZDF Event 10": ["ZDF Event 10"]}


def test_variants_with_the_same_channel_id():
    groups = streams.group_stations([
        tv("WDR Köln HD", "https://k", "WDRFernsehen.de@Koeln"),
        tv("WDR Aachen HD", "https://a", "WDRFernsehen.de@Aachen"),
        tv("WDR 2", "https://radio", "")])
    assert names(groups) == {"WDR": ["WDR Köln HD", "WDR Aachen HD"], "WDR 2": ["WDR 2"]}
    assert groups[0].key == "tv:id:wdrfernsehen.de"


def test_same_name_in_other_country_is_another_station():
    groups = streams.group_stations([Station("Radio 1", "https://nl", country="NL"),
                                     Station("Radio 1", "https://ch", country="CH")])
    assert len(groups) == 2 and groups[0].key != groups[1].key


def test_duplicate_address_listed_once_and_keys_are_stable():
    a = streams.group_stations([tv("Das Erste", "https://x", "DasErste.de@SD")],
                               [tv("Das Erste HD", "https://x", "DasErste.de")])
    assert len(a) == 1 and len(a[0].streams) == 1
    b = streams.group_stations([tv("Das Erste HD", "https://y", "DasErste.de@HD")])
    assert a[0].key == b[0].key == "tv:id:daserste.de"


def test_display_name():
    assert streams.display_name("Das Erste HD (1080p) [Geo-blocked]") == "Das Erste"
    assert streams.display_name("ARD-alpha (720p) [Not 24/7]") == "ARD-alpha"


def test_kodinerds_countries():
    text = ('#EXTM3U\n#EXTINF:-1 tvg-id="DasErste.de" group-title="IPTV-DE",Das Erste HD\nhttps://d\n'
            '#EXTINF:-1 group-title="IPTV-SW",Fjorton\nhttps://s\n'
            '#EXTINF:-1 group-title="Radio-UK" radio="true",Union JACK\nhttps://u\n')
    st = streams.kodinerds_stations(text, "tv")
    assert [(s.country, s.source) for s in st] == [("de", "Kodinerds"), ("se", "Kodinerds"), ("uk", "Kodinerds")]


def test_free_tv_covers_all_offered_countries():
    """Every country of the TV page that Free-TV lists is mapped (cz … in were missing up to 0.6)."""
    for code in ("cz", "gr", "tr", "ca", "au", "jp", "br", "mx", "in"):
        assert code in streams.FREE_TV_GROUPS
