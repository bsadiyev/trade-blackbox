"""`scripts/preview.py` starts and its moments show what they name."""

import importlib.util
import os
import re
import time
from html import unescape
from pathlib import Path

from starlette.testclient import TestClient

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "preview.py"
spec = importlib.util.spec_from_file_location("preview", SCRIPT)
preview = importlib.util.module_from_spec(spec)
spec.loader.exec_module(preview)

SITE = "https://preview.test"


def test_a_moment_is_shown_and_the_trader_pages_are_open(tmp_path):
    app, worker = preview.build(tmp_path, SITE, preview.LOGS)
    c = TestClient(app, base_url=SITE)
    index = c.get("/preview").text
    assert index.count("<h2>") == 1 + len(preview.LOGS)

    alert = r'href="(/preview/[\d-]+/\d+)">(?:info|pause|violation|limit): ([^<]+)<'
    links = re.findall(alert, index)
    assert len(links) > 10
    for link, message in links:
        assert c.get(link).url.path == "/demo/dashboard/"
        view = c.get("/demo/dashboard/api/view").json()
        assert view["day"] in link
        assert unescape(message) in {a["message"] for a in view["alerts"]}
    assert c.get("/preview/2020-01-01/5").status_code == 404

    end = re.findall(r'href="(/preview/2026-11-16/\d+)"', index)[-1]
    c.get(end)
    assert c.get("/demo/reports/report_2026-11-16.html").status_code == 200

    state = c.get("/my/api/state").json()
    assert state["key"]["saved"] and state["reports"] == ["report_2026-12-02.html"]
    newest = worker.records[worker.next - 1]["recv_ms"]
    assert 0 <= time.time() * 1000 - newest < 60_000  # the recording has reached now


def test_folders_of_killed_previews_are_deleted_after_a_day(tmp_path):
    old, running, other = (tmp_path / n for n in ("blackbox-preview-a", "blackbox-preview-b", "x"))
    for folder in (old, running, other):
        folder.mkdir()
        (folder / "app.db").write_text("x", "utf-8")
    for folder in (old, other):
        os.utime(folder, (time.time() - 2 * preview.OLD_SEC,) * 2)
    preview.clear_old(tmp_path)
    assert sorted(tmp_path.iterdir()) == [running, other]
