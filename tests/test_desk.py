import os, re
import pytest
from pathlib import Path
from fastapi.testclient import TestClient

os.environ["SHELF_PASSWORD"] = "test-password-local"
os.environ["SHELF_SECRET"] = "test" * 13
os.environ["SHELF_HOSTS"] = "testserver"
from shelf.app import app
from shelf import store
from shelf.engine import money, replay
from shelf.triage import classify
from shelf.bridge import check_receipt

prices = Path("samples/prices.csv").read_bytes()
receipts = Path("samples/receipts.csv").read_bytes()


@pytest.fixture(autouse=True)
def fresh(tmp_path, monkeypatch):
    monkeypatch.setenv("SHELF_DB", str(tmp_path / "db"))
    store.initialize()


def test_replay():
    rows = replay(prices, receipts)
    assert len(rows) == 250
    assert rows[0]["delta"] == 2400 and rows[0]["selected"] == "CLUB-000"
    assert rows[2]["delta"] == -800
    assert rows[4]["outcome"] == "Shelf only"
    assert rows[-1]["delta"] is None
    assert sum(r["outcome"] == "Matched" for r in rows) == 237


def test_boundary():
    assert (
        replay(
            prices,
            receipts.replace(b"2026-11-25T10:17:00-05:00", b"2026-11-28T05:00:00Z"),
        )[0]["selected"]
        == "SAVE-000"
    )


def test_tie():
    schedule = prices + prices.splitlines()[3].replace(b"CLUB-000", b"LATE-001") + b"\n"
    row = replay(schedule, receipts)[0]
    assert row["issue"] == "Offer priority tie" and row["delta"] is None


@pytest.mark.parametrize(
    "amount", ["-1.99", "1.004", "NaN", "1e3", "999999999", "=1+1"]
)
def test_currency(amount):
    with pytest.raises(ValueError):
        money(amount)


def test_repeat_and_rollback():
    assert store.seed() == (1, True)
    assert store.seed() == (1, False)
    with pytest.raises(ValueError):
        store.ingest("again", prices, receipts.replace(b"TX-8150", b"X-1"))
    assert len(store.batches()) == 1
    assert len(store.queue(1)) == 250


def test_decision():
    store.seed()
    store.decide(1, 1, "Resolved", "Compared both register records.", "Register sync")
    with pytest.raises(store.Conflict):
        store.decide(1, 1, "Dismissed", "Conflicting correction.", "Manual review")
    with pytest.raises(ValueError):
        store.decide(1, 2, "Resolved", "Already resolved.", "Manual review")
    store.decide(1, 2, "Open", "Customer disputed again.", "Manual review")
    assert len(store.case(1)["history"]) == 2
    assert not {"note", "history"} & check_receipt(1).keys()


def test_ai():
    assert classify("")["label"] == "Manual review"
    assert classify("rewards card lookup")["label"] == "Loyalty"


def test_ui():
    with TestClient(app) as client:

        def token():
            return re.search(
                'name="token" value="([^"]+)"', client.get("/").text
            ).group(1)

        assert client.get("/api/cases/1").status_code == 401
        assert (
            client.post("/login", data={"key": "dummy", "token": "bad"}).status_code
            == 403
        )
        assert (
            client.post(
                "/login", data={"key": os.environ["SHELF_PASSWORD"], "token": token()}
            ).status_code
            == 200
        )
        page = client.post(
            "/import",
            files={
                "prices": ("prices.csv", prices),
                "receipts": ("receipts.csv", receipts),
            },
            data={"token": token(), "title": "Sample"},
        )
        assert "TX-8150" in page.text
        assert client.get("/api/cases/1").json()["evidence"]["delta"] == 2400
        form = {
            "token": token(),
            "version": 1,
            "state": "Resolved",
            "reason": "Tested correction",
            "label": "Loyalty",
        }
        assert "Review saved" in client.post("/decision/1", data=form).text
        assert client.post("/decision/1", data=form).status_code == 409
