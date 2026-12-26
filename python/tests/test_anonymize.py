"""Anonymizer: ids, names, numbers and money objects replaced; everything else byte-for-byte."""

from __future__ import annotations

import gzip

import pytest

from blackbox.__main__ import main
from blackbox.anonymize import AnonymizeError, anonymize_lines

# Synthetic ids built from parts: 32 lowercase alphanumerics, like the real ones.
ACC = "jh7" + "a" * 29
ORD = "jn7" + "b" * 29
POS = "js7" + "c" * 29
STREAM = "0123456789abcdef" * 2

LINES = [
    '{"recv_ms":1,"src":"meta","frame":{"type": "start", "env": "sandbox"}}',
    '{"recv_ms":2,"src":"account","frame":{"type": "hello", "stream_id": "' + STREAM + '"}}',
    '{"recv_ms":3,"src":"account","frame":{"seq":1,"account":{"account_number":"FP-12345678",'
    '"balance":100000.10,"display_name":"Name One","id":"' + ACC + '","name":"Name One"},'
    '"account_id":"' + ACC + '","latest_fill":null,"orders":[],"positions":[],"type":"snapshot"}}',
    '{"recv_ms":4,"src":"account","frame":{"seq":2,"account_id":"'
    + ACC
    + '","fill":{"account_id":"'
    + ACC
    + '","id":"'
    + ORD
    + '","order_id":"'
    + ORD
    + '","price":27484.90317639},"time":5,'
    '"type":"fill"}}',
    '{"recv_ms":5,"src":"account","frame":{"seq":3,"account_id":"' + ACC + '","event":"opened",'
    '"position":{"id":"' + POS + '","entry_price":1.50},"time":5,"type":"position"}}',
    '{"recv_ms":6,"src":"rest","frame":{"method": "GET", "path": "/v1/fills?account_id='
    + ACC
    + '&limit=100", "status": 200,"body":{"data":[{"id":"'
    + ORD
    + '","fee":0.10}]}}}',
    '{"recv_ms":7,"src":"rest","frame":{"method": "GET", "path": "/v1/accounts", "status": 200,'
    '"body":{"data":[{"account_number":"FP-12345678","costs":{"paid":{"cash":149.5,"total":149.5}},'
    '"display_name":"Name One","id":"' + ACC + '","name":"Name One",'
    '"payouts_received":{"cash":10,"count":1}}]}}}',
]


def test_replaces_ids_names_and_money():
    out, counts = anonymize_lines(LINES)
    text = "\n".join(out)
    assert counts == {"acc": 1, "ord": 1, "pos": 1, "str": 1}
    for original in (ACC, ORD, POS, STREAM, "FP-12345678", "Name One", "149.5"):
        assert original not in text
    assert '"fill":{"account_id":"acc_1","id":"ord_1","order_id":"ord_1"' in text
    assert "/v1/fills?account_id=acc_1&limit=100" in text
    assert '"costs":{"paid":{"cash":0,"total":0}}' in text
    assert '"payouts_received":{"cash":0,"count":0}' in text
    assert '"account_number":"0000001"' in text and '"name":"Account 1"' in text
    # Number spelling and everything else stay as recorded.
    assert "100000.10" in text and "27484.90317639" in text and '"entry_price":1.50' in text
    assert out[0] == LINES[0]


def test_account_risk_read_alone_is_anonymized():
    # GET /v1/accounts/{id} (D25): `data` is one object, shape as seen in sandbox 2026-12-06.
    # Here it is the only place the account appears, so it alone must yield the fakes.
    acc2 = "jh8" + "d" * 29
    line = (
        '{"recv_ms":8,"src":"rest","frame":{"method": "GET", "path": "/v1/accounts/' + acc2 + '",'
        ' "status": 200,"body":{"data":{"account_number":"FP-87654321","balance":99850.25,'
        '"costs":{"paid":{"cash":99,"total":99}},"display_name":"Name Two","id":"' + acc2 + '",'
        '"name":"Name Two","payouts_received":{"cash":5,"count":1},'
        '"risk":{"observed_at":1796505680584,"equity":99850.25,"daily_loss_room":4850.25}}}}}'
    )
    out, counts = anonymize_lines([LINES[0], line])
    text = out[1]
    assert counts["acc"] == 1
    for original in (acc2, "FP-87654321", "Name Two", ":99,", ":5,"):
        assert original not in text
    assert '"path": "/v1/accounts/acc_1"' in text and '"id":"acc_1"' in text
    assert '"name":"Account 1"' in text and '"account_number":"0000001"' in text
    # Risk numbers stay as recorded (sandbox only).
    risk = '"risk":{"observed_at":1796505680584,"equity":99850.25,"daily_loss_room":4850.25}'
    assert risk in text


def test_refuses_live_logs():
    with pytest.raises(AnonymizeError, match="live"):
        anonymize_lines(['{"recv_ms":1,"src":"meta","frame":{"type": "start", "env": "live"}}'])


def test_refuses_a_log_that_does_not_say_where_it_is_from():
    with pytest.raises(AnonymizeError, match="sandbox"):
        anonymize_lines(LINES[1:])
    hello = '{"recv_ms":1,"src":"account","frame":{"type":"hello","environment":"production"}}'
    with pytest.raises(AnonymizeError, match="live"):
        anonymize_lines([LINES[0], hello])


def test_money_without_an_object_and_a_brace_in_a_text_are_read_right():
    line = (
        '{"recv_ms":8,"src":"rest","frame":{"path":"/v1/accounts","body":{"data":[{"costs":null,'
        '"balance":70.5,"payouts_received":{"note":"} 1","cash":10},"equity":80.5}]}}}'
    )
    out, _ = anonymize_lines([LINES[0], line])
    assert '"balance":70.5' in out[1] and '"equity":80.5' in out[1]
    assert '"costs":null' in out[1] and '"cash":0}' in out[1]


def test_refuses_when_an_unknown_id_remains():
    stray = '{"recv_ms":9,"src":"account","frame":{"type":"notice","ref":"' + "z" * 32 + '"}}'
    with pytest.raises(AnonymizeError):
        anonymize_lines([*LINES, stray])


def test_cli_writes_gzip(tmp_path, capsys):
    src = tmp_path / "events_2026-12-02.jsonl"
    src.write_text("\n".join(LINES) + "\n", encoding="utf-8")
    dst = tmp_path / "out.jsonl.gz"
    assert main(["anonymize", str(src), str(dst)]) == 0
    assert "acc 1" in capsys.readouterr().out
    assert ACC not in gzip.open(dst, "rt", encoding="utf-8").read()
