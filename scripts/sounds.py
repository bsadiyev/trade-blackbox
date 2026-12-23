"""Compute the alert sounds: no samples, no recordings, no outside service (D134).

    python scripts/sounds.py python/src/blackbox/web/sounds

Standard library only. Every run writes the same bytes. The idea is an airplane's signals: only the
rhythm and the pitch follow the real ones, the tones are sums of sine waves. `docs/sounds.md` says
what each sound stands for, `web/sounds/ORIGIN.md` lists the files.
"""

from __future__ import annotations

import math
import struct
import sys
import wave
from collections.abc import Callable
from pathlib import Path

# The highest partial is 5390 Hz, so this rate loses nothing, and one file of 26 to 66 KB serves
# both Windows and a browser.
RATE = 22050
PEAK = 10 ** (-3 / 20)  # no sample above -3 dBFS

# How loud each sound is (LUFS, the loudest 400 ms). A step quieter for what can wait; `limit` is
# below `violation` on purpose: it ends the day, it does not shout.
LOUDNESS = {
    "info": -27.0,
    "pause": -23.0,
    "limit": -23.0,
    "violation": -21.0,
    "after_limit": -21.0,
    "no_plan": -21.0,
}

# The two tones of an airliner's cabin chime.
HIGH, LOW = 587.33, 493.88
CHIME = ((1, 1.0, 1.0), (2, 0.20, 0.6), (3, 0.09, 0.4), (4, 0.03, 0.25))
Partials = list[tuple[float, float, float]]  # (ratio, level, decay time in s)


def blank(seconds: float) -> list[float]:
    return [0.0] * int(seconds * RATE)


def tone(out: list[float], at: float, freq: float, partials: Partials, attack: float) -> None:
    """Add one struck tone at `at` seconds: partials that fade, each at its own pace."""
    start = int(at * RATE)
    for ratio, level, decay in partials:
        w = 2 * math.pi * freq * ratio / RATE
        for i in range(len(out) - start):
            t = i / RATE
            env = math.exp(-t / decay)
            if t < attack:
                env *= 0.5 - 0.5 * math.cos(math.pi * t / attack)
            out[start + i] += level * env * math.sin(w * i)


def chime(decay: float) -> Partials:
    return [(ratio, level, part * decay) for ratio, level, part in CHIME]


def pulses(
    count: int, on: float, off: float, freqs: list[tuple[float, float]], attack: float
) -> list[float]:
    """`count` steady tones with pauses. `freqs`: (Hz, level). Edges are rounded, so no clicks."""
    out = blank(count * (on + off) - off + 0.08)
    for n in range(count):
        start = int(n * (on + off) * RATE)
        size = int(on * RATE)
        for i in range(size):
            edge = min(i, size - 1 - i) / (attack * RATE)
            env = 0.5 - 0.5 * math.cos(math.pi * min(1.0, edge))
            out[start + i] += env * sum(
                level * math.sin(2 * math.pi * f * i / RATE) for f, level in freqs
            )
    return out


def info() -> list[float]:
    """One high chime: a passenger calls the crew. Shorter than in a cabin."""
    out = blank(0.60)
    tone(out, 0, HIGH, chime(0.14), attack=0.005)
    return out


def pause() -> list[float]:
    """High, then low: a call to the crew, the seat belt sign."""
    out = blank(1.40)
    tone(out, 0, HIGH, chime(0.24), attack=0.006)
    tone(out, 0.42, LOW, chime(0.30), attack=0.006)
    return out


def limit() -> list[float]:
    """One low chime, the seat belt sign at the gate: the flight is over. An octave below the
    cabin's low tone and long, because 587 and 494 Hz alone are too close to tell apart."""
    out = blank(1.50)
    body = [(1, 0.70, 0.50), (2, 0.85, 0.42), (3, 0.30, 0.25), (4, 0.16, 0.18), (6, 0.04, 0.08)]
    tone(out, 0, LOW / 2, body, attack=0.010)
    return out


def violation() -> list[float]:
    """A takeoff begun with the airplane not set for it: a buzz of two tones 8:7 apart."""
    return pulses(3, 0.23, 0.30, [(1418, 1.0), (1617, 0.8), (2426, 0.25)], attack=0.012)


def after_limit() -> list[float]:
    """Leave now: a fast even pulse, one in 0.15 s."""
    return pulses(8, 0.09, 0.06, [(2695, 1.0), (5390, 0.15)], attack=0.010)


def no_plan() -> list[float]:
    """The chime of `pause` twice and fast: the same voice, no longer asking."""
    out = blank(1.10)
    for n, freq in enumerate((HIGH, LOW, HIGH, LOW)):
        tone(out, n * 0.17, freq, chime(0.10), attack=0.003)
    return out


SOUNDS: dict[str, Callable[[], list[float]]] = {
    "info": info,
    "pause": pause,
    "violation": violation,
    "limit": limit,
    "after_limit": after_limit,
    "no_plan": no_plan,
}


def _biquad(x: list[float], b: tuple, a: tuple) -> list[float]:
    x1 = x2 = y1 = y2 = 0.0
    out = []
    for v in x:
        y = b[0] * v + b[1] * x1 + b[2] * x2 - a[0] * y1 - a[1] * y2
        x2, x1, y2, y1 = x1, v, y1, y
        out.append(y)
    return out


def _k_weight(x: list[float]) -> list[float]:
    """The two filters of ITU-R BS.1770, computed for the sample rate."""
    # high shelf: the head lifts the highs by about 4 dB
    k = math.tan(math.pi * 1681.974450955533 / RATE)
    q, vh = 0.7071752369554196, 10 ** (3.999843853973347 / 20)
    vb = vh**0.4996667741545416
    a0 = 1 + k / q + k * k
    x = _biquad(
        x,
        ((vh + vb * k / q + k * k) / a0, 2 * (k * k - vh) / a0, (vh - vb * k / q + k * k) / a0),
        (2 * (k * k - 1) / a0, (1 - k / q + k * k) / a0),
    )
    # high pass: the ear hears little of the lowest tones
    k = math.tan(math.pi * 38.13547087602444 / RATE)
    q = 0.5003270373238773
    a0 = 1 + k / q + k * k
    return _biquad(x, (1.0, -2.0, 1.0), (2 * (k * k - 1) / a0, (1 - k / q + k * k) / a0))


def loudness(x: list[float]) -> float:
    """The loudest 400 ms in LUFS. A shorter sound is measured with silence after it."""
    size = int(RATE * 0.4)
    y = _k_weight(x + [0.0] * max(0, size - len(x)))
    total = [0.0]
    for v in y:
        total.append(total[-1] + v * v)
    step = RATE // 100
    best = max(total[i + size] - total[i] for i in range(0, len(y) - size + 1, step))
    return -0.691 + 10 * math.log10(best / size) if best > 0 else -math.inf


def finish(x: list[float], target: float) -> list[float]:
    """Fade the last 60 ms to zero and set the loudness."""
    fade = int(0.06 * RATE)
    for i in range(fade):
        x[-1 - i] *= 0.5 - 0.5 * math.cos(math.pi * i / fade)
    gain = 10 ** ((target - loudness(x)) / 20)
    x = [v * gain for v in x]
    top = max(map(abs, x))
    if top > PEAK:
        raise SystemExit(f"peak {20 * math.log10(top):.1f} dBFS: lower the target or soften it")
    return x


def write(path: Path, x: list[float]) -> None:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(struct.pack(f"<{len(x)}h", *(round(v * 32767) for v in x)))


def main(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    for name, make in SOUNDS.items():
        write(folder / f"{name}.wav", finish(make(), LOUDNESS[name]))


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: python scripts/sounds.py <folder>")
    main(Path(sys.argv[1]))
