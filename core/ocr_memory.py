"""OCR 纠错记忆：把人工改正过的条目记下来，下次同样的识别结果自动套用。

记忆按「原始识别结果」存：raw_name / raw_price / raw_unit → 改好的 name / price / unit。
套用分三档，越匹配越敢用：

    1. 三元组（名称+价格+单位）完全一致  → 名称、价格、单位全部用记忆里的；
    2. 名称 + 原始单位一致（价格可能变）  → 只套名称和单位，价格用这次识别出来的；
    3. 只有名称一致                     → 只套名称。

价格单独一项最容易变（每次活动价格都不一样），所以第 2、3 档不动价格。
"""
from __future__ import annotations

import re
import sqlite3
import time
from typing import Any

from .config import DB_PATH

TABLE = "ocr_fix"


def _connect() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=15)
    conn.row_factory = sqlite3.Row
    return conn


def _norm(value: Any) -> str:
    return re.sub(r"\s+", "", str(value or "")).strip()


def ensure_table() -> None:
    with _connect() as conn:
        conn.execute(
            f"""CREATE TABLE IF NOT EXISTS {TABLE} (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                key_raw TEXT NOT NULL UNIQUE,
                raw_name TEXT NOT NULL DEFAULT '',
                raw_price TEXT NOT NULL DEFAULT '',
                raw_unit TEXT NOT NULL DEFAULT '',
                name TEXT NOT NULL DEFAULT '',
                price TEXT NOT NULL DEFAULT '',
                unit TEXT NOT NULL DEFAULT '',
                hits INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )"""
        )


def _dict(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "raw_name": row["raw_name"],
        "raw_price": row["raw_price"],
        "raw_unit": row["raw_unit"],
        "name": row["name"],
        "price": row["price"],
        "unit": row["unit"],
        "hits": row["hits"],
        "updated_at": row["updated_at"],
    }


def list_all() -> list[dict]:
    ensure_table()
    with _connect() as conn:
        rows = conn.execute(
            f"SELECT * FROM {TABLE} ORDER BY hits DESC, datetime(updated_at) DESC, id DESC"
        ).fetchall()
    return [_dict(r) for r in rows]


def count() -> int:
    ensure_table()
    with _connect() as conn:
        row = conn.execute(f"SELECT COUNT(*) AS n FROM {TABLE}").fetchone()
    return int(row["n"] if row else 0)


def record(pairs: list[dict]) -> dict:
    """记下人工改正。pairs = [{"raw": {name, price, unit}, "fixed": {name, price, unit}}]"""
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    learned = skipped = 0
    ensure_table()
    with _connect() as conn:
        for pair in pairs or []:
            raw = pair.get("raw") or {}
            fix = pair.get("fixed") or {}
            rn, rp, ru = _norm(raw.get("name")), _norm(raw.get("price")), _norm(raw.get("unit"))
            fn, fp, fu = _norm(fix.get("name")), _norm(fix.get("price")), _norm(fix.get("unit"))
            if not rn or (rn, rp, ru) == (fn, fp, fu):
                skipped += 1
                continue  # 没有原始名称就没法当键；没改动也不用记
            conn.execute(
                f"""INSERT INTO {TABLE}
                        (key_raw, raw_name, raw_price, raw_unit, name, price, unit, hits, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, ?)
                    ON CONFLICT(key_raw) DO UPDATE SET
                        name = excluded.name, price = excluded.price, unit = excluded.unit,
                        updated_at = excluded.updated_at""",
                ("\t".join((rn, rp, ru)), rn, rp, ru, fn, fp, fu, now, now),
            )
            learned += 1
    return {"learned": learned, "skipped": skipped, "total": count()}


def _bump(hits: dict[int, int]) -> None:
    if not hits:
        return
    with _connect() as conn:
        for rid, n in hits.items():
            conn.execute(f"UPDATE {TABLE} SET hits = hits + ? WHERE id = ?", (int(n), int(rid)))


def apply(items: list[dict]) -> tuple[list[dict], int]:
    """按记忆修正识别结果；同时把原始值留在 raw_* 字段里，前端据此算改动。"""
    rows = list_all()
    for it in items:
        it["raw_name"] = it.get("name") or ""
        it["raw_price"] = it.get("price") or ""
        it["raw_unit"] = it.get("unit") or ""
    if not rows:
        return items, 0

    exact: dict[tuple[str, str, str], dict] = {}
    by_name: dict[str, list[dict]] = {}
    for r in rows:
        exact[(r["raw_name"], r["raw_price"], r["raw_unit"])] = r
        by_name.setdefault(r["raw_name"], []).append(r)

    used: dict[int, int] = {}
    fixed = 0
    for it in items:
        rn = _norm(it.get("raw_name"))
        rp = _norm(it.get("raw_price"))
        ru = _norm(it.get("raw_unit"))
        if not rn:
            continue
        hit = exact.get((rn, rp, ru))
        if hit is not None:
            it["name"] = hit["name"]
            it["price"] = hit["price"]
            it["unit"] = hit["unit"]
            it["fixed"] = "all"
            used[hit["id"]] = used.get(hit["id"], 0) + 1
            fixed += 1
            continue
        cands = by_name.get(rn) or []
        if not cands:
            continue
        same_unit = next((r for r in cands if _norm(r["raw_unit"]) == ru), None)
        pick = same_unit or cands[0]
        if pick["name"]:
            it["name"] = pick["name"]
        if same_unit is not None and same_unit["unit"]:
            it["unit"] = same_unit["unit"]
        it["fixed"] = "name" if same_unit is None else "name_unit"
        used[pick["id"]] = used.get(pick["id"], 0) + 1
        fixed += 1

    _bump(used)
    return items, fixed


def delete(ids: list[int]) -> int:
    if not ids:
        return 0
    ensure_table()
    marks = ",".join("?" for _ in ids)
    with _connect() as conn:
        cur = conn.execute(f"DELETE FROM {TABLE} WHERE id IN ({marks})", [int(i) for i in ids])
        return cur.rowcount


def clear() -> int:
    ensure_table()
    with _connect() as conn:
        cur = conn.execute(f"DELETE FROM {TABLE}")
        return cur.rowcount
