"""Entry point of TradeBlackbox.exe (stage 9c).

A double click starts the app page (`blackbox app`). Any arguments run the command line as usual,
for example `TradeBlackbox.exe self-test`. When a double-clicked start fails, the window waits
for Enter so the error can be read before the console closes.
"""

import sys

from blackbox.__main__ import main


def run() -> int:
    double_click = len(sys.argv) == 1
    try:
        code = main(sys.argv[1:] or ["app"])
    except SystemExit as exc:  # argparse errors
        code = exc.code if isinstance(exc.code, int) else 1
    except Exception as exc:
        print(f"Trade Blackbox stopped: {type(exc).__name__}: {exc}", file=sys.stderr)
        code = 1
    if double_click and code:
        try:
            input("Press Enter to close this window.")
        except (EOFError, KeyboardInterrupt):
            pass
    return code


if __name__ == "__main__":
    sys.exit(run())
