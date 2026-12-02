"""Internetradio und Fernsehen über frei zugängliche Streams."""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QHBoxLayout, QHeaderView, QInputDialog, QLabel, QLineEdit,
    QMenu, QPushButton, QStackedWidget, QTableWidget, QTableWidgetItem, QTabBar, QVBoxLayout, QWidget,
)

from mediaverse.core import streams
from mediaverse.core.media import MediaItem
from mediaverse.core.streams import RadioBrowser, Station
from mediaverse.ui import icons, theme
from mediaverse.ui.widgets import EmptyState, PageHeader
from mediaverse.ui.workers import run_async


class LogoLoader:
    """Lädt Senderlogos asynchron nach und hält sie im Speicher."""

    def __init__(self, size: int = 28) -> None:
        self.nam = QNetworkAccessManager()
        self.size = size
        self.cache: dict[str, QIcon] = {}
        self.pending: dict[str, list] = {}
        self.queue: list[str] = []
        self.active = 0

    def request(self, url: str, callback) -> None:  # noqa: ANN001
        if not url or not url.startswith(("http://", "https://")):
            return
        if url in self.cache:
            callback(self.cache[url])
            return
        self.pending.setdefault(url, []).append(callback)
        if len(self.pending[url]) == 1:
            self.queue.append(url)
            self._pump()

    def clear_pending(self) -> None:
        self.pending.clear()
        self.queue.clear()

    def _pump(self) -> None:
        while self.active < 6 and self.queue:
            url = self.queue.pop(0)
            req = QNetworkRequest(QUrl(url))
            req.setAttribute(QNetworkRequest.RedirectPolicyAttribute,
                             QNetworkRequest.NoLessSafeRedirectPolicy)
            req.setTransferTimeout(8000)
            reply = self.nam.get(req)
            self.active += 1
            reply.finished.connect(lambda r=reply, u=url: self._done(r, u))

    def _done(self, reply: QNetworkReply, url: str) -> None:
        self.active -= 1
        px = QPixmap()
        if reply.error() == QNetworkReply.NoError:
            px.loadFromData(reply.readAll())
        reply.deleteLater()
        ic = QIcon(px.scaled(self.size * 2, self.size * 2, Qt.KeepAspectRatio, Qt.SmoothTransformation)) \
            if not px.isNull() else QIcon()
        self.cache[url] = ic
        for cb in self.pending.pop(url, []):
            if not px.isNull():
                try:
                    cb(ic)
                except RuntimeError:  # Zeile bereits gelöscht
                    pass
        self._pump()


class StationsPage(QWidget):
    playRequested = Signal(list, int)
    statusMessage = Signal(str)

    KIND = "radio"
    TITLE = ""
    FAV_KEY = ""

    def __init__(self, settings, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.settings = settings
        self.stations: list[Station] = []
        self.shown: list[Station] = []
        self.logos = LogoLoader()
        self._loaded_once = False
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.header = PageHeader(self.TITLE)
        lay.addWidget(self.header)

        self.tabs = QTabBar()
        self.tabs.setDrawBase(False)
        self.tabs.setExpanding(False)
        self.tabs.addTab("Entdecken")
        self.tabs.addTab("Favoriten")
        self.tabs.currentChanged.connect(self._show)
        tab_row = QHBoxLayout()
        tab_row.setContentsMargins(20, 0, 20, 0)
        tab_row.addWidget(self.tabs)
        tab_row.addStretch(1)
        self.filter_row = QHBoxLayout()
        tab_row.addLayout(self.filter_row)
        lay.addLayout(tab_row)

        self.stack = QStackedWidget()
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Sender", "Land", "Kategorie", "Format"])
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(36)
        self.table.setIconSize(QSize(28, 28))
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setShowGrid(False)
        self.table.setAlternatingRowColors(True)
        self.table.setWordWrap(False)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.Stretch)
        hh.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(2, QHeaderView.Interactive)
        hh.setSectionResizeMode(3, QHeaderView.ResizeToContents)
        self.table.setColumnWidth(2, 260)
        self.table.cellDoubleClicked.connect(lambda r, _c: self._play(r))
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._menu)
        self.stack.addWidget(self.table)
        status_page = QWidget()
        spl = QVBoxLayout(status_page)
        spl.addStretch(1)
        self.status = QLabel("", objectName="SectionTitle")
        self.status.setAlignment(Qt.AlignCenter)
        self.status.setWordWrap(True)
        self.status_detail = QLabel("", objectName="Dim")
        self.status_detail.setAlignment(Qt.AlignCenter)
        self.status_detail.setWordWrap(True)
        self.retry = QPushButton("Erneut versuchen")
        self.retry.clicked.connect(self.load)
        spl.addWidget(self.status)
        spl.addWidget(self.status_detail)
        spl.addWidget(self.retry, 0, Qt.AlignCenter)
        spl.addStretch(2)
        self.stack.addWidget(status_page)
        self.empty_fav = EmptyState("star_border", "Noch keine Favoriten",
                                    "Klicke mit der rechten Maustaste auf einen Sender, um ihn zu den "
                                    "Favoriten hinzuzufügen.")
        self.stack.addWidget(self.empty_fav)
        lay.addWidget(self.stack, 1)

    # ------------------------------------------------------------------ Favoriten

    def favorites(self) -> list[Station]:
        return [Station.from_dict(d) for d in self.settings.get(self.FAV_KEY) or []]

    def _is_fav(self, st: Station) -> bool:
        return any(f.url == st.url for f in self.favorites())

    def toggle_favorite(self, st: Station) -> None:
        favs = self.favorites()
        if any(f.url == st.url for f in favs):
            favs = [f for f in favs if f.url != st.url]
            self.statusMessage.emit(f"„{st.name}“ aus Favoriten entfernt")
        else:
            favs.append(st)
            self.statusMessage.emit(f"„{st.name}“ zu Favoriten hinzugefügt")
        self.settings.set(self.FAV_KEY, [f.to_dict() for f in favs])
        if self.tabs.currentIndex() == 1:
            self._show()
        else:
            self._fill(self.shown)

    def add_custom_station(self) -> None:
        url, ok = QInputDialog.getText(self, "Eigenen Sender hinzufügen", "Stream-Adresse (URL):")
        if not ok or not url.strip():
            return
        name, ok = QInputDialog.getText(self, "Eigenen Sender hinzufügen", "Name des Senders:")
        st = Station(name=name.strip() or url.strip(), url=url.strip(), kind=self.KIND)
        favs = self.favorites() + [st]
        self.settings.set(self.FAV_KEY, [f.to_dict() for f in favs])
        self.tabs.setCurrentIndex(1)
        self._show()

    # ------------------------------------------------------------------ Anzeige

    def showEvent(self, event) -> None:  # noqa: ANN001
        super().showEvent(event)
        if not self._loaded_once:
            self._loaded_once = True
            if self.favorites():
                self.tabs.setCurrentIndex(1)
            self.load()

    def load(self) -> None:  # in Unterklassen
        pass

    def _loading(self, text: str = "Sender werden geladen …") -> None:
        self._set_status(text)

    def _set_status(self, text: str, detail: str = "", retry: bool = False) -> None:
        self.status.setText(text)
        self.status_detail.setText(detail)
        self.retry.setVisible(retry)
        self.stack.setCurrentIndex(1)

    def _loaded(self, stations: list[Station]) -> None:
        self.stations = stations
        self._show()

    def _failed(self, message: str) -> None:
        self._set_status("Senderliste konnte nicht geladen werden",
                         "Bitte prüfe die Internetverbindung.\n" + message[:300], retry=True)

    def _filter_text(self) -> str:
        return ""

    def _show(self, *_args) -> None:
        if self.tabs.currentIndex() == 1:
            rows = self.favorites()
            if not rows:
                self.stack.setCurrentWidget(self.empty_fav)
                return
        else:
            rows = self.stations
            text = self._filter_text().lower()
            if text:
                rows = [s for s in rows if text in s.name.lower() or text in s.tags.lower()]
            if not rows:
                self._set_status("Keine Sender gefunden.")
                return
        self._fill(rows)
        self.stack.setCurrentIndex(0)

    def _fill(self, rows: list[Station]) -> None:
        self.shown = rows
        self.logos.clear_pending()
        self.table.setRowCount(0)
        self.table.setRowCount(len(rows))
        placeholder = icons.icon("radio" if self.KIND == "radio" else "tv", theme.current().text_dim, 28)
        for r, st in enumerate(rows):
            name = QTableWidgetItem(placeholder, st.name)
            if self._is_fav(st):
                name.setText("★ " + st.name)
            self.table.setItem(r, 0, name)
            self.table.setItem(r, 1, QTableWidgetItem(st.country.upper()))
            self.table.setItem(r, 2, QTableWidgetItem(st.tags.replace(",", ", ")[:120]))
            fmt = st.codec + (f" {st.bitrate} kbit/s" if st.bitrate else "")
            self.table.setItem(r, 3, QTableWidgetItem(fmt.strip()))
            if st.logo and r < 400:
                self.logos.request(st.logo, lambda ic, item=name: item.setIcon(ic))

    def _item_for(self, st: Station) -> MediaItem:
        return MediaItem(st.url, title=st.name, artist="", album=st.country.upper(),
                         kind="tv" if self.KIND == "tv" else "radio",
                         cover=None, options={})

    def _play(self, row: int) -> None:
        if 0 <= row < len(self.shown):
            items = [self._item_for(s) for s in self.shown]
            self.playRequested.emit(items[row:row + 1], 0)
            self.on_played(self.shown[row])

    def on_played(self, st: Station) -> None:
        pass

    def _menu(self, pos) -> None:  # noqa: ANN001
        row = self.table.rowAt(pos.y())
        if not 0 <= row < len(self.shown):
            return
        st = self.shown[row]
        menu = QMenu(self)
        menu.addAction("Abspielen", lambda: self._play(row))
        menu.addAction("Aus Favoriten entfernen" if self._is_fav(st) else "Zu Favoriten hinzufügen",
                       lambda: self.toggle_favorite(st))
        menu.addAction("Stream-Adresse kopieren", lambda: _copy(st.url))
        menu.exec(self.table.viewport().mapToGlobal(pos))


def _copy(text: str) -> None:
    from PySide6.QtWidgets import QApplication

    QApplication.clipboard().setText(text)


# --------------------------------------------------------------------------- Radio

RADIO_COUNTRIES = {"": "Weltweit", "DE": "Deutschland", "AT": "Österreich", "CH": "Schweiz",
                   "GB": "Vereinigtes Königreich", "US": "USA", "FR": "Frankreich", "IT": "Italien",
                   "ES": "Spanien", "NL": "Niederlande"}
RADIO_TAGS = ["", "pop", "rock", "news", "jazz", "classical", "electronic", "hits", "80s", "90s",
              "oldies", "schlager", "hip hop", "chillout", "talk", "sport", "kinder"]


class RadioPage(StationsPage):
    KIND = "radio"
    TITLE = "Radio"
    FAV_KEY = "radio_favorites"

    def __init__(self, settings, parent: QWidget | None = None) -> None:
        super().__init__(settings, parent)
        self.header.subtitle.setText("Über 40 000 frei empfangbare Sender aus dem Community-Verzeichnis radio-browser.info")
        self.header.add_button("Eigener Sender …", "add", False, self.add_custom_station)
        self.api = RadioBrowser()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Sender suchen …")
        self.search.setClearButtonEnabled(True)
        self.search.setMinimumWidth(220)
        self.country = QComboBox()
        for code, name in RADIO_COUNTRIES.items():
            self.country.addItem(name, code)
        self.country.setCurrentIndex(1)
        self.tag = QComboBox()
        for t in RADIO_TAGS:
            self.tag.addItem(t.title() if t else "Alle Genres", t)
        self.filter_row.addWidget(self.search)
        self.filter_row.addWidget(self.country)
        self.filter_row.addWidget(self.tag)
        self._debounce = QTimer(self, singleShot=True, interval=450)
        self._debounce.timeout.connect(self.load)
        self.search.textChanged.connect(self._debounce.start)
        self.country.currentIndexChanged.connect(self.load)
        self.tag.currentIndexChanged.connect(self.load)

    def load(self) -> None:
        name, country, tag = self.search.text().strip(), self.country.currentData(), self.tag.currentData()
        if self.tabs.currentIndex() != 0 and (name or self.sender() in (self.country, self.tag)):
            self.tabs.setCurrentIndex(0)
        self._loading()
        api = self.api

        def work():
            if not name and not tag:
                return api.top(150, country)
            return api.search(name=name, country=country, tag=tag)

        run_async(work, self._loaded, self._failed)

    def on_played(self, st: Station) -> None:
        if st.uuid:
            run_async(lambda: self.api.count_click(st.uuid))


# --------------------------------------------------------------------------- TV

class TvPage(StationsPage):
    KIND = "tv"
    TITLE = "Fernsehen"
    FAV_KEY = "tv_favorites"

    def __init__(self, settings, parent: QWidget | None = None) -> None:
        super().__init__(settings, parent)
        self.header.subtitle.setText("Frei empfangbare Live-Streams von TV-Sendern (Senderlisten von iptv-org)")
        self.header.add_button("M3U-Liste laden …", "link", False, self._load_m3u)
        self.header.add_button("Eigener Sender …", "add", False, self.add_custom_station)
        self.source = QComboBox()
        for code, name in streams.TV_COUNTRIES.items():
            self.source.addItem(f"Land: {name}", ("country", code))
        for code, name in streams.TV_CATEGORIES.items():
            self.source.addItem(f"Kategorie: {name}", ("category", code))
        country = settings.get("tv_country") or "de"
        self.source.setCurrentIndex(max(0, self.source.findData(("country", country))))
        self.filter = QLineEdit()
        self.filter.setPlaceholderText("Sender filtern …")
        self.filter.setClearButtonEnabled(True)
        self.filter.textChanged.connect(self._show)
        self.filter_row.addWidget(self.filter)
        self.filter_row.addWidget(self.source)
        self.source.currentIndexChanged.connect(self.load)
        hint = QLabel("Hinweis: Die Streams stammen von den Sendern selbst. Manche sind nur in "
                      "bestimmten Ländern verfügbar (Geoblocking) oder zeitweise offline.", objectName="Dim")
        hint.setContentsMargins(24, 4, 24, 8)
        hint.setWordWrap(True)
        self.layout().addWidget(hint)

    def _filter_text(self) -> str:
        return self.filter.text().strip()

    def load(self) -> None:
        kind, code = self.source.currentData()
        if kind == "country":
            self.settings.set("tv_country", code)
        self._loading()
        fn = streams.fetch_tv_country if kind == "country" else streams.fetch_tv_category
        run_async(lambda: fn(code), self._loaded, self._failed)

    def _load_m3u(self) -> None:
        url, ok = QInputDialog.getText(self, "M3U-Senderliste laden",
                                       "Adresse einer M3U/M3U8-Senderliste (frei zugänglich):")
        if ok and url.strip():
            self.tabs.setCurrentIndex(0)
            self._loading()
            run_async(lambda: streams.fetch_m3u_url(url.strip()), self._loaded, self._failed)
