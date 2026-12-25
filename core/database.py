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
            /* 自己加的商品单独一张表：重建库（DELETE FROM products）不会动它，
               也不写回商品档案表格 */
            CREATE TABLE IF NOT EXISTS custom_products (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                barcode    TEXT,
                name       TEXT NOT NULL,
                price      REAL,
                created_at TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_custom_name ON custom_products(name);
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


def count_custom_products() -> int:
    with _connect() as conn:
        try:
            return int(conn.execute("SELECT COUNT(*) FROM custom_products").fetchone()[0])
        except sqlite3.Error:
            return 0


def _custom_row(r: sqlite3.Row) -> dict:
    return {
        "id": r["id"],
        "barcode": r["barcode"] or "",
        "name": r["name"],
        "price": r["price"],
        "custom": True,
        "created_at": r["created_at"],
    }


def add_custom_product(barcode: Any = "", name: Any = "", price: Any = None) -> dict:
    """自己加一件商品：不写回档案表，重建库也不会清掉。"""
    nm = str(name or "").strip()
    if not nm:
        raise ValueError("商品名称不能为空")
    bc = norm_barcode(barcode)
    try:
        pr = float(price) if price not in (None, "") else None
    except (TypeError, ValueError):
        pr = None
    if pr is not None and pr < 0:
        raise ValueError("零售价不能是负数")
    if len(nm) > 60:
        raise ValueError("商品名称太长了（60 字以内）")
    if bc and len(bc) > 40:
        raise ValueError("条码太长了")
    with _connect() as conn:
        dup = None
        if bc:
            dup = conn.execute(
                "SELECT id FROM products WHERE barcode=?", (bc,)
            ).fetchone()
            if dup is None:
                dup = conn.execute(
                    "SELECT id FROM custom_products WHERE barcode=?", (bc,)
                ).fetchone()
        if dup is None:
            dup = conn.execute(
                "SELECT id FROM custom_products WHERE name=? AND COALESCE(barcode,'')=?",
                (nm, bc),
            ).fetchone()
        if dup is not None:
            raise ValueError(f"「{nm}」已经在库里了，直接搜它就行")
        cur = conn.execute(
            "INSERT INTO custom_products(barcode,name,price,created_at) "
            "VALUES(?,?,?,datetime('now','localtime'))",
            (bc or None, nm, pr),
        )
        row = conn.execute("SELECT * FROM custom_products WHERE id=?", (cur.lastrowid,)).fetchone()
    return _custom_row(row)


def delete_custom_product(pid: int) -> bool:
    with _connect() as conn:
        cur = conn.execute("DELETE FROM custom_products WHERE id=?", (int(pid),))
        return cur.rowcount > 0


def list_custom_products(q: str = "", limit: int = 200) -> list[dict]:
    like = f"%{(q or '').strip()}%"
    with _connect() as conn:
        try:
            rows = conn.execute(
                "SELECT * FROM custom_products WHERE name LIKE ? OR COALESCE(barcode,'') LIKE ? "
                "ORDER BY id DESC LIMIT ?",
                (like, like, int(limit)),
            ).fetchall()
        except sqlite3.Error:
            return []
    return [_custom_row(r) for r in rows]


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
        try:
            custom_rows = conn.execute(
                """
                SELECT id, barcode, name, price, created_at,
                       CASE
                         WHEN barcode = :q THEN 0
                         WHEN barcode LIKE :suffix THEN 1
                         WHEN name = :q THEN 2
                         WHEN name LIKE :prefix THEN 3
                         WHEN name LIKE :any THEN 4
                         WHEN COALESCE(barcode,'') LIKE :any THEN 5
                         ELSE 6
                       END AS rank
                FROM custom_products
                WHERE name LIKE :any OR COALESCE(barcode,'') LIKE :any
                ORDER BY rank ASC, LENGTH(name) ASC, id DESC
                LIMIT :limit
                """,
                {"q": q, "suffix": like_suffix, "prefix": like_prefix, "any": like_any, "limit": limit},
            ).fetchall()
        except sqlite3.Error:
            custom_rows = []

    out = []
    for r in rows:
        item = {
            "barcode": r["barcode"],
            "name": r["name"],
            "price": r["price"],
            "rank": r["rank"],
            "meta": metas.get(r["barcode"], {}),
        }
        if table_members:
            item["in_tables"] = [k for k, v in table_members.items() if r["barcode"] in v]
        out.append(item)

    # 自己加的商品排在档案后面；条码撞了就以档案为准（档案是底档）
    seen = {r["barcode"] for r in rows if r["barcode"]}
    for r in custom_rows:
        if r["barcode"] and r["barcode"] in seen:
            continue
        item = {
            "id": r["id"],
            "barcode": r["barcode"] or "",
            "name": r["name"],
            "price": r["price"],
            "custom": True,
            "rank": r["rank"] + 10,  # 同名同时，档案在前
            "meta": {},
        }
        if table_members:
            item["in_tables"] = [
                k for k, v in table_members.items() if r["barcode"] and r["barcode"] in v
            ]
        out.append(item)

    out.sort(key=lambda it: (it["rank"], 1 if it.get("custom") else 0, len(it["name"])))
    for it in out:
        it.pop("rank", None)
    return out[:limit]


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
