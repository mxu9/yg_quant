"""ETF 复权因子增量补缺及历史回填。"""

import argparse
import math
import os
import re
import sqlite3
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime
from pathlib import Path

import requests

from DailyUpdates.data_fetcher.data_sources.tushare_data_source import TushareDataSource
from DailyUpdates.storage.etf_schema import ETF_ADJ_PAGE_SIZE
from DailyUpdates.storage.sqlite_storage import SQLiteStorage
from yg_quant_repo import default_db_path, load_repo_env


def day(value):
    return datetime.strptime(value.replace("-", ""), "%Y%m%d").date().isoformat()


def scope(symbol=None, start=None, end=None):
    lower = day(start) if start else "0001-01-01"
    upper = day(end) if end else "9999-12-31"
    if lower > upper:
        raise ValueError("起始日期晚于截止日期")
    clause = "trade_date BETWEEN ? AND ?"
    args = [lower, upper]
    if symbol:
        if not re.fullmatch(r"[0-9]{6,7}\.(SH|SZ|BJ)", symbol.upper()):
            raise ValueError("使用带交易所的代码，如 159915.SZ")
        clause += " AND symbol=?"
        args.append(SQLiteStorage._to_repo_symbol(symbol))
    return clause, args


MISSING = "(adj_factor IS NULL OR adj_factor <= 0)"


def coverage(db, where, args):
    exists = any(
        row[1] == "adj_factor" for row in db.execute("PRAGMA table_info(etf_data)")
    )
    valid = "adj_factor>0 AND adj_factor<1e999" if exists else "0"
    sql = (
        f"SELECT count(distinct symbol), count(*), count(case when {valid} then 1 end), "
        f"max(trade_date), max(case when {valid} then trade_date end) FROM etf_data WHERE "
    )
    funds, total, good, latest, adjusted = db.execute(sql + where, args).fetchone()
    print(
        f"funds={funds} total={total} valid={good} missing={total - good} "
        f"coverage={good / max(total, 1):.5%} latest={latest} adjusted={adjusted}",
        flush=True,
    )
    return total - good


def history_jobs(db, where, args, *, combine=True):
    # 以自然双年分组，只请求存在待补行情的区间。
    sql = (
        "SELECT symbol,min(trade_date),max(trade_date) FROM etf_data WHERE "
        + where
        + " GROUP BY symbol,cast(substr(trade_date,1,4) as integer)/2 ORDER BY 2,1"
    )
    jobs = []
    for symbol, lo, hi in db.execute(sql, args):
        code = symbol[2:] + "." + symbol[:2]
        first, last = lo.replace("-", ""), hi.replace("-", "")
        if (
            combine
            and jobs
            and jobs[-1]["ts_code"].count(",") < 9
            and int(first[:4]) // 2 == int(jobs[-1]["start_date"][:4]) // 2
        ):
            jobs[-1]["ts_code"] += "," + code
            jobs[-1]["end_date"] = max(jobs[-1]["end_date"], last)
        else:
            jobs.append({"ts_code": code, "start_date": first, "end_date": last})
    return jobs


def daily_jobs(db, where, args):
    sql = (
        "SELECT DISTINCT trade_date FROM etf_data WHERE "
        + where
        + " ORDER BY trade_date DESC LIMIT 10"
    )
    return [{"trade_date": row[0].replace("-", "")} for row in db.execute(sql, args)]


class Fetcher:
    def __init__(self, token, pause):
        self.token = token
        self.pause = pause
        self.local = threading.local()
        self.lock = threading.Lock()
        self.next_request = 0
        self.sessions = []

    def close(self):
        for session in self.sessions:
            session.close()

    def page(self, params, offset):
        if not hasattr(self.local, "session"):
            self.local.session = requests.Session()
            self.sessions.append(self.local.session)
        for attempt in range(4):
            with self.lock:
                time.sleep(max(0, self.next_request - time.monotonic()))
                self.next_request = time.monotonic() + self.pause
            try:
                return TushareDataSource.fund_adj_page(
                    self.local.session, self.token, params, offset
                )
            except PermissionError:
                raise
            except (
                requests.RequestException,
                ValueError,
                KeyError,
                IndexError,
                TypeError,
            ):
                if attempt == 3:
                    raise RuntimeError("fund_adj 请求或格式错误") from None
                time.sleep(2 ** (attempt + 1))

    def fetch(self, params):
        rows = {}
        offset = 0
        while True:
            page = self.page(params, offset)
            previous = len(rows)
            for code, stamp, value in page:
                if "ts_code" in params and code not in params["ts_code"].split(","):
                    continue
                if params.get("trade_date", stamp) != stamp:
                    continue
                if (
                    not params.get("start_date", stamp)
                    <= stamp
                    <= params.get("end_date", stamp)
                ):
                    continue
                try:
                    factor = float(value)
                    key = (SQLiteStorage._to_repo_symbol(code), day(stamp))
                except (ValueError, TypeError, AttributeError):
                    continue
                if math.isfinite(factor) and factor > 0:
                    rows[key] = factor
            if len(page) < ETF_ADJ_PAGE_SIZE:
                return [(factor, *key) for key, factor in rows.items()]
            if len(rows) == previous:
                raise RuntimeError("分页没有推进")
            offset += len(page)


def run_jobs(db, jobs, fetcher, refresh):
    written = failed = empty = 0
    tasks = iter(jobs)
    with ThreadPoolExecutor(max_workers=5) as pool:
        pending = deque()

        def submit():
            job = next(tasks, None)
            if job is not None:
                pending.append(pool.submit(fetcher.fetch, job))

        for _ in range(5):
            submit()
        for count in range(1, len(jobs) + 1):
            try:
                rows = pending.popleft().result()
            except PermissionError:
                print("fund_adj permission denied", flush=True)
                return False, written
            except RuntimeError:
                failed += 1
            else:
                empty += not rows
                with db:
                    written += SQLiteStorage.update_etf_adj_factors(db, rows, refresh)
            if count % 100 == 0 or count == len(jobs):
                print(
                    f"jobs={count}/{len(jobs)} written={written} empty={empty} "
                    f"failed={failed}",
                    flush=True,
                )
            submit()
    return failed == 0 and (not refresh or not empty), written


def update(
    path,
    token,
    *,
    symbol=None,
    start=None,
    end=None,
    refresh=False,
    daily=False,
    check=False,
    pause=0.12,
):
    where, args = scope(symbol, start, end)
    if refresh and not (symbol or (start and end)):
        raise ValueError("刷新须指定基金或完整起止日期")
    mode = "ro" if check else "rw"
    uri = Path(path).resolve().as_uri() + "?mode=" + mode
    with closing(sqlite3.connect(uri, uri=True, timeout=30)) as db:
        if check:
            coverage(db, where, args)
            return "checked"
        if not token:
            return "failed"
        with db:
            db.execute("BEGIN IMMEDIATE")
            SQLiteStorage._ensure_etf_adjustment(db)
        target = where if refresh else where + " AND " + MISSING
        jobs = (daily_jobs if daily else history_jobs)(db, target, args)
        if daily and not jobs:
            return "success"
        print(f"fund_adj tasks={len(jobs)}", flush=True)
        with closing(Fetcher(token, pause)) as fetcher:
            success, written = run_jobs(db, jobs, fetcher, refresh)
            if not success:
                coverage(db, where, args)
                return "failed"
            if refresh:
                expected = db.execute("SELECT count(*) FROM etf_data WHERE " + where, args)
                if written < expected.fetchone()[0]:
                    coverage(db, where, args)
                    return "partial"
            # 多代码响应可能缺少部分基金。只对剩余缺口逐只补查一次。
            if not daily and any("," in job["ts_code"] for job in jobs):
                missing = history_jobs(db, where + " AND " + MISSING, args, combine=False)
                if missing:
                    success, _ = run_jobs(db, missing, fetcher, False)
                    if not success:
                        coverage(db, where, args)
                        return "failed"
        return "partial" if coverage(db, where, args) else "success"


def main():
    load_repo_env()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--symbol")
    parser.add_argument("--start")
    parser.add_argument("--end")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--check", action="store_true")
    group.add_argument("--refresh", action="store_true")
    args = parser.parse_args()
    status = update(default_db_path(), os.getenv("TUSHARE_TOKEN"), **vars(args))
    print("fund_adj status:", status)
    return {"partial": 2, "failed": 1}.get(status, 0)


if __name__ == "__main__":
    raise SystemExit(main())
