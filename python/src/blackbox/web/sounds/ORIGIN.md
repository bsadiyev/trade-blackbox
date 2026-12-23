# Alert sounds: origin and license

Every file here is computed by a script (`python scripts/sounds.py <folder>`, standard library only). No recording,
sample, sound library or generator was used, so there is no third-party license. The files have the license of the
repository (MIT). The same script writes the same bytes on every run.

The idea is an airplane's signals. Only rhythm and pitch follow the real ones; the tones are sums of sine waves.

| File | Used for | Follows | Length | Loudness |
|---|---|---|---|---|
| `info.wav` | info | cabin chime, one high tone, 587 Hz | 0.60 s | -27 LUFS |
| `pause.wav` | pause; position without a stop | cabin chime, high then low, 587 and 494 Hz | 1.40 s | -23 LUFS |
| `violation.wav` | violation | takeoff configuration warning, 1418 and 1617 Hz, three pulses | 1.37 s | -21 LUFS |
| `limit.wav` | limit | cabin chime, one low tone, an octave lower and longer | 1.50 s | -23 LUFS |
| `after_limit.wav` | entry after the limit | evacuation signal, 2695 Hz, eight quick pulses | 1.22 s | -21 LUFS |
| `no_plan.wav` | entry without a day plan | the chime of `pause.wav`, twice and faster | 1.10 s | -21 LUFS |

Format: WAV, PCM 16 bit, mono, 22.05 kHz. One file serves both Windows and a browser. Loudness is the loudest 400 ms
by ITU-R BS.1770. Made on 2026-12-23.
