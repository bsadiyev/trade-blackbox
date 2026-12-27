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


def test_folders_of_killed_previews_are_deleted(tmp_path):
    sock = preview.hold(0)  # any free port: a preview that runs
    other = preview.hold(0)
    port, killed = sock.getsockname()[1], other.getsockname()[1]
    other.close()
    names = [f"blackbox-preview-{n}" for n in (port, killed, "a1b2c3", "d4e5f6")]
    running, left, day_old, fresh = (tmp_path / n for n in names)
    foreign = tmp_path / "x"
    for folder in (running, left, day_old, fresh, foreign):
        folder.mkdir()
        (folder / "app.db").write_text("x", "utf-8")
    for folder in (day_old, foreign):
        os.utime(folder, (time.time() - 2 * preview.OLD_SEC,) * 2)
    with sock:
        preview.clear_old(tmp_path)
    assert set(tmp_path.iterdir()) == {running, fresh, foreign}


def test_a_folder_that_stays_is_named(tmp_path, monkeypatch, capsys):
    def busy(_folder):
        raise PermissionError("in use")

    monkeypatch.setattr(preview.shutil, "rmtree", busy)
    monkeypatch.setattr(preview.time, "sleep", lambda _sec: None)
    assert not preview.remove(tmp_path)
    assert f"{tmp_path} was not deleted: in use" in capsys.readouterr().err
