"""The sounds of the alerts (stage 7, D134): what is heard now, how loud, and how often.

One `Sound` stands between the alerts and whoever makes the noise. The rules tell it two things:
an alert came (`play`), and which causes are still there (`stand`). The Windows program plays the
sounds itself through `winsound`, also with the browser closed; on the website the page of the
session screen plays them from what `state` says, and nothing is played here.

Playing opens the sound device and can stall, so it has a thread of its own: the recorder's asyncio
thread only leaves a note (a BehaviorAlerter lesson). Of several alerts at once the most urgent one
is heard. A repeat is no alert in a queue: before each time it is asked again whether its cause is
still there, so it ends with the cause and never lags behind.
"""

from __future__ import annotations

import io
import json
import os
import sys
import threading
import time
import wave
from array import array
from collections import deque
from collections.abc import Callable, Iterable
from importlib import resources
from pathlib import Path
from typing import Any

from ..rawlog import now_ms
from .engine import Cause
from .settings import SOUND_PARAMS
from .signals import BY_NAME, KINDS, OFF, RANK, REPEAT

GATHER_SEC = 0.1  # alerts of one moment arrive one after another: wait for the most urgent one
TOLD_MS = 60_000  # a page is told of the alerts this long
RETRY_SEC = 2.0  # after a sound that could not be played
MUTED_FILE = "sounds_muted.json"  # in the data folder, so that a restart does not sound again

Player = Callable[[bytes], None]  # plays a .wav and returns when it has ended


def winsound_player() -> Player | None:
    if sys.platform != "win32":
        return None
    import winsound

    def play(data: bytes) -> None:
        winsound.PlaySound(data, winsound.SND_MEMORY | winsound.SND_NODEFAULT)

    return play


def scaled(data: bytes, percent: int) -> bytes:
    """A .wav at `percent` of its loudness. One that is not plain PCM stays as it is."""
    if percent >= 100:
        return data
    try:
        with wave.open(io.BytesIO(data)) as w:
            params, frames = w.getparams(), w.readframes(w.getnframes())
    except (wave.Error, EOFError):
        return data
    width = params.sampwidth
    if width == 1:  # unsigned, silence is 128
        frames = bytes(128 + (b - 128) * percent // 100 for b in frames)
    elif width in (2, 4):
        values = array("h" if width == 2 else "i", frames)
        if sys.byteorder == "big":
            values.byteswap()
        values = array(values.typecode, (v * percent // 100 for v in values))
        if sys.byteorder == "big":
            values.byteswap()
        frames = values.tobytes()
    else:
        frames = b"".join(
            (int.from_bytes(frames[i : i + width], "little", signed=True) * percent // 100)
            .to_bytes(width, "little", signed=True)
            for i in range(0, len(frames) - width + 1, width)
        )  # fmt: skip
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(params.nchannels)
        w.setsampwidth(width)
        w.setframerate(params.framerate)
        w.writeframes(frames)
    return out.getvalue()


def sound_of(kind: str, settings: dict[str, Any], volume: int | None = None) -> bytes:
    """The .wav of a row at the volume set: the trader's own file, else ours."""
    name = BY_NAME[kind].sound
    data = None
    if settings.get(name):
        try:
            data = Path(settings[name]).read_bytes()
        except OSError:  # moved away since the settings were read
            pass
    if data is None:
        data = resources.files("blackbox").joinpath(f"web/sounds/{name}.wav").read_bytes()
    return scaled(data, settings["volume"] if volume is None else volume)


class Sound:
    def __init__(
        self,
        settings: dict[str, Any] | None = None,
        player: Player | None = None,
        *,
        page: bool = False,
        folder: Path | None = None,
        clock: Callable[[], int] = now_ms,
    ) -> None:
        self.player = player  # None: nothing is played here
        self.page = page  # the page of the session screen plays the sounds (the website)
        self.clock = clock
        self.errors = 0
        self.changes = 0  # grows with everything a page should see at once
        self._wake = threading.Condition()
        self._thread: threading.Thread | None = None
        self._closing = False
        self._waiting: set[str] = set()  # alerts not played yet
        self._told: deque[tuple[int, str]] = deque(maxlen=20)  # (id, kind): the id is its PC time
        self._causes: tuple[Cause, ...] = ()
        self.begin(settings, folder)

    @property
    def available(self) -> bool:
        return self.player is not None

    def begin(self, settings: dict[str, Any] | None = None, folder: Path | None = None) -> None:
        """A recording starts: its settings, and the folder that keeps what was muted."""
        self.settings = {p.name: p.default for p in SOUND_PARAMS} | (settings or {})
        self.folder = folder
        self._muted = _read_muted(folder)

    def configure(self, settings: dict[str, Any]) -> None:
        """New settings, in force at once (the card "Sounds")."""
        with self._wake:
            if settings != self.settings:
                self.settings = dict(settings)
                self._changed()

    def mode(self, kind: str) -> str:
        return self.settings[f"{kind}_mode"] if self.settings["on"] else OFF

    # ---- from the alerts; never blocks

    def play(self, kind: str | None) -> None:
        """An alert came: its sound, once."""
        if kind is None or self.mode(kind) == OFF:
            return
        with self._wake:
            self._told.append((max(self.clock(), self._told[-1][0] + 1 if self._told else 0), kind))
            self._waiting.add(kind)
            self._changed()

    def stand(self, causes: Iterable[Cause]) -> None:
        """The causes that are still there, as things are now (`Engine.causes`)."""
        now = tuple(causes)
        if [c.id for c in now] == [c.id for c in self._causes]:
            return
        with self._wake:
            self._causes = now
            self._changed()

    def _changed(self) -> None:
        self.changes += 1
        if self.player is None:
            self._waiting.clear()
            return
        if self._thread is None:
            self._closing = False
            self._thread = threading.Thread(target=self._run, name="alert-sound", daemon=True)
            self._thread.start()
        self._wake.notify_all()

    # ---- the repeat

    def _repeating(self) -> list[Cause]:
        """The causes whose sound is set to repeat, the most urgent first, muted ones too."""
        found = [c for c in self._causes if self.mode(c.kind) == REPEAT]
        return sorted(found, key=lambda c: (RANK[c.kind], c.since))

    def _heard(self) -> Cause | None:
        """One repeat at a time: the most urgent cause that is not muted."""
        return next((c for c in self._repeating() if c.id not in self._muted), None)

    def mute(self, cause_id: str, on: bool = True) -> bool:
        """Silence the repeat of this one case, or let it sound again. A cause that comes back is a
        new case. False when the cause is gone already."""
        with self._wake:
            known = {c.id for c in self._causes}
            if cause_id not in known:
                return False
            self._muted = (self._muted & known) | {cause_id} if on else self._muted - {cause_id}
            self._changed()
        _write_muted(self.folder, self._muted)
        return True

    # ---- for the session screen

    def held(self) -> set[tuple[int, int | None, str]]:
        """The alerts whose sound repeats: their card stays on the screen as long."""
        return {(c.alert.account, c.alert.trade_no, c.alert.code) for c in self._repeating()}

    def state(self) -> dict[str, Any] | None:
        """What the session screen shows and, on the website, plays. None: no sound here."""
        if self.player is None and not self.page:
            return None
        with self._wake:
            since = self.clock() - TOLD_MS
            told = [(i, k) for i, k in self._told if i >= since]
            shown = self._heard() or next(iter(self._repeating()), None)
            muted = shown is not None and shown.id in self._muted
        repeat = None
        if shown is not None:
            row = BY_NAME[shown.kind]
            repeat = {
                "id": shown.id,
                "kind": row.name,
                "sound": row.sound,
                "gap_sec": row.gap_sec,
                "until": row.until,
                "muted": muted,
            }
        return {
            "page": self.page,
            "on": any(self.mode(k.name) != OFF for k in KINDS),
            "volume": self.settings["volume"],
            "told": [
                {"id": i, "sound": BY_NAME[k].sound, "rank": RANK[k]} for i, k in told
            ],
            "repeat": repeat,
        }  # fmt: skip

    # ---- the program's own player

    def listen(self, kind: str, volume: int | None = None) -> bool:
        """The button "Listen": always heard, also with this sound or all of them off."""
        if self.player is None:
            return False
        try:
            self.player(sound_of(kind, self.settings, volume))
        except Exception:  # no device
            self.errors += 1
            return False
        return True

    def close(self, timeout: float = 2.0) -> None:
        """The recording ends: a sound that waits is still played, nothing repeats."""
        self.stand(())
        with self._wake:
            thread, self._closing = self._thread, True
            self._wake.notify_all()
        if thread is not None:
            thread.join(timeout)

    def _due(self, ended: float) -> float | None:
        """Seconds until the next sound; None = nothing to play."""
        if self._waiting:
            return 0.0
        cause = self._heard()
        if cause is None:
            return None
        return max(0.0, ended + (BY_NAME[cause.kind].gap_sec or 0.0) - time.monotonic())

    def _run(self) -> None:
        assert self.player is not None
        ended = float("-inf")
        while True:
            with self._wake:
                due = self._due(ended)
                if due is None and self._closing:
                    self._thread = None
                    return
                if due != 0:
                    self._wake.wait(due)
                    continue
                gather = bool(self._waiting)
            if gather:
                time.sleep(GATHER_SEC)
            with self._wake:
                if self._waiting:
                    kind = min(self._waiting, key=RANK.__getitem__)
                    self._waiting.clear()
                else:
                    cause = self._heard()
                    if cause is None:
                        continue
                    kind = cause.kind
                settings = self.settings
                if self.mode(kind) == OFF:
                    continue
            try:
                self.player(sound_of(kind, settings))
                ended = time.monotonic()
            except Exception:  # a broken device or file must not end the thread
                self.errors += 1
                ended = time.monotonic() + RETRY_SEC


def _read_muted(folder: Path | None) -> set[str]:
    try:
        saved = json.loads((folder / MUTED_FILE).read_text("utf-8")) if folder else []
    except (OSError, ValueError):
        return set()
    return {x for x in saved if isinstance(x, str)} if isinstance(saved, list) else set()


def _write_muted(folder: Path | None, muted: set[str]) -> None:
    if folder is None:
        return
    try:
        tmp = folder / f"{MUTED_FILE}.tmp"
        tmp.write_text(json.dumps(sorted(muted)), encoding="utf-8")
        os.replace(tmp, folder / MUTED_FILE)
    except OSError:  # it stays muted until the recording ends
        pass
