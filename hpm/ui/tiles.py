"""Online map, off unless the user turns it on in the settings: the tiles of OpenStreetMap.

What is sent: the numbers of the squares of the map being looked at (so the places of the photos, the more
precisely the more one zooms in)
and, as for any site, the address of the connection. Never photos, names or coordinates. It follows the
tile usage policy (https://operations.osmfoundation.org/policies/tiles/): only the squares in the window are
asked, they are kept on disk for as long as the server says, and the app identifies itself."""
from __future__ import annotations

import os
import time
from collections import OrderedDict

from PySide6.QtCore import QObject, QTimer, QUrl, Signal
from PySide6.QtGui import QPixmap

from .. import __version__

URL = "https://tile.openstreetmap.org/{z}/{x}/{y}.png"
SIDE = 256            # pixels of a tile
MAX_ZOOM = 19
SETTING = "map/online"
_MEM_TILES = 300      # ~260 KB each
_DISK_BYTES = 100 * 1024 * 1024
_RETRY = 30           # seconds before asking again for a tile that didn't arrive

Key = tuple[int, int, int]  # zoom, column, row


class Tiles(QObject):
    changed = Signal()  # turned on or off
    ready = Signal()    # new tiles, or the network has gone or come back

    def __init__(self, settings, cache_dir: str, parent=None):
        super().__init__(parent)
        self.settings = settings
        self.folder = os.path.join(cache_dir, "map")
        self.on = settings.value(SETTING, False, type=bool)
        self.error = False  # the last request failed
        self._net = None    # made at the first request: without the online map, the network isn't touched
        self._mem: OrderedDict[Key, QPixmap] = OrderedDict()
        self._pending: dict[Key, object] = {}
        self._failed: dict[Key, float] = {}
        self._wanted: dict[int, set[Key]] = {}  # by each map open
        self._retry = QTimer(self, singleShot=True, interval=_RETRY * 1000 + 500)
        self._retry.timeout.connect(self.ready)

    def sync(self):
        """The setting may have changed."""
        on = self.settings.value(SETTING, False, type=bool)
        if on == self.on:
            return
        self.on, self.error = on, False
        self._failed.clear()
        if not on:  # nothing stays of the places seen
            self._wanted.clear()
            self._drop_unwanted()
            self._mem.clear()
            self._manager().cache().clear()
        self.changed.emit()

    def get(self, key: Key) -> QPixmap | None:
        pm = self._mem.get(key)
        if pm is not None:
            self._mem.move_to_end(key)
        return pm

    def want(self, owner: QObject, keys: list[Key]):
        """The tiles a map is showing, the most useful first. The requests for those no longer in sight stop."""
        if not self.on:
            return
        self._wanted[id(owner)] = set(keys)
        self._drop_unwanted()
        now = time.monotonic()
        for key in keys:
            if key not in self._mem and key not in self._pending and now - self._failed.get(key, -_RETRY) >= _RETRY:
                self._ask(key)

    def release(self, owner: QObject):
        self._wanted.pop(id(owner), None)
        self._drop_unwanted()

    def _drop_unwanted(self):
        wanted = set().union(*self._wanted.values())
        for key in [k for k in self._pending if k not in wanted]:
            self._pending.pop(key).abort()

    def _manager(self):
        if self._net is None:
            from PySide6.QtNetwork import QNetworkAccessManager, QNetworkDiskCache
            self._net = QNetworkAccessManager(self)
            self._net.setTransferTimeout(20_000)
            cache = QNetworkDiskCache(self._net)
            cache.setCacheDirectory(self.folder)
            cache.setMaximumCacheSize(_DISK_BYTES)
            self._net.setCache(cache)
        return self._net

    def _ask(self, key: Key):
        from PySide6.QtNetwork import QNetworkRequest
        z, x, y = key
        request = QNetworkRequest(QUrl(URL.format(z=z, x=x, y=y)))
        request.setHeader(QNetworkRequest.KnownHeaders.UserAgentHeader, f"HomePhotoManager/{__version__}")
        reply = self._pending[key] = self._manager().get(request)
        reply.finished.connect(lambda: self._arrived(key, reply))

    def _arrived(self, key: Key, reply):
        reply.deleteLater()
        if self._pending.get(key) is not reply:  # no longer needed
            return
        del self._pending[key]
        pm = QPixmap()
        if reply.error() == reply.NetworkError.NoError and pm.loadFromData(reply.readAll()):
            self._failed.pop(key, None)
            self.error = False
            self._mem[key] = pm
            while len(self._mem) > _MEM_TILES:
                self._mem.popitem(last=False)
        else:
            self._failed[key] = time.monotonic()
            self.error = True
            self._retry.start()
        self.ready.emit()
