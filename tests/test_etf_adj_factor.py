import sqlite3
from contextlib import closing

import pytest

from DailyUpdates.data_fetcher.etf_adj_updater import Fetcher, update
from DailyUpdates.storage.sqlite_storage import SQLiteStorage


@pytest.fixture
def path(tmp_path):
    target = tmp_path / "test.db"
    with closing(sqlite3.connect(target)) as db:
        db.execute(
            "CREATE TABLE etf_data(symbol,trade_date,close,PRIMARY KEY(symbol,trade_date))"
        )
        db.executemany(
            "INSERT INTO etf_data VALUES (?,?,?)",
            [("SZ159915", "2024-01-02", 10), ("SZ159915", "2024-01-03", 11)],
        )
        db.commit()
    return target


def test_check_and_repair(path, monkeypatch):
    before = path.read_bytes()
    assert update(path, None, check=True) == "checked"
    assert path.read_bytes() == before
    calls = []

    def page(self, params, offset):
        calls.append(params)
        return [
            ("159915.SZ", "20240102", 2),
            ("159915.SZ", "20240103", None),
            ("159915.SZ", "20240104", 3),
        ]

    monkeypatch.setattr(Fetcher, "page", page)
    assert update(path, "test") == "partial"
    assert update(path, "test", daily=True) == "partial"
    assert calls[-1] == {"trade_date": "20240103"}
    monkeypatch.setattr(
        Fetcher,
        "page",
        lambda *args: [("159915.SZ", "20240102", 5), ("159915.SZ", "20240103", 3)],
    )
    assert update(path, "test") == "success"
    with closing(sqlite3.connect(path)) as db:
        assert db.execute(
            "SELECT close,adj_factor FROM etf_data ORDER BY trade_date"
        ).fetchall() == [(10, 2), (11, 3)]
    assert update(path, "test", symbol="159915.SZ", refresh=True) == "success"
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT max(adj_factor) FROM etf_data").fetchone()[0] == 5
    monkeypatch.setattr(Fetcher, "page", lambda *args: pytest.fail("重复拉取"))
    assert update(path, "test") == "success"


def test_new_and_rollback(tmp_path):
    storage = SQLiteStorage(str(tmp_path / "new.db"))
    with storage._connect() as db:
        db.execute(
            "INSERT INTO etf_data(symbol,trade_date) VALUES ('SZ159915','2024-01-02')"
        )
    with storage._connect() as db:
        assert db.execute("SELECT adj_factor FROM etf_data").fetchone()[0] is None
    with pytest.raises(RuntimeError), storage._connect() as db:
        storage.update_etf_adj_factors(db, [(2, "SZ159915", "2024-01-02")])
        raise RuntimeError()
    with storage._connect() as db:
        assert db.execute("SELECT adj_factor FROM etf_data").fetchone()[0] is None


def test_error(path, monkeypatch):
    def denied(*args):
        raise PermissionError()

    monkeypatch.setattr(Fetcher, "page", denied)
    assert update(path, "test") == "failed"
    with pytest.raises(ValueError):
        update(path, "test", refresh=True)


def test_refresh_reports_incomplete_response(path, monkeypatch):
    monkeypatch.setattr(Fetcher, "page", lambda *args: [
        ("159915.SZ", "20240102", 2), ("159915.SZ", "20240103", 2)
    ])
    assert update(path, "test") == "success"
    monkeypatch.setattr(Fetcher, "page", lambda *args: [("159915.SZ", "20240102", 3)])
    assert update(path, "test", symbol="159915.SZ", refresh=True) == "partial"


def test_pagination(monkeypatch):
    monkeypatch.setattr(
        "DailyUpdates.data_fetcher.etf_adj_updater.ETF_ADJ_PAGE_SIZE", 1000
    )
    fetcher = Fetcher("test", 0)

    def page(params, offset):
        if offset:
            return [("159915.SZ", "20240102", 2)]
        return [(f"{n:06}.SH", "20240102", 1) for n in range(1000)]

    monkeypatch.setattr(fetcher, "page", page)
    assert len(fetcher.fetch({"trade_date": "20240102"})) == 1001


def test_incomplete_batch_is_retried_by_symbol(path, monkeypatch):
    with closing(sqlite3.connect(path)) as db:
        db.execute("INSERT INTO etf_data VALUES ('SH510300', '2024-01-02', 1)")
        db.commit()

    def page(self, params, offset):
        if "," in params["ts_code"]:
            return [("159915.SZ", "20240102", 1), ("159915.SZ", "20240103", 1)]
        assert params["ts_code"] == "510300.SH"
        return [("510300.SH", "20240102", 2)]

    monkeypatch.setattr(Fetcher, "page", page)
    assert update(path, "test") == "success"


def test_retry_timeout_and_invalid_value(path, monkeypatch):
    from requests import Timeout

    calls = []

    def request(*args):
        calls.append(1)
        if len(calls) == 1:
            raise Timeout()
        return [("159915.SZ", "20240102", float("inf")), ("159915.SZ", "20240103", -1)]

    monkeypatch.setattr("time.sleep", lambda seconds: None)
    monkeypatch.setattr(
        "DailyUpdates.data_fetcher.etf_adj_updater.TushareDataSource.fund_adj_page",
        staticmethod(request),
    )
    assert update(path, "test") == "partial"
    assert len(calls) == 2
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT count(adj_factor) FROM etf_data").fetchone()[0] == 0
