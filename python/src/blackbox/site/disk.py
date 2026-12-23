"""Room on the disk the traders are recorded to (D130).

The website looks at it once an hour, and again before it takes a new key. Below
`BLACKBOX_DISK_WARN_GB` the operator gets a mail; below `BLACKBOX_DISK_STOP_GB` a new key is not
taken either and its trader joins the waiting list, so the room left is for those who are recorded
already. The operator is told again once a day while it lasts, and when there is room again.
"""

from __future__ import annotations

import shutil
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

GB = 1 << 30
WARN_GB, STOP_GB = 10.0, 5.0
EVERY_S = 3600.0
AGAIN_S = 24 * 3600.0
BACK = 1.1  # room again only a tenth above the limit: no mail at every look around it
OK, LOW, FULL = 0, 1, 2


class DiskGuard:
    def __init__(
        self,
        folder: Path,
        tell: Callable[[str, str], None],
        *,
        warn_gb: float = WARN_GB,
        stop_gb: float = STOP_GB,
        status: Callable[[str], None] = print,
        usage: Callable[[Path], Any] = shutil.disk_usage,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """`tell(subject, text)`: the note to the operator. A limit of 0 is off."""
        self.folder = Path(folder)
        self.tell = tell
        self.limits = {LOW: warn_gb, FULL: stop_gb}
        self.status = status
        self.usage = usage
        self.clock = clock
        self.level = OK
        self.told = 0.0
        self.failing = False

    def _room(self) -> tuple[float, float] | None:
        """(free, whole) in GB, None when the system does not say."""
        folder = self.folder
        while not folder.exists() and folder != folder.parent:
            folder = folder.parent  # nobody was recorded yet
        try:
            found = self.usage(folder)
        except OSError as exc:
            if not self.failing:
                self.status(f"site: the free space is not known ({type(exc).__name__})")
            self.failing = True
            return None
        self.failing = False
        return found.free / GB, found.total / GB

    def full(self) -> bool:
        """No room for one more trader, looked at now. Unknown is not full."""
        room = self._room()
        return room is not None and room[0] < self.limits[FULL]

    def look(self) -> None:
        """One look: tells the operator of a change, and once a day while the room is short."""
        room = self._room()
        if room is None:
            return
        free, whole = room
        level = FULL if free < self.limits[FULL] else LOW if free < self.limits[LOW] else OK
        if level < self.level and free < self.limits[self.level] * BACK:
            level = self.level
        now = self.clock()
        if level == self.level and (level == OK or now - self.told < AGAIN_S):
            return
        self.level, self.told = level, now
        have = f"{free:.1f} GB of {whole:.0f} GB are free on the disk of the recordings."
        if level == FULL:
            subject = "the disk is nearly full, no new keys"
            text = (
                f"{have} New keys are not taken now: a trader who connects one joins the waiting "
                "list. The traders connected already are recorded as before. Make room on the disk."
            )
        elif level == LOW:
            subject = "the disk is filling up"
            text = f"{have} Recording goes on."
            if self.limits[FULL]:
                text += f" Below {self.limits[FULL]:g} GB new keys are not taken."
        else:
            subject = "there is room on the disk again"
            text = f"{have} New keys are taken."
        self.status(f"site: {subject}: {have}")
        self.tell(subject, text)

    def start(self, every_s: float = EVERY_S) -> threading.Thread:
        """Look now and then, beside the website, until it ends."""

        def run() -> None:
            while True:
                try:
                    self.look()
                except Exception as exc:  # the next look comes all the same
                    self.status(f"site: disk: {type(exc).__name__}")
                time.sleep(every_s)

        thread = threading.Thread(target=run, name="disk", daemon=True)
        thread.start()
        return thread
