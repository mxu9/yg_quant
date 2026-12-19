"""显式启用时，使用临时行情库验证五只基金和独立 SDK。"""

import os
import sqlite3
from contextlib import closing

import numpy as np
import pytest

from DailyUpdates.data_fetcher.etf_adj_updater import update
from yg_quant_repo import default_db_path, load_repo_env


@pytest.mark.skipif(os.getenv("ETF_ADJ_LIVE") != "1", reason="需显式启用")
def test_live(tmp_path):
    load_repo_env()
    target = tmp_path / "yg_quant.db"
    symbols = ["SZ159915", "SH510300", "SH510050", "SH510880", "SH511880"]
    with closing(sqlite3.connect(target, uri=True)) as db:
        db.execute("CREATE TABLE etf_basic(symbol PRIMARY KEY)")
        db.execute("CREATE TABLE instruments(symbol,is_index)")
        db.executemany("INSERT INTO etf_basic VALUES (?)", [(s,) for s in symbols])
        db.execute(
            "ATTACH DATABASE ? AS original", (default_db_path().as_uri() + "?mode=ro",)
        )
        db.execute(
            "CREATE TABLE etf_data AS SELECT symbol,trade_date,close "
            "FROM original.etf_data "
            "WHERE symbol IN (SELECT symbol FROM main.etf_basic) "
            "AND trade_date BETWEEN '2024-01-01' AND '2025-12-31'"
        )
        db.commit()
    assert update(target, os.environ["TUSHARE_TOKEN"]) == "success"
    with closing(sqlite3.connect(target)) as db:
        db.execute("UPDATE etf_data SET adj_factor=NULL WHERE trade_date='2025-12-31'")
        assert db.execute("SELECT changes()").fetchone()[0] == 5
        db.commit()
    assert update(target, os.environ["TUSHARE_TOKEN"], daily=True) == "success"
    with closing(sqlite3.connect(target)) as db:
        assert (
            db.execute("SELECT count(distinct symbol) FROM etf_data").fetchone()[0] == 5
        )
        assert (
            db.execute("SELECT count(distinct adj_factor) FROM etf_data").fetchone()[0]
            > 1
        )
    if os.getenv("ETF_VERIFY_SDK"):
        from ygquant import Client

        sdk = Client(tmp_path)
        for code in symbols:
            raw = sdk.get_price(code, fields=["close", "adj_factor"])
            qfq = sdk.get_price(code, fields=["close"], adjust="qfq")
            hfq = sdk.get_price(code, fields=["close"], adjust="hfq")
            np.testing.assert_allclose(hfq.close, raw.close * raw.adj_factor)
            np.testing.assert_allclose(qfq.close, hfq.close / raw.adj_factor.iloc[-1])
            np.testing.assert_allclose(qfq.close.iloc[-1], raw.close.iloc[-1])
            np.testing.assert_allclose(
                qfq.close.pct_change(), hfq.close.pct_change(), atol=1e-12
            )
