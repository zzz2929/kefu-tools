"""退货明细：每天一张同格式表格，自动创建并填入数据。"""
from __future__ import annotations

import shutil
from copy import copy
from decimal import ROUND_DOWN, Decimal
from pathlib import Path
from typing import Any

from openpyxl import load_workbook
from openpyxl.utils import get_column_letter

from .config import TEMPLATE_DIR, load_config

# 金额一律「直接舍去」到分，不做四舍五入（店铺口径：0.555×27.44=15.2292 → 15.22）
CENT = Decimal("0.01")


def money(value: Any) -> float:
    """数量×单价的金额：截掉第三位小数，只留两位。"""
    return float(Decimal(str(value)).quantize(CENT, rounding=ROUND_DOWN))


def amount_of(qty: Any, price: Any) -> float:
    """数量 × 单价，截两位不进位。"""
    try:
        return money(Decimal(str(qty)) * Decimal(str(price)))
    except Exception:  # noqa: BLE001 - 数量/单价缺失或非数字时按 0 处理
        return 0.0

HEADER_KEYS = {
    "date": ("日期",),
    "region": ("区域",),
    "name": ("商品名称", "名称"),
    "qty": ("数量",),
    "reason": ("原因", "退货原因"),
    "amount": ("金额",),
}


def _text(v: Any) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v).strip()


def _header_map(ws) -> tuple[int, dict[str, int]]:
    best = (1, {})
    for r in range(1, min(8, ws.max_row or 1) + 1):
        mapping: dict[str, int] = {}
        for c in range(1, min(ws.max_column or 1, 20) + 1):
            t = _text(ws.cell(row=r, column=c).value)
            if not t:
                continue
            for key, words in HEADER_KEYS.items():
                if key in mapping:
                    continue
                if any(w in t for w in words):
                    mapping[key] = c
                    break
        if len(mapping) > len(best[1]):
            best = (r, mapping)
    return best


def _region_reader(ws, hmap: dict[str, int]):
    """返回「取某行区域值」的函数：区域列是合并单元格，只有段首行有值，其余行沿用段首。"""
    col = hmap.get("region")
    if not col:
        return lambda r: ""
    spans: dict[int, int] = {}
    for rng in ws.merged_cells.ranges:
        if rng.min_col <= col <= rng.max_col:
            for r in range(rng.min_row + 1, rng.max_row + 1):
                spans[r] = rng.min_row

    def get(r: int) -> str:
        return _text(ws.cell(row=spans.get(r, r), column=col).value)

    return get


def _total_row(ws, header_row: int) -> int | None:
    for r in range(header_row + 1, (ws.max_row or 1) + 1):
        t = _text(ws.cell(row=r, column=1).value)
        if t.startswith("合") and ("计" in t or "计" in t):
            return r
        for c in range(1, min(ws.max_column or 1, 3) + 1):
            tt = _text(ws.cell(row=r, column=c).value)
            if tt.startswith("合") and "计" in tt:
                return r
    return None


def resolve_output(date: tuple[int, int] | str, cfg: dict | None = None) -> Path:
    cfg = cfg or load_config()["returns"]
    if isinstance(date, str):
        mm, dd = date.split("-")[1], date.split("-")[2]
    else:
        mm, dd = f"{date[0]:02d}", f"{date[1]:02d}"
    name = cfg["filename"].format(mm=mm, dd=dd, yyyy="", yyyy_mm="")
    out_dir = str(cfg.get("output_dir") or "").strip()
    if not out_dir:
        raise FileNotFoundError("还没选退货明细输出目录，先在引导或「设置 → 退货明细输出目录」里选一下")
    return Path(out_dir) / name


def read_returns(date: tuple[int, int] | str, cfg: dict | None = None) -> dict:
    """读取当天退货明细表里已有的明细行（用于界面核对）。"""
    cfg = cfg or load_config()["returns"]
    if not str(cfg.get("output_dir") or "").strip():
        info: dict[str, Any] = {"path": "", "exists": False, "items": [], "header_row": None, "configured": False}
        return info
    out_path = resolve_output(date, cfg)
    info: dict[str, Any] = {"path": str(out_path), "exists": out_path.exists(), "items": [], "header_row": None}
    if not out_path.exists():
        return info
    wb = load_workbook(out_path, data_only=True)
    try:
        ws = wb[wb.sheetnames[0]]
        header_row, hmap = _header_map(ws)
        if not hmap:
            return info
        info["header_row"] = header_row
        total_row = _total_row(ws, header_row)
        end = (total_row - 1) if total_row else (ws.max_row or header_row)
        get_region = _region_reader(ws, hmap)
        for r in range(header_row + 1, end + 1):
            name = _text(ws.cell(row=r, column=hmap["name"]).value) if "name" in hmap else ""
            if not name:
                continue
            region = get_region(r)
            info["items"].append(
                {
                    "row": r,
                    "date": _text(ws.cell(row=r, column=hmap["date"]).value) if "date" in hmap else "",
                    "region": region,
                    "name": name,
                    "qty": ws.cell(row=r, column=hmap["qty"]).value if "qty" in hmap else None,
                    "reason": _text(ws.cell(row=r, column=hmap["reason"]).value) if "reason" in hmap else "",
                    "amount": ws.cell(row=r, column=hmap["amount"]).value if "amount" in hmap else None,
                }
            )
    finally:
        wb.close()
    return info


def add_returns(items: list[dict], date: tuple[int, int], cfg: dict | None = None) -> dict:
    """把退货条目写入当天的退货明细表（不存在则按模板新建）。"""
    cfg = cfg or load_config()["returns"]
    mm, dd = date
    date_label = f"{mm:02d}.{dd:02d}"
    out_path = resolve_output(date, cfg)

    template = Path(str(cfg.get("template") or "").strip() or ".")
    if not template.is_file():
        alt = sorted(TEMPLATE_DIR.glob("*.xlsx"))
        if not alt:
            raise FileNotFoundError(
                "退货明细模板不存在：还没选模板，先在引导或「设置 → 退货明细模板」里选一张 12.01退货明细.xlsx 这样的表"
            )
        template = alt[0]

    created = False
    if out_path.exists():
        wb = load_workbook(out_path)
    else:
        wb = load_workbook(template)
        created = True
        out_path.parent.mkdir(parents=True, exist_ok=True)

    ws = wb[wb.sheetnames[0]]
    header_row, hmap = _header_map(ws)
    if not hmap:
        raise ValueError("退货明细模板中未找到表头（日期/区域/商品名称/数量/原因/金额），请在设置中检查模板文件。")
    total_row = _total_row(ws, header_row)

    # 读取已有数据（追加场景）
    existing: list[dict] = []
    if not created:
        end = (total_row - 1) if total_row else (ws.max_row or header_row)
        get_region = _region_reader(ws, hmap)
        for r in range(header_row + 1, end + 1):
            name = _text(ws.cell(row=r, column=hmap["name"]).value) if "name" in hmap else ""
            if not name:
                continue
            region = get_region(r)
            existing.append(
                {
                    "date": _text(ws.cell(row=r, column=hmap["date"]).value) if "date" in hmap else "",
                    "region": region,
                    "name": name,
                    "qty": ws.cell(row=r, column=hmap["qty"]).value if "qty" in hmap else None,
                    "reason": _text(ws.cell(row=r, column=hmap["reason"]).value) if "reason" in hmap else "",
                    "amount": ws.cell(row=r, column=hmap["amount"]).value if "amount" in hmap else None,
                }
            )

    for it in items:
        qty = float(it.get("qty") or 0)
        price = it.get("price")
        amount = it.get("amount")
        if amount in (None, "") and price not in (None, ""):
            amount = amount_of(qty, price)
        elif amount not in (None, ""):
            amount = money(amount)
        existing.append(
            {
                "date": it.get("date") or date_label,
                "region": it.get("region") or "",
                "name": it.get("name") or "",
                "qty": qty,
                "reason": it.get("reason") or "",
                "amount": amount,
            }
        )

    # 补齐日期/区域（同一张表只填一次）
    for e in existing:
        if not e.get("date"):
            e["date"] = date_label

    # 按设置里的「退货区域」顺序排序：同区域成段，段内保持录入先后
    order = [str(r).strip() for r in (cfg.get("regions") or []) if str(r).strip()]

    def _rank(e: dict) -> int:
        r = (e.get("region") or "").strip()
        if r in order:
            return order.index(r)
        return len(order) + (1 if r else 2)  # 没配置过的区域排最后，空区域垫底

    existing.sort(key=_rank)

    # 记录样式原型
    first_data = header_row + 1
    proto_row = min(first_data, ws.max_row or first_data)
    proto_cols = {c: ws.cell(row=proto_row, column=c) for c in range(1, (ws.max_column or 6) + 1)}
    proto_style = {c: copy(cell._style) if cell.has_style else None for c, cell in proto_cols.items()}
    try:
        proto_height = ws.row_dimensions[proto_row].height
    except Exception:
        proto_height = None
    total_style = None
    total_height = None
    if total_row:
        total_style = {c: copy(ws.cell(row=total_row, column=c)._style) if ws.cell(row=total_row, column=c).has_style else None
                       for c in range(1, (ws.max_column or 6) + 1)}
        try:
            total_height = ws.row_dimensions[total_row].height
        except Exception:
            total_height = None

    for rng in list(ws.merged_cells.ranges):
        ws.unmerge_cells(str(rng))
    end_row = (total_row or ws.max_row or header_row + 1)
    ws.delete_rows(header_row + 1, max(0, end_row - header_row))

    n = len(existing)
    start_row = header_row + 1
    last_row = start_row + n - 1
    for i, e in enumerate(existing):
        r = start_row + i
        vals = {
            "date": e["date"],
            "region": e.get("region") or "",
            "name": e["name"],
            "qty": e["qty"],
            "reason": e.get("reason") or "",
            "amount": e.get("amount"),
        }
        for key, val in vals.items():
            col = hmap.get(key)
            if not col:
                continue
            cell = ws.cell(row=r, column=col)
            cell.value = val
            if proto_style.get(col) is not None:
                cell._style = copy(proto_style[col])
        if proto_height:
            ws.row_dimensions[r].height = proto_height

    # 合计行
    tot = last_row + 1
    cols = sorted(set(hmap.values()))
    if "amount" in hmap:
        max_col = hmap["amount"]
    else:
        max_col = max(cols) if cols else 6
    a_cell = ws.cell(row=tot, column=1)
    a_cell.value = "合       计："
    if total_style and total_style.get(1) is not None:
        a_cell._style = copy(total_style[1])
    for c in range(1, max_col + 1):
        cell = ws.cell(row=tot, column=c)
        if total_style and total_style.get(c) is not None:
            cell._style = copy(total_style[c])
    amt_col = hmap.get("amount", max_col)
    amt_letter = get_column_letter(amt_col)
    f_cell = ws.cell(row=tot, column=amt_col)
    f_cell.value = f"=SUM({amt_letter}{start_row}:{amt_letter}{last_row})" if n else 0
    if total_height:
        ws.row_dimensions[tot].height = total_height

    # 合并单元格：日期列整段、区域列按连续分组
    if n:
        if "date" in hmap and n > 1:
            d_col = get_column_letter(hmap["date"])
            ws.merge_cells(f"{d_col}{start_row}:{d_col}{last_row}")
        if "region" in hmap:
            r_col = get_column_letter(hmap["region"])
            i = 0
            while i < n:
                j = i
                region = existing[i].get("region") or ""
                while j + 1 < n and (existing[j + 1].get("region") or "") == region:
                    j += 1
                if j > i and region:
                    ws.merge_cells(f"{r_col}{start_row + i}:{r_col}{start_row + j}")
                i = j + 1
    if max_col > 1:
        ws.merge_cells(start_row=tot, start_column=1, end_row=tot, end_column=max_col - 1)

    wb.save(out_path)
    return {
        "path": str(out_path),
        "created": created,
        "rows": n,
        "total_row": tot,
        "items": existing,
    }
