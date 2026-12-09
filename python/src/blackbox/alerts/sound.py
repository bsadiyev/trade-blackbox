"""Alert sounds on Windows (stage 7): standard library `winsound`, played on a worker thread.

Playing opens the sound device and reads a file, which can stall; the recorder's asyncio thread
only puts the severity on a short queue (a BehaviorAlerter lesson). When several alerts come at
once, sounds beyond the queue are dropped rather than played for a minute. On other systems there
is no sound.
"""

from __future__ import annotations

import queue
import sys
import threading
from collections.abc import Callable

# Windows system sounds by severity, used when `[sound]` names no file.
SYSTEM_SOUNDS = {
    "info": "SystemAsterisk",
    "pause": "SystemExclamation",
    "violation": "SystemHand",
    "limit": "SystemHand",
}
QUEUE_SIZE = 3

Player = Callable[[str, bool], None]  # (alias or file path, is_file)


def winsound_player() -> Player | None:
    if sys.platform != "win32":
        return None
    import winsound

    def play(name: str, is_file: bool) -> None:
        flag = winsound.SND_FILENAME if is_file else winsound.SND_ALIAS
        winsound.PlaySound(name, flag | winsound.SND_NODEFAULT)  # waits until it ends

    return play


class Sound:
    def __init__(self, files: dict[str, str], player: Player | None = None) -> None:
        self.files = files
        self.player = player
        self._queue: queue.Queue[str | None] = queue.Queue(maxsize=QUEUE_SIZE)
        self._thread: threading.Thread | None = None
        self.errors = 0

    @property
    def available(self) -> bool:
        return self.player is not None

    def play(self, severity: str) -> None:
        """Queue one sound; never blocks."""
        if self.player is None:
            return
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="alert-sound", daemon=True)
            self._thread.start()
        try:
            self._queue.put_nowait(severity)
        except queue.Full:
            pass

    def close(self, timeout: float = 2.0) -> None:
        if self._thread is None:
            return
        try:
            self._queue.put(None, timeout=timeout)
        except queue.Full:
            return
        self._thread.join(timeout)

    def _run(self) -> None:
        assert self.player is not None
        while True:
            severity = self._queue.get()
            if severity is None:
                return
            path = self.files.get(severity, "")
            try:
                if path:
                    self.player(path, True)
                else:
                    self.player(SYSTEM_SOUNDS.get(severity, "SystemHand"), False)
            except Exception:  # a broken device or file must not end the thread
                self.errors += 1
