"""Crate Revenant for Scratch Live on Windows.

A keyboard-driven library window. Park it over Scratch Live's library. Shift+Left and
Shift+Right download the selected track and load it onto the left or right deck.
"""

import argparse
import os
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "mixxx"))

from PySide6.QtCore import QEvent, QMimeData, QObject, QPoint, QSettings, QStandardPaths, Qt, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import QDrag, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QHBoxLayout, QLineEdit, QMainWindow,
    QPushButton, QSplitter, QTableWidget, QTableWidgetItem, QTreeWidget,
    QTreeWidgetItem, QVBoxLayout, QWidget,
)

import winloader
from client import ClientError, MusicClient

ROLE = Qt.ItemDataRole.UserRole
COLUMNS = ("Title", "Artist", "Source", "Length", "BPM", "Key", "Playlists", "File")

# Where to drop on Scratch Live, as fractions of its window (measured on the stacked
# two-deck view). The strip at the top of each deck shows the loaded track's name.
DECK_TARGETS = {"left": (0.203, 0.09), "right": (0.794, 0.09)}
# The library list starts at about this fraction of the window height.
LIBRARY_TOP = 0.43


class Dispatch(QObject):
    finished = Signal(object, object, object)

    @Slot(object, object, object)
    def deliver(self, callback, value, error):
        callback(value, error)


class TrackTable(QTableWidget):
    def __init__(self, window):
        super().__init__(0, len(COLUMNS))
        self.window_ = window
        self.setHorizontalHeaderLabels(COLUMNS)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setDragEnabled(True)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DragOnly)
        self.setAlternatingRowColors(True)
        self.verticalHeader().hide()
        for column, width in enumerate((260, 160, 90, 60, 55, 50, 170, 70)):
            self.setColumnWidth(column, width)
        self.horizontalHeader().setStretchLastSection(True)
        self.horizontalHeader().setSectionsMovable(True)

    def selected_track(self):
        item = self.item(self.currentRow(), 0)
        return item.data(ROLE) if item else None

    def startDrag(self, _actions):
        track = self.selected_track()
        path = self.window_.prepared.get(track["id"]) if track else None
        if not path or not path.is_file():
            return
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(path))])
        drag = QDrag(self)
        drag.setMimeData(mime)
        drag.exec(Qt.DropAction.CopyAction)


class Companion(QMainWindow):
    def __init__(self, options):
        super().__init__()
        self.options = options
        self.setWindowTitle("Crate Revenant")
        self.resize(1100, 440)
        self.setMinimumSize(660, 300)
        self.preferences = QSettings()
        data = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppLocalDataLocation)
        self.downloads = Path(data) / "Downloads"
        self.worker = ThreadPoolExecutor(max_workers=6, thread_name_prefix="crate")
        self.dispatch = Dispatch(self)
        self.dispatch.finished.connect(self.dispatch.deliver, Qt.ConnectionType.QueuedConnection)
        self.client = None
        self.generation = 0
        self.view = 0
        self.search_stop = Event()
        self.prepared = {}
        self.preparing = set()
        self.source_names = {}
        self.search_seen = set()
        self.matching_playlists = None
        self.searching = False
        self.last_playlist = None
        self.wanted = None        # (track id, side) waiting for its download
        self.dragging = False

        page = QWidget()
        self.setCentralWidget(page)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(8, 6, 8, 6)
        layout.setSpacing(5)

        connection = QHBoxLayout()
        self.server = QLineEdit(options.server or self.preferences.value("server", "", type=str))
        self.server.setPlaceholderText("http://server:8080")
        self.server.returnPressed.connect(self.connect_server)
        self.token = QLineEdit(os.environ.get("CRATE_REVENANT_TOKEN", ""))
        self.token.setPlaceholderText("API token")
        self.token.setEchoMode(QLineEdit.EchoMode.Password)
        self.token.setMaximumWidth(160)
        self.token.returnPressed.connect(self.connect_server)
        self.connect_button = QPushButton("Connect")
        self.connect_button.clicked.connect(self.connect_server)
        self.query = QLineEdit()
        self.query.setPlaceholderText("Search tracks and playlists  ( / or Ctrl+F )")
        self.query.returnPressed.connect(self.search)
        self.query.setEnabled(False)
        connection.addWidget(self.server, 2)
        connection.addWidget(self.token, 1)
        connection.addWidget(self.connect_button)
        connection.setContentsMargins(0, 0, 0, 0)
        # Server settings only take room until the first successful connection.
        self.connection_bar = QWidget()
        self.connection_bar.setLayout(connection)
        self.connection_bar.setVisible(not self.server.text())
        layout.addWidget(self.connection_bar)
        layout.addWidget(self.query)

        panes = QSplitter(Qt.Orientation.Horizontal)
        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.setMinimumWidth(150)
        self.tree.itemExpanded.connect(self.expand_source)
        self.tree.itemSelectionChanged.connect(self.select_playlist)
        self.table = TrackTable(self)
        self.table.itemSelectionChanged.connect(self.refresh_status_hint)
        self.table.itemDoubleClicked.connect(lambda *_: self.prepare_track())
        panes.addWidget(self.tree)
        panes.addWidget(self.table)
        panes.setSizes([230, 870])
        panes.setStretchFactor(1, 1)
        layout.addWidget(panes, 1)

        self.query.setToolTip("Tab: switch pane   Shift+Left/Right: load deck   Enter: download   "
                              "/: search   Esc: back   F2: snap over library   F5: reconnect")

        for widget in (self.tree, self.table, self.query):
            widget.installEventFilter(self)
        QShortcut(QKeySequence("Ctrl+F"), self, activated=self.focus_search)
        QShortcut(QKeySequence("F2"), self, activated=self.snap_to_library)
        QShortcut(QKeySequence("F5"), self, activated=self.connect_server)

        QTimer.singleShot(0, self.snap_to_library)
        if self.server.text() and (self.token.text() or options.server or self.preferences.value("connected", False, type=bool)):
            QTimer.singleShot(150, self.connect_server)

    # ---- window placement -------------------------------------------------
    def snap_to_library(self):
        found = winloader.find_scratch_live()
        if not found:
            self.note("Scratch Live is not open. Start it and press F2 to snap over its library.")
            return
        _, (left, top, right, bottom) = found
        ratio = self.devicePixelRatioF()
        x, y = left / ratio, (top + (bottom - top) * LIBRARY_TOP) / ratio
        self.setGeometry(int(x), int(y), int((right - left) / ratio), int((bottom - top) * (1 - LIBRARY_TOP) / ratio))

    def note(self, message):
        """Status goes in the title bar to save room."""
        self.setWindowTitle(f"Crate Revenant — {message}")

    # ---- keyboard ---------------------------------------------------------
    def eventFilter(self, source, event):
        if event.type() == QEvent.Type.ShortcutOverride and source in (self.tree, self.table):
            if event.key() in (Qt.Key.Key_Tab, Qt.Key.Key_Backtab):
                event.accept()
                return True
        if event.type() != QEvent.Type.KeyPress:
            return False
        key, modifiers = event.key(), event.modifiers()
        shift = bool(modifiers & Qt.KeyboardModifier.ShiftModifier)
        if key in (Qt.Key.Key_Tab, Qt.Key.Key_Backtab):
            self.toggle_pane(source)
            return True
        if source is self.query:
            if key == Qt.Key.Key_Escape:
                self.leave_search()
                return True
            if key == Qt.Key.Key_Down:
                self.focus_table()
                return True
            return False
        if key == Qt.Key.Key_Slash and not modifiers & ~Qt.KeyboardModifier.ShiftModifier:
            self.focus_search()
            return True
        if key == Qt.Key.Key_Escape:
            if self.searching:
                self.leave_search()
            return True
        if source is self.table:
            if shift and key in (Qt.Key.Key_Left, Qt.Key.Key_Right):
                if not event.isAutoRepeat():
                    self.load_to("left" if key == Qt.Key.Key_Left else "right")
                return True
            if key == Qt.Key.Key_Left:
                self.tree.setFocus()
                return True
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self.prepare_track()
                return True
        if source is self.tree and key == Qt.Key.Key_Right:
            item = self.tree.currentItem()
            data = item.data(0, ROLE) if item else None
            if data and data[1] is not None:       # a playlist: go to its tracks
                self.focus_table()
                return True
            return False
        if source is self.tree and key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.focus_table()
            return True
        return False

    def toggle_pane(self, source):
        if source is self.tree:
            self.focus_table()
        else:
            self.tree.setFocus()

    def focus_table(self):
        if self.table.rowCount() and self.table.currentRow() < 0:
            self.table.selectRow(0)
        self.table.setFocus()

    def focus_search(self):
        if self.query.isEnabled():
            self.query.setFocus()
            self.query.selectAll()

    def leave_search(self):
        if self.searching:
            self.searching = False
            self.query.clear()
            self.search_stop.set()
            self.drop_matching_playlists()
            self.begin_view()
            if self.last_playlist is not None:
                self.tree.setCurrentItem(self.last_playlist)
                self.select_playlist()
            self.note("Search cleared.")
        self.tree.setFocus() if not self.table.rowCount() else self.table.setFocus()

    def refresh_status_hint(self):
        pass

    # ---- tasks -------------------------------------------------------------
    def run_task(self, task, done):
        def work():
            try:
                value = task()
            except (ClientError, OSError, ValueError, KeyError, TypeError) as error:
                message = str(error) if isinstance(error, ClientError) else "The request or local file operation failed."
                self.dispatch.finished.emit(done, None, message)
            else:
                self.dispatch.finished.emit(done, value, None)
        self.worker.submit(work)

    def begin_view(self):
        self.view += 1
        self.search_stop.set()
        self.table.clearSelection()
        self.table.setRowCount(0)
        return self.view

    def drop_matching_playlists(self):
        if self.matching_playlists is not None:
            self.tree.takeTopLevelItem(self.tree.indexOfTopLevelItem(self.matching_playlists))
            self.matching_playlists = None

    # ---- browsing ----------------------------------------------------------
    def connect_server(self):
        try:
            candidate = MusicClient(self.server.text(), self.token.text().strip())
        except ClientError as error:
            self.connection_bar.show()
            self.note(str(error))
            return
        self.generation += 1
        self.client = None
        self.tree.clear()
        self.matching_playlists = None
        self.searching = False
        self.last_playlist = None
        self.begin_view()
        self.prepared.clear()
        self.preparing.clear()
        self.query.setEnabled(False)
        self.connect_button.setEnabled(False)
        self.note("Connecting…")

        def connect():
            candidate.health()
            return candidate.read("/sources")

        def ready(sources, error):
            self.connect_button.setEnabled(True)
            if error:
                self.connection_bar.show()
                self.note(error)
                return
            self.connection_bar.hide()
            self.client = candidate
            self.preferences.setValue("server", candidate.url)
            self.preferences.setValue("connected", True)
            self.source_names = {source["id"]: source["name"] for source in sources}
            for source in sources:
                item = QTreeWidgetItem(self.tree, [source["name"]])
                item.setData(0, ROLE, (source["id"], None))
                item.setChildIndicatorPolicy(QTreeWidgetItem.ChildIndicatorPolicy.ShowIndicator)
            self.query.setEnabled(bool(sources))
            if sources:
                self.tree.setCurrentItem(self.tree.topLevelItem(0))
                self.tree.topLevelItem(0).setExpanded(True)
                self.tree.setFocus()
            self.note("Connected. Pick a playlist, or press / to search." if sources else "No sources are configured.")

        self.run_task(connect, ready)

    def expand_source(self, item):
        data = item.data(0, ROLE)
        if not self.client or item.childCount() or not data or data[1] is not None:
            return
        source_id, _ = data
        loading = QTreeWidgetItem(item, ["Loading…"])
        client, generation = self.client, self.generation

        def ready(playlists, error):
            if generation != self.generation:
                return
            item.removeChild(loading)
            if error:
                self.note(error + " Collapse and expand the source to retry.")
                return
            item.setChildIndicatorPolicy(QTreeWidgetItem.ChildIndicatorPolicy.DontShowIndicatorWhenChildless)
            for playlist in playlists:
                self.add_playlist(item, source_id, playlist)
            if self.tree.currentItem() is item and item.childCount():
                self.tree.setCurrentItem(item.child(0))

        self.run_task(lambda: client.playlists(source_id), ready)

    @staticmethod
    def add_playlist(parent, source_id, playlist):
        item = QTreeWidgetItem(parent, [playlist["name"]])
        item.setData(0, ROLE, (source_id, playlist["id"]))

    def select_playlist(self):
        selected = self.tree.selectedItems()
        data = selected[0].data(0, ROLE) if selected else None
        if not self.client or not data or data[1] is None:
            return
        if not self.searching:
            self.last_playlist = selected[0]
        elif self.tree.hasFocus() is False:
            return
        client = self.client
        view = self.begin_view()
        self.note("Loading playlist…")

        def ready(tracks, error):
            if view != self.view:
                return
            if not error:
                self.append_tracks(tracks)
            self.note(error or f"{len(tracks)} tracks")

        self.run_task(lambda: client.tracks(*data), ready)

    def search(self):
        query = self.query.text().strip()
        if not self.client or not query:
            return
        view = self.begin_view()
        self.searching = True
        self.tree.clearSelection()
        self.drop_matching_playlists()
        self.search_stop = Event()
        cancelled, client = self.search_stop, self.client
        self.search_seen = set()
        failures = []
        self.note("Searching…")
        focused = [False]

        def receive(event, _error):
            if view != self.view:
                return
            source = event["source"]
            if event.get("error"):
                failures.append(source["name"])
            elif event["kind"] == "tracks":
                tracks = [track for track in event["rows"] if track["id"] not in self.search_seen]
                self.search_seen.update(track["id"] for track in tracks)
                self.append_tracks(tracks)
                if tracks and not focused[0]:
                    focused[0] = True
                    self.table.selectRow(0)
                    self.table.setFocus()
                self.note(f"{self.table.rowCount()} tracks · searching…")
            elif event["kind"] == "playlists" and event["rows"]:
                if self.matching_playlists is None:
                    self.matching_playlists = QTreeWidgetItem(["Matching playlists"])
                    self.tree.insertTopLevelItem(0, self.matching_playlists)
                group = QTreeWidgetItem(self.matching_playlists, [source["name"]])
                for playlist in event["rows"]:
                    self.add_playlist(group, source["id"], playlist)
                self.matching_playlists.setExpanded(True)
                group.setExpanded(True)

        def task():
            for event in client.search(query, cancelled):
                self.dispatch.finished.emit(receive, event, None)

        def finished(_value, error):
            if view != self.view:
                return
            partial = f" · unavailable: {', '.join(dict.fromkeys(failures))}" if failures else ""
            self.note(error or f"{self.table.rowCount()} matching tracks{partial}")

        self.run_task(task, finished)

    def append_tracks(self, tracks):
        for track in tracks:
            duration = track.get("duration_seconds")
            length = f"{duration // 60}:{duration % 60:02}" if isinstance(duration, int) else ""
            memberships = ", ".join(playlist["name"] for playlist in track.get("playlists", []))
            values = (
                track["title"], track.get("artist"), self.source_names.get(track["source_id"], track["source_id"]),
                length, track.get("bpm"), track.get("key"), memberships, self.file_status(track),
            )
            row = self.table.rowCount()
            self.table.insertRow(row)
            for column, value in enumerate(values):
                cell = QTableWidgetItem("" if value is None else str(value))
                if column == 0:
                    cell.setData(ROLE, track)
                self.table.setItem(row, column, cell)
        if self.table.rowCount() and self.table.currentRow() < 0 and not self.tree.hasFocus():
            self.table.selectRow(0)

    def file_status(self, track):
        if track["id"] in self.prepared:
            return "Ready"
        if track["id"] in self.preparing:
            return "Fetching…"
        return "" if track.get("audio_available", True) else "Unavailable"

    def refresh_track(self, track):
        for row in range(self.table.rowCount()):
            if self.table.item(row, 0).data(ROLE)["id"] == track["id"]:
                self.table.item(row, len(COLUMNS) - 1).setText(self.file_status(track))

    # ---- download and deck load -------------------------------------------
    def prepare_track(self, after=None):
        track = self.table.selected_track()
        if not self.client or not track or not track.get("audio_available", True):
            return
        identity = track["id"]
        if identity in self.prepared and self.prepared[identity].is_file():
            if after:
                after(track)
            else:
                self.note(f"Ready: {track['title']}")
            return
        if identity in self.preparing:
            return
        client, generation = self.client, self.generation
        self.preparing.add(identity)
        self.refresh_track(track)
        self.note(f"Downloading {track['title']}…")

        def ready(path, error):
            if generation != self.generation:
                return
            self.preparing.discard(identity)
            if path:
                self.prepared[identity] = path
            self.refresh_track(track)
            if error:
                self.wanted = None
                self.note(error)
            elif after:
                after(track)
            else:
                self.note(f"Ready: {track['title']}")

        self.run_task(lambda: client.download(track, self.downloads), ready)

    def load_to(self, side):
        track = self.table.selected_track()
        if not track:
            self.note("Select a track first.")
            return
        if not track.get("audio_available", True):
            self.note("This track has no downloadable audio.")
            return
        if self.dragging:
            self.note("A deck load is already in progress.")
            return
        self.wanted = (track["id"], side)
        self.prepare_track(after=lambda t: self.finish_load(t, side))

    def finish_load(self, track, side):
        if self.wanted != (track["id"], side):
            return                       # selection or request changed while downloading
        self.wanted = None
        selected = self.table.selected_track()
        if not selected or selected["id"] != track["id"]:
            self.note(f"Ready: {track['title']} (selection changed, not loaded).")
            return
        self.start_deck_drag(track, side)

    def start_deck_drag(self, track, side):
        found = winloader.find_scratch_live()
        if not found:
            self.note("Scratch Live is not open.")
            return
        hwnd, (left, top, right, bottom) = found
        fx, fy = self.options.targets[side]
        target = (left + (right - left) * fx, top + (bottom - top) * fy)
        if not winloader.scratch_live_visible_at(hwnd, target):
            self.note(f"The {side} deck is covered. Move this window below the decks (F2) and try again.")
            return
        row = self.table.currentRow()
        self.table.scrollToItem(self.table.item(row, 0))
        center = self.table.visualItemRect(self.table.item(row, 0)).center()
        center.setX(min(center.x(), 40))
        ratio = self.devicePixelRatioF()
        global_point = self.table.viewport().mapToGlobal(center)
        start = (global_point.x() * ratio, global_point.y() * ratio)
        if not self.table.viewport().rect().contains(center):
            self.note("The selected row is not visible.")
            return
        if winloader.root_window_at(start) != int(self.winId()):
            winloader.bring_to_front(int(self.winId()))
            if winloader.root_window_at(start) != int(self.winId()):
                self.note("This window is covered by another window. Bring it to the front and try again.")
                return
        self.dragging = True
        self.note(f"Loading {track['title']} onto the {side} deck…")
        restore = winloader.cursor_position()

        def run():
            try:
                winloader.drag_between(start, target, restore)
            finally:
                self.dispatch.finished.emit(done, None, None)

        def done(_value, _error):
            self.dragging = False
            self.note(f"Sent {track['title']} to the {side} deck.")

        threading.Thread(target=run, daemon=True).start()

    def closeEvent(self, event):
        self.search_stop.set()
        self.worker.shutdown(wait=False, cancel_futures=True)
        super().closeEvent(event)


def parse_point(text):
    x, y = (float(part) for part in text.split(","))
    return x, y


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--server", help="Crate Revenant URL, for example http://<server>:8080")
    parser.add_argument("--left", type=parse_point, default=DECK_TARGETS["left"],
                        help="left deck drop point as window fractions x,y")
    parser.add_argument("--right", type=parse_point, default=DECK_TARGETS["right"],
                        help="right deck drop point as window fractions x,y")
    options, qt_args = parser.parse_known_args()
    options.targets = {"left": options.left, "right": options.right}

    app = QApplication([sys.argv[0]] + qt_args)
    app.setOrganizationName("Crate Revenant")
    app.setApplicationName("Scratch Live Companion")
    app.setStyle("Fusion")
    app.setStyleSheet("""
        QWidget { background: #191e24; color: #e7edf3; }
        QTreeWidget, QTableWidget, QLineEdit { background: #101419; alternate-background-color: #181d23;
            border: 1px solid #39434f; selection-background-color: #285159; }
        QLineEdit, QPushButton { padding: 5px; }
        QHeaderView::section { background: #27313b; padding: 4px; border: 0; }
        QPushButton { background: #29434a; border: 1px solid #537078; border-radius: 3px; }
        QPushButton:disabled { background: #252a31; color: #85909d; }
        QTreeWidget:focus, QTableWidget:focus, QLineEdit:focus { border: 1px solid #78c6bb; }
    """)
    window = Companion(options)
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
