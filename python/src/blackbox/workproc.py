"""The other end of `unattended.in_process`: one piece of work in a plain child process.

`python -m blackbox.workproc` reads a pickled ``(function, args)`` on stdin, runs it and writes a
pickled ``(True, result)`` or ``(False, exception)`` on stdout. What the work prints goes to stderr,
so it reaches the recorder's output without spoiling the answer. A plain process, not
`multiprocessing`: no helper process stays behind in the recorder after the work (D74).
"""

from __future__ import annotations

import contextlib
import os
import pickle
import sys


def main() -> int:
    if hasattr(os, "nice"):  # the recorder comes first on a server with one core
        with contextlib.suppress(OSError):
            os.nice(10)
    answer = sys.stdout.buffer
    sys.stdout = sys.stderr
    work, args = pickle.load(sys.stdin.buffer)
    try:
        result: tuple = (True, work(*args))
    except Exception as exc:
        result = (False, exc)
    try:
        data = pickle.dumps(result)
    except Exception as exc:  # an answer that does not pickle: say what kind of error it was
        data = pickle.dumps(
            (False, RuntimeError(f"the answer did not pickle ({type(exc).__name__})"))
        )
    answer.write(data)
    answer.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
