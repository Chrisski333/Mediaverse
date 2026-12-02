"""Integrationstest des Player-Controllers mit echter libmpv (ohne Audioausgabe)."""

import os
import time

import pytest

from mediaverse.core.mpv_backend import load_mpv

pytestmark = pytest.mark.skipif(load_mpv() is None, reason="libmpv nicht installiert")


class _Settings(dict):
    def get(self, key, default=None):
        return super().get(key, {"volume": 50, "repeat": "off", "shuffle": False, "hwdec": False}.get(key, default))

    def set(self, key, value, save=True):
        self[key] = value


def _wait(app, cond, timeout=10.0):
    end = time.time() + timeout
    while time.time() < end:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.02)
    return False


def test_queue_advances_and_cd_track_offsets(make_audio, monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setenv("MEDIAVERSE_MPV_OPTS", "ao=null,vo=null")
    from PySide6.QtWidgets import QApplication

    from mediaverse.core.media import MediaItem
    from mediaverse.player import Player

    app = QApplication.instance() or QApplication([])
    disc = make_audio("disc.wav", seconds=6)
    other = make_audio("other.wav", seconds=1)
    player = Player(_Settings())
    states = []
    player.stateChanged.connect(states.append)
    started = []
    player.currentChanged.connect(lambda item: started.append(item.title if item else None))
    durations = []
    player.durationChanged.connect(durations.append)
    try:
        # „CD-Titel“ als Ausschnitt einer Datei (wie cdda:// mit start/end)
        track = MediaItem(str(disc), "Titel 2", kind="cd", options={"start": "2.000", "end": "3.500"})
        player.play_items([track, MediaItem(str(other), "Nächster")])
        assert _wait(app, lambda: durations and abs(durations[-1] - 1.5) < 0.01)
        assert _wait(app, lambda: player.position > 0.2)
        assert player.position < 1.6           # relativ zum Titelanfang
        assert _wait(app, lambda: started[-1] == "Nächster", timeout=15)
        assert _wait(app, lambda: states and states[-1] == "stopped", timeout=15)  # Ende der Liste
    finally:
        player.shutdown()
