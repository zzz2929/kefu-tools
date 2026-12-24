"""商品资料库（SQLite）：由商品档案表格建库，提供名称/条码模糊检索。"""
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any, Iterable

from openpyxl import load_workbook

from .config import DB_PATH, load_config


def _connect() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def init_db() -> None:
    with _connect() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS products (
                barcode TEXT PRIMARY KEY,
                name    TEXT NOT NULL,
                price   REAL,
                seq     INTEGER
            );
            CREATE INDEX IF NOT EXISTS idx_products_name ON products(name);
            CREATE TABLE IF NOT EXISTS meta (
                barcode   TEXT PRIMARY KEY,
                region    TEXT,
                reason    TEXT,
                last_used TEXT
            );
            CREATE TABLE IF NOT EXISTS settings (
                key   TEXT PRIMARY KEY,
                value TEXT
            );
            """
        )


def norm_barcode(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    if isinstance(value, int):
        return str(value)
    s = str(value).strip()
    if s.endswith(".0") and s[:-2].isdigit():
        s = s[:-2]
    return s


def import_products(path: str | Path | None = None) -> dict[str, Any]:
    cfg = load_config()["products"]
    raw = str(path or cfg.get("path") or "").strip()
    if not raw:
        raise FileNotFoundError("还没选商品档案表格，先在引导或「设置 → 表格路径」里选一下")
    src = Path(raw)
    if not src.is_file():
        raise FileNotFoundError(f"商品档案不存在：{src}")

    wb = load_workbook(src, data_only=True, read_only=True)
    try:
        sheet_name = cfg.get("sheet") or wb.sheetnames[0]
        ws = wb[sheet_name] if sheet_name in wb.sheetnames else wb[wb.sheetnames[0]]
        header_row = int(cfg.get("header_row", 1))
        start_row = int(cfg.get("start_row", header_row + 1))
        bcol = _col_index(cfg.get("barcode_col", "B"))
        ncol = _col_index(cfg.get("name_col", "C"))
        pcol = _col_index(cfg.get("price_col", "D"))

        rows: list[tuple[str, str, float | None, int]] = []
        seq = 0
        for idx, row in enumerate(ws.iter_rows(min_row=start_row, values_only=True), start=start_row):
            def cell(c: int):
                return row[c - 1] if c - 1 < len(row) else None

            name = str(cell(ncol)).strip() if cell(ncol) is not None else ""
            barcode = norm_barcode(cell(bcol))
            if not name and not barcode:
                continue
            if name in ("商品名称", "合计"):
                continue
            price_raw = cell(pcol)
            try:
                price = float(price_raw) if price_raw not in (None, "") else None
            except (TypeError, ValueError):
                price = None
            seq += 1
            rows.append((barcode or f"__NO_BARCODE_{idx}", name, price, seq))
    finally:
        wb.close()

    with _connect() as conn:
        conn.execute("DELETE FROM products")
        conn.executemany(
            "INSERT OR REPLACE INTO products(barcode,name,price,seq) VALUES(?,?,?,?)", rows
        )
        conn.execute(
            "INSERT OR REPLACE INTO settings(key,value) VALUES('products_imported_at', datetime('now','localtime'))"
        )
        conn.execute(
            "INSERT OR REPLACE INTO settings(key,value) VALUES('products_source', ?)", (str(src),)
        )
    return {"imported": len(rows), "source": str(src)}


def _col_index(letter: str | int) -> int:
    if isinstance(letter, int):
        return letter
    letter = str(letter).strip().upper()
    n = 0
    for ch in letter:
        if "A" <= ch <= "Z":
            n = n * 26 + (ord(ch) - 64)
    return n or 1


def count_products() -> int:
    with _connect() as conn:
        try:
            return int(conn.execute("SELECT COUNT(*) FROM products").fetchone()[0])
        except sqlite3.Error:
            return 0


def search_products(query: str, limit: int = 20, table_members: dict[str, set[str]] | None = None) -> list[dict]:
    q = (query or "").strip()
    if not q:
        return []
    like_any = f"%{q}%"
    like_prefix = f"{q}%"
    like_suffix = f"%{q}"
    sql = """
        SELECT barcode, name, price,
               CASE
                 WHEN barcode = :q THEN 0
                 WHEN barcode LIKE :suffix THEN 1
                 WHEN name = :q THEN 2
                 WHEN name LIKE :prefix THEN 3
                 WHEN name LIKE :any THEN 4
                 WHEN barcode LIKE :any THEN 5
                 ELSE 6
               END AS rank
        FROM products
        WHERE name LIKE :any OR barcode LIKE :any
        ORDER BY rank ASC, LENGTH(name) ASC, seq ASC
        LIMIT :limit
    """
    with _connect() as conn:
        try:
            rows = conn.execute(
                sql,
                {"q": q, "suffix": like_suffix, "prefix": like_prefix, "any": like_any, "limit": limit},
            ).fetchall()
        except sqlite3.Error:
            return []
        metas = {}
        try:
            for m in conn.execute("SELECT barcode, region, reason FROM meta").fetchall():
                metas[m["barcode"]] = {"region": m["region"], "reason": m["reason"]}
        except sqlite3.Error:
            pass

    out = []
    for r in rows:
        item = {
            "barcode": r["barcode"],
            "name": r["name"],
            "price": r["price"],
            "meta": metas.get(r["barcode"], {}),
        }
        if table_members:
            item["in_tables"] = [k for k, v in table_members.items() if r["barcode"] in v]
        out.append(item)
    return out


def remember_meta(barcode: str, region: str | None = None, reason: str | None = None) -> None:
    if not barcode:
        return
    with _connect() as conn:
        row = conn.execute("SELECT region, reason FROM meta WHERE barcode=?", (barcode,)).fetchone()
        new_region = region or (row["region"] if row else None)
        new_reason = reason or (row["reason"] if row else None)
        conn.execute(
            "INSERT OR REPLACE INTO meta(barcode,region,reason,last_used) VALUES(?,?,?,datetime('now','localtime'))",
            (barcode, new_region, new_reason),
        )


def known_regions() -> list[str]:
    with _connect() as conn:
        try:
            rows = conn.execute(
                "SELECT region, COUNT(*) c FROM meta WHERE region IS NOT NULL AND region<>'' "
                "GROUP BY region ORDER BY c DESC"
            ).fetchall()
        except sqlite3.Error:
            return []
    return [r["region"] for r in rows]


def get_setting(key: str, default: str | None = None) -> str | None:
    with _connect() as conn:
        try:
            row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        except sqlite3.Error:
            return default
    return row["value"] if row else default
