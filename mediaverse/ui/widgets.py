"""Wiederverwendbare Bausteine: Seitenkopf, Titeltabelle, Cover-Raster."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable

from PySide6.QtCore import QAbstractListModel, QAbstractTableModel, QModelIndex, QSize, Qt, Signal
from PySide6.QtGui import QAction, QPixmap, QPixmapCache
from PySide6.QtWidgets import (
    QAbstractItemView, QHBoxLayout, QHeaderView, QLabel, QListView, QMenu, QPushButton,
    QStyledItemDelegate, QTableView, QVBoxLayout, QWidget, QStyle,
)

from mediaverse.core.formats import format_duration
from mediaverse.core.media import MediaItem
from mediaverse.ui import icons, theme


def cover_pixmap(path: str | None, size: int, kind: str = "music") -> QPixmap:
    key = f"cover:{path}:{size}:{kind}:{theme.current().dark}"
    px = QPixmapCache.find(key)
    if px is None or px.isNull():
        px = icons.rounded_cover(path, size, kind, theme.current().dark)
        QPixmapCache.insert(key, px)
    return px


def reveal_in_file_manager(path: str) -> None:
    try:
        if sys.platform == "win32":
            subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])
        elif sys.platform == "darwin":
            subprocess.Popen(["open", "-R", path])
        else:
            subprocess.Popen(["xdg-open", str(Path(path).parent)])
    except OSError:
        pass


class PageHeader(QWidget):
    def __init__(self, title: str, subtitle: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(24, 20, 24, 8)
        col = QVBoxLayout()
        col.setSpacing(2)
        self.title = QLabel(title, objectName="PageTitle")
        self.subtitle = QLabel(subtitle, objectName="Dim")
        col.addWidget(self.title)
        col.addWidget(self.subtitle)
        lay.addLayout(col, 1)
        self.actions = QHBoxLayout()
        self.actions.setSpacing(8)
        lay.addLayout(self.actions)

    def add_button(self, text: str, icon_name: str | None = None, primary: bool = False,
                   slot: Callable | None = None) -> QPushButton:
        btn = QPushButton(text)
        if primary:
            btn.setObjectName("Primary")
        if icon_name:
            btn.setIcon(icons.icon(icon_name, "#ffffff" if primary else theme.current().text, 16))
        if slot:
            btn.clicked.connect(slot)
        self.actions.addWidget(btn)
        return btn


# --------------------------------------------------------------------------- Titeltabelle

class TrackModel(QAbstractTableModel):
    COLUMNS = [
        ("track_no", "#"), ("title", "Titel"), ("artist", "Interpret"), ("album", "Album"),
        ("duration", "Dauer"), ("genre", "Genre"), ("year", "Jahr"), ("play_count", "Wiedergaben"),
    ]

    def __init__(self, columns: list[str] | None = None) -> None:
        super().__init__()
        self.rows: list[Any] = []
        keys = columns or [c[0] for c in self.COLUMNS]
        self.columns = [c for c in self.COLUMNS if c[0] in keys]
        self.playing_id: int | None = None
        self.playing_url: str | None = None

    def set_rows(self, rows: list[Any]) -> None:
        self.beginResetModel()
        self.rows = list(rows)
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()) -> int:  # noqa: N802, ANN001
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()) -> int:  # noqa: N802, ANN001
        return len(self.columns)

    def headerData(self, section, orientation, role=Qt.DisplayRole):  # noqa: N802, ANN001
        if orientation == Qt.Horizontal and role == Qt.DisplayRole:
            return self.columns[section][1]
        return None

    def _is_playing(self, row) -> bool:  # noqa: ANN001
        rid = getattr(row, "id", None) or getattr(row, "media_id", None)
        if self.playing_id is not None and rid == self.playing_id:
            return True
        url = getattr(row, "path", None) or getattr(row, "url", None)
        return self.playing_url is not None and url == self.playing_url

    def data(self, index, role=Qt.DisplayRole):  # noqa: ANN001
        if not index.isValid():
            return None
        row = self.rows[index.row()]
        key = self.columns[index.column()][0]
        if role == Qt.DisplayRole:
            if key == "track_no" and self._is_playing(row):
                return "▶"
            value = getattr(row, key, None)
            if key == "duration":
                return format_duration(value) if value else ""
            if key == "title" and not value:
                return Path(getattr(row, "path", "") or getattr(row, "url", "")).stem
            return "" if value in (None, 0) and key in ("track_no", "year", "play_count") else (value or "")
        if role == Qt.TextAlignmentRole and key in ("track_no", "duration", "year", "play_count"):
            return int(Qt.AlignRight | Qt.AlignVCenter)
        if role == Qt.ForegroundRole and key in ("track_no", "duration", "year", "play_count"):
            from PySide6.QtGui import QColor
            return QColor(theme.current().accent if self._is_playing(row) and key == "track_no"
                          else theme.current().text_dim)
        if role == Qt.FontRole and self._is_playing(row) and key == "title":
            from PySide6.QtGui import QFont
            f = QFont()
            f.setBold(True)
            return f
        if role == Qt.UserRole:
            return row
        return None

    def sort(self, column: int, order=Qt.AscendingOrder) -> None:  # noqa: ANN001
        if not 0 <= column < len(self.columns):
            return
        key = self.columns[column][0]
        self.layoutAboutToBeChanged.emit()

        def sort_key(r):  # noqa: ANN001
            v = getattr(r, key, None)
            if isinstance(v, str):
                return (0, v.lower())
            return (0 if v is not None else 1, v or 0)

        self.rows.sort(key=sort_key, reverse=order == Qt.DescendingOrder)
        self.layoutChanged.emit()


class TrackTable(QTableView):
    """Tabelle mit Kontextmenü; sendet Wiedergabe-Wünsche als MediaItem-Listen."""

    playRequested = Signal(list, int)          # Elemente, Startindex
    enqueueRequested = Signal(list, bool)      # Elemente, als nächstes
    addToPlaylistRequested = Signal(list, int)  # Medien-IDs, Playlist-ID (-1 = neu)
    removeRequested = Signal(list)             # Zeilen

    def __init__(self, columns: list[str] | None = None, parent: QWidget | None = None,
                 sortable: bool = True) -> None:
        super().__init__(parent)
        self.model_ = TrackModel(columns)
        self.setModel(self.model_)
        self.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.setAlternatingRowColors(True)
        self.setShowGrid(False)
        self.setSortingEnabled(sortable)
        self.horizontalHeader().setSortIndicator(-1, Qt.AscendingOrder)
        self.setWordWrap(False)
        self.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.verticalHeader().hide()
        self.verticalHeader().setDefaultSectionSize(30)
        hh = self.horizontalHeader()
        hh.setHighlightSections(False)
        hh.setStretchLastSection(False)
        for i, (key, _label) in enumerate(self.model_.columns):
            if key in ("title",):
                hh.setSectionResizeMode(i, QHeaderView.Stretch)
            elif key in ("artist", "album"):
                hh.setSectionResizeMode(i, QHeaderView.Interactive)
                self.setColumnWidth(i, 200)
            else:
                hh.setSectionResizeMode(i, QHeaderView.ResizeToContents)
        self.doubleClicked.connect(self._on_double)
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(self._menu)
        self.playlists_provider: Callable[[], list[tuple[int, str, int]]] | None = None
        self.removable_label: str | None = None

    def set_rows(self, rows: list[Any]) -> None:
        self.model_.set_rows(rows)

    def items(self) -> list[MediaItem]:
        return [self._to_item(r) for r in self.model_.rows]

    @staticmethod
    def _to_item(row) -> MediaItem:  # noqa: ANN001
        return row if isinstance(row, MediaItem) else row.to_media_item()

    def selected_rows(self) -> list[int]:
        return sorted({i.row() for i in self.selectionModel().selectedRows()})

    def _on_double(self, index) -> None:  # noqa: ANN001
        self.playRequested.emit(self.items(), index.row())

    def set_playing(self, item: MediaItem | None) -> None:
        self.model_.playing_id = item.media_id if item else None
        self.model_.playing_url = item.url if item else None
        self.viewport().update()

    def _menu(self, pos) -> None:  # noqa: ANN001
        rows = self.selected_rows()
        if not rows:
            return
        sel = [self._to_item(self.model_.rows[r]) for r in rows]
        menu = QMenu(self)
        menu.addAction("Abspielen", lambda: self.playRequested.emit(sel, 0))
        menu.addAction("Als Nächstes abspielen", lambda: self.enqueueRequested.emit(sel, True))
        menu.addAction("Zur Warteschlange hinzufügen", lambda: self.enqueueRequested.emit(sel, False))
        ids = [i.media_id for i in sel if i.media_id is not None]
        if ids and self.playlists_provider is not None:
            sub = menu.addMenu("Zur Wiedergabeliste hinzufügen")
            sub.addAction("Neue Wiedergabeliste …", lambda: self.addToPlaylistRequested.emit(ids, -1))
            sub.addSeparator()
            for pid, name, _n in self.playlists_provider():
                act = QAction(name, sub)
                act.triggered.connect(lambda _=False, p=pid: self.addToPlaylistRequested.emit(ids, p))
                sub.addAction(act)
        if len(sel) == 1 and "://" not in sel[0].url:
            menu.addSeparator()
            menu.addAction("Im Dateimanager anzeigen", lambda: reveal_in_file_manager(sel[0].url))
        if self.removable_label:
            menu.addSeparator()
            menu.addAction(self.removable_label, lambda: self.removeRequested.emit(rows))
        menu.exec(self.viewport().mapToGlobal(pos))


# --------------------------------------------------------------------------- Cover-Raster

class GridModel(QAbstractListModel):
    def __init__(self, kind: str = "album") -> None:
        super().__init__()
        self.items: list[tuple[str, str, str | None, Any]] = []  # Titel, Untertitel, Bild, Daten
        self.kind = kind

    def set_items(self, items) -> None:  # noqa: ANN001
        self.beginResetModel()
        self.items = list(items)
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()) -> int:  # noqa: N802, ANN001
        return 0 if parent.isValid() else len(self.items)

    def data(self, index, role=Qt.DisplayRole):  # noqa: ANN001
        if not index.isValid():
            return None
        title, sub, img, payload = self.items[index.row()]
        if role == Qt.DisplayRole:
            return title
        if role == Qt.ToolTipRole:
            return f"{title}\n{sub}" if sub else title
        if role == Qt.UserRole:
            return payload
        if role == Qt.UserRole + 1:
            return sub
        if role == Qt.UserRole + 2:
            return img
        return None


class GridDelegate(QStyledItemDelegate):
    def __init__(self, cover: int = 170, kind: str = "album", aspect: float = 1.0, parent=None) -> None:  # noqa: ANN001
        super().__init__(parent)
        self.cover = cover
        self.kind = kind
        self.aspect = aspect

    def sizeHint(self, option, index) -> QSize:  # noqa: N802, ANN001
        return QSize(self.cover + 16, int(self.cover * self.aspect) + 58)

    def paint(self, painter, option, index) -> None:  # noqa: ANN001
        from PySide6.QtGui import QColor, QFont, QFontMetrics

        c = theme.current()
        r = option.rect.adjusted(8, 6, -8, -4)
        if option.state & QStyle.State_MouseOver or option.state & QStyle.State_Selected:
            painter.save()
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(c.hover))
            painter.drawRoundedRect(option.rect.adjusted(2, 2, -2, -2), 10, 10)
            painter.restore()
        img = index.data(Qt.UserRole + 2)
        w = r.width()
        h = int(w * self.aspect)
        if self.aspect == 1.0:
            px = cover_pixmap(img, w, "album" if self.kind == "album" else self.kind)
        else:
            px = _wide_pixmap(img, w, h, self.kind)
        painter.drawPixmap(r.left(), r.top(), px)
        painter.save()
        f = QFont(option.font)
        f.setWeight(QFont.DemiBold)
        painter.setFont(f)
        painter.setPen(QColor(c.text))
        fm = QFontMetrics(f)
        title = fm.elidedText(index.data(Qt.DisplayRole) or "", Qt.ElideRight, w)
        painter.drawText(r.left(), r.top() + h + 6, w, fm.height(), Qt.AlignLeft, title)
        painter.setFont(option.font)
        painter.setPen(QColor(c.text_dim))
        fm2 = QFontMetrics(option.font)
        sub = fm2.elidedText(index.data(Qt.UserRole + 1) or "", Qt.ElideRight, w)
        painter.drawText(r.left(), r.top() + h + 8 + fm.height(), w, fm2.height(), Qt.AlignLeft, sub)
        painter.restore()


def _wide_pixmap(path: str | None, w: int, h: int, kind: str) -> QPixmap:
    from PySide6.QtGui import QColor, QPainter, QPainterPath

    key = f"wide:{path}:{w}:{h}:{theme.current().dark}"
    px = QPixmapCache.find(key)
    if px is not None and not px.isNull():
        return px
    out = QPixmap(w, h)
    out.fill(Qt.transparent)
    p = QPainter(out)
    p.setRenderHint(QPainter.Antialiasing)
    clip = QPainterPath()
    clip.addRoundedRect(0, 0, w, h, 8, 8)
    p.setClipPath(clip)
    src = QPixmap(path) if path else QPixmap()
    if not src.isNull():
        src = src.scaled(w, h, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
        p.drawPixmap((w - src.width()) // 2, (h - src.height()) // 2, src)
    else:
        p.fillRect(0, 0, w, h, QColor(theme.current().elevated))
        glyph = icons._pixmap(kind, "#8e8e93", h // 3, 1.0)  # noqa: SLF001
        p.drawPixmap((w - h // 3) // 2, h // 3, glyph)
    p.end()
    QPixmapCache.insert(key, out)
    return out


class CoverGrid(QListView):
    activatedPayload = Signal(object)
    contextRequested = Signal(object, object)   # payload, globale Position

    def __init__(self, kind: str = "album", cover: int = 170, aspect: float = 1.0,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.model_ = GridModel(kind)
        self.setModel(self.model_)
        self.setItemDelegate(GridDelegate(cover, kind, aspect, self))
        self.setViewMode(QListView.IconMode)
        self.setResizeMode(QListView.Adjust)
        self.setMovement(QListView.Static)
        self.setUniformItemSizes(True)
        self.setSpacing(6)
        self.setMouseTracking(True)
        self.setSelectionMode(QAbstractItemView.SingleSelection)
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.setContentsMargins(16, 0, 16, 0)
        self.activated.connect(lambda idx: self.activatedPayload.emit(idx.data(Qt.UserRole)))
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(self._ctx)

    def _ctx(self, pos) -> None:  # noqa: ANN001
        idx = self.indexAt(pos)
        if idx.isValid():
            self.contextRequested.emit(idx.data(Qt.UserRole), self.viewport().mapToGlobal(pos))

    def set_items(self, items) -> None:  # noqa: ANN001
        self.model_.set_items(items)


class EmptyState(QWidget):
    def __init__(self, icon_name: str, title: str, text: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.addStretch(1)
        ic = QLabel()
        ic.setPixmap(icons._pixmap(icon_name, theme.current().text_dim, 64, 2.0))  # noqa: SLF001
        ic.setAlignment(Qt.AlignCenter)
        t = QLabel(title, objectName="SectionTitle")
        t.setAlignment(Qt.AlignCenter)
        d = QLabel(text, objectName="Dim")
        d.setAlignment(Qt.AlignCenter)
        d.setWordWrap(True)
        lay.addWidget(ic)
        lay.addWidget(t)
        lay.addWidget(d)
        self.button_row = QHBoxLayout()
        self.button_row.addStretch(1)
        self.button_row.addStretch(1)
        lay.addLayout(self.button_row)
        lay.addStretch(2)

    def add_button(self, text: str, slot: Callable, primary: bool = True) -> QPushButton:
        b = QPushButton(text)
        if primary:
            b.setObjectName("Primary")
        b.clicked.connect(slot)
        self.button_row.insertWidget(self.button_row.count() - 1, b)
        return b
