"""月度矩阵表（商品行 × 日期列）读写：定位商品行、定位/补齐日期列、写入数量。"""
from __future__ import annotations

import re
import shutil
import time
from copy import copy
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from openpyxl import load_workbook
from openpyxl.utils import get_column_letter

DATE_RE = re.compile(r"^\s*(\d{1,2})\s*[.．\-月/]\s*(\d{1,2})\s*日?\s*(销量|销售|入库|进货)?\s*$")
SUM_RE = re.compile(r"^=\s*SUM\(\s*\$?([A-Z]{1,3})\$?(\d+)\s*:\s*\$?([A-Z]{1,3})\$?(\d+)\s*\)\s*$", re.IGNORECASE)
HEADER_SCAN_ROWS = 6
HEADER_SCAN_COLS = 500


@dataclass
class Layout:
    header_row: int
    name_col: int
    barcode_col: int | None = None
    stock_col: int | None = None
    remain_col: int | None = None
    actual_col: int | None = None
    note_col: int | None = None
    total_row: int | None = None
    dates: dict[tuple[int, int], dict[str, int]] = field(default_factory=dict)
    last_date_col: int = 0

    @property
    def first_data_row(self) -> int:
        return self.header_row + 1

    @property
    def last_data_row(self) -> int:
        if self.total_row:
            return self.total_row - 1
        return 1


def _text(v: Any) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v).strip()


def detect_layout(ws) -> Layout:
    max_col = min(ws.max_column or 1, HEADER_SCAN_COLS)
    best_row, best_score = 1, -1
    for r in range(1, min(HEADER_SCAN_ROWS, max(ws.max_row, 1)) + 1):
        dates = 0
        has_name = has_barcode = False
        for c in range(1, max_col + 1):
            t = _text(ws.cell(row=r, column=c).value)
            if not t:
                continue
            if DATE_RE.match(t):
                dates += 1
            if "条码" in t:
                has_barcode = True
            if "名称" in t:
                has_name = True
        score = dates * 2 + (2 if has_name else 0) + (2 if has_barcode else 0)
        if score > best_score:
            best_row, best_score = r, score

    layout = Layout(header_row=best_row, name_col=1)
    for c in range(1, max_col + 1):
        t = _text(ws.cell(row=best_row, column=c).value)
        if not t:
            continue
        if "条码" in t and layout.barcode_col is None:
            layout.barcode_col = c
        elif "名称" in t:
            layout.name_col = c
        elif "上期库存" in t or t in ("期初库存", "库存"):
            layout.stock_col = layout.stock_col or c
        elif "剩余库存" in t:
            layout.remain_col = c
        elif "实际库存" in t:
            layout.actual_col = c
        elif "备注" in t:
            layout.note_col = c
        else:
            m = DATE_RE.match(t)
            if m:
                month, day = int(m.group(1)), int(m.group(2))
                kind = "stock" if (m.group(3) or "").strip() in ("入库", "进货") else "sales"
                layout.dates.setdefault((month, day), {})[kind] = c
    layout.last_date_col = max((max(v.values()) for v in layout.dates.values()), default=0)

    # 定位“总计/合计”行
    for r in range(layout.first_data_row, (ws.max_row or 1) + 1):
        for c in range(1, min(max_col, 6) + 1):
            t = _text(ws.cell(row=r, column=c).value)
            if t in ("总计", "合计") or t.startswith("总计") or t.startswith("合计"):
                layout.total_row = r
                break
        if layout.total_row:
            break

    _guess_barcode_col(ws, layout)
    return layout


BARCODE_RE = re.compile(r"^\d{8,14}$")


def _guess_barcode_col(ws, layout: Layout) -> None:
    """表头里没写“条码”时按数据猜一列。

    有的表（比如香烟每日销售记录表）把条码放在第二列但表头不写标题，
    结果整列条码都读不到，界面上只能显示“—”。这里看数据区：
    某列多数格子是 8–14 位纯数字，就认为它是条码列。
    """
    if layout.barcode_col:
        return
    last = layout.last_data_row
    if last < layout.first_data_row:
        # 没有合计行、认不出数据区时，退化成从表头下面往下看 30 行
        last = min((ws.max_row or layout.first_data_row), layout.first_data_row + 29)
    skip = {layout.name_col, layout.stock_col, layout.remain_col, layout.actual_col, layout.note_col}
    for cols in layout.dates.values():
        skip |= set(cols.values())
    right = max(layout.last_date_col or 0, max((c for c in skip if c), default=0), 1)
    rows = range(layout.first_data_row, min(last, layout.first_data_row + 29) + 1)

    best_col, best_ratio = None, 0.0
    for c in range(1, right + 1):
        if c in skip:
            continue
        hit = seen = 0
        for r in rows:
            t = _text(ws.cell(row=r, column=c).value)
            if not t:
                continue
            seen += 1
            if BARCODE_RE.match(t):
                hit += 1
        if seen < 5:
            continue
        ratio = hit / seen
        if ratio >= 0.6 and ratio > best_ratio:
            best_col, best_ratio = c, ratio
    if best_col:
        layout.barcode_col = best_col


def resolve_sheet(wb, pattern: str, month: int):
    target = pattern.format(month=month)
    norm = lambda s: re.sub(r"\s+", "", str(s))
    for name in wb.sheetnames:
        if norm(name) == norm(target):
            return wb[name]
    for name in wb.sheetnames:
        if norm(name).startswith(f"{month}月"):
            return wb[name]
    return None


def build_index(ws, layout: Layout) -> tuple[dict[str, int], dict[str, int]]:
    by_barcode: dict[str, int] = {}
    by_name: dict[str, int] = {}
    if not layout.last_data_row or layout.last_data_row < layout.first_data_row:
        return by_barcode, by_name
    for r in range(layout.first_data_row, layout.last_data_row + 1):
        if layout.barcode_col:
            bc = _text(ws.cell(row=r, column=layout.barcode_col).value)
            if bc:
                by_barcode.setdefault(bc, r)
        nm = _text(ws.cell(row=r, column=layout.name_col).value)
        if nm:
            by_name.setdefault(nm, r)
    return by_barcode, by_name


def find_row(ws, layout: Layout, barcode: str, name: str, index=None) -> tuple[int | None, str]:
    by_barcode, by_name = index or build_index(ws, layout)
    if barcode:
        if barcode in by_barcode:
            return by_barcode[barcode], "条码精确匹配"
        bc_norm = barcode.lstrip("0")
        for bc, r in by_barcode.items():
            if bc.lstrip("0") == bc_norm and bc_norm:
                return r, "条码匹配(忽略前导0)"
    if name:
        if name in by_name:
            return by_name[name], "名称精确匹配"
        for nm, r in by_name.items():
            if name in nm or nm in name:
                return r, f"名称近似匹配（{nm}）"
    return None, "未找到"


def _style_from(dst, src) -> None:
    try:
        if src.has_style:
            dst._style = copy(src._style)
    except Exception:
        pass


def ensure_date_col(ws, layout: Layout, month: int, day: int, kind: str) -> tuple[int, bool]:
    """返回 (列号, 是否新建列)。"""
    entry = layout.dates.get((month, day)) or {}
    if kind in entry:
        return entry[kind], False

    insert_at = layout.remain_col or (layout.last_date_col + 1 if layout.last_date_col else 1)
    ws.insert_cols(insert_at)
    new_layout = detect_layout(ws)
    new_col = insert_at
    prev_col = max(1, new_col - 1)

    # 新列样式：复制左侧相邻列
    last_row = max(new_layout.last_data_row or 1, new_layout.total_row or 1)
    for r in range(1, min(last_row, ws.max_row or 1) + 1):
        _style_from(ws.cell(row=r, column=new_col), ws.cell(row=r, column=prev_col))

    header_text = f"{month}.{day}" + ("入库" if kind == "stock" else "销量")
    ws.cell(row=new_layout.header_row, column=new_col).value = header_text

    # 修复公式：垂直求和（总计行）与水平求和（剩余库存）
    _repair_formulas_after_insert(ws, new_layout, new_col)
    return new_col, True


def _repair_formulas_after_insert(ws, layout: Layout, insert_at: int) -> None:
    total = layout.total_row
    if total:
        for c in range(1, min(ws.max_column or 1, HEADER_SCAN_COLS) + 1):
            cell = ws.cell(row=total, column=c)
            m = SUM_RE.match(_text(cell.value)) if isinstance(cell.value, str) else None
            if not m:
                continue
            sc, _, ec = m.group(1), m.group(2), m.group(3)
            if sc.upper() == ec.upper():  # 单列垂直求和：改成本列
                letter = get_column_letter(c)
                cell.value = f"=SUM({letter}{m.group(2)}:{letter}{m.group(4)})"
    for col in (layout.remain_col, layout.actual_col):
        if not col:
            continue
        prev = get_column_letter(max(1, col - 1))
        for r in range(layout.first_data_row, (layout.last_data_row or 0) + 1):
            cell = ws.cell(row=r, column=col)
            if not isinstance(cell.value, str):
                continue
            m = SUM_RE.match(cell.value)
            if not m:
                continue
            sc, sr, ec, er = m.group(1), m.group(2), m.group(3), m.group(4)
            if sr == er:  # 单行水平求和（上期库存+每日）：终点改为左邻列
                cell.value = f"=SUM({sc}{sr}:{prev}{er})"


def append_product_row(ws, layout: Layout, name: str, barcode: str) -> int:
    total = layout.total_row or ((ws.max_row or 1) + 1)
    ws.insert_rows(total)
    new_row = total
    src_row = new_row - 1
    last_col = max(layout.note_col or 0, layout.last_date_col or 0, layout.actual_col or 0, 1)
    for c in range(1, last_col + 1):
        _style_from(ws.cell(row=new_row, column=c), ws.cell(row=src_row, column=c))
    try:
        ws.row_dimensions[new_row].height = ws.row_dimensions[src_row].height
    except Exception:
        pass
    ws.cell(row=new_row, column=layout.name_col).value = name
    if layout.barcode_col and barcode:
        cell = ws.cell(row=new_row, column=layout.barcode_col)
        cell.value = barcode
        cell.number_format = "@"
    # 剩余库存公式重算
    if layout.remain_col and layout.stock_col and layout.last_date_col:
        first = get_column_letter(layout.stock_col)
        prev = get_column_letter(layout.remain_col - 1)
        ws.cell(row=new_row, column=layout.remain_col).value = f"=SUM({first}{new_row}:{prev}{new_row})"
    return new_row


def write_qty(ws, layout: Layout, row: int, col: int, qty: float, header: str) -> dict:
    cell = ws.cell(row=row, column=col)
    before = cell.value
    new_value = qty
    if isinstance(before, (int, float)) and before not in (None, ""):
        new_value = before + qty  # 同一天重复录入则累加
    cell.value = new_value
    if isinstance(new_value, float) and new_value.is_integer():
        cell.value = int(new_value)
    return {"row": row, "col": col, "header": header, "before": before, "after": cell.value}


class WorkbookCache:
    """按文件路径缓存已打开的 workbook，避免重复加载。"""

    def __init__(self) -> None:
        self._data: dict[str, dict[str, Any]] = {}

    def get(self, path: str):
        p = Path(path)
        if not p.exists():
            raise FileNotFoundError(f"表格不存在：{p}")
        mtime = p.stat().st_mtime
        cached = self._data.get(str(p))
        if cached and cached["mtime"] == mtime:
            return cached["wb"], cached["mtime"]
        if cached:
            try:
                cached["wb"].close()
            except Exception:
                pass
        wb = load_workbook(p)  # 保留公式
        self._data[str(p)] = {"wb": wb, "mtime": mtime}
        return wb, mtime

    def invalidate(self, path: str) -> None:
        cached = self._data.pop(str(path), None)
        if cached:
            try:
                cached["wb"].close()
            except Exception:
                pass


CACHE = WorkbookCache()


def list_month_sheets(wb) -> list[tuple[int, str]]:
    out = []
    for name in wb.sheetnames:
        m = re.match(r"^\s*(\d{1,2})\s*月", name)
        if m:
            out.append((int(m.group(1)), name))
    return out


def create_month_sheet(path: str, pattern: str, month: int, do_backup: bool = True) -> dict:
    """按上个月的最后一个表页复制生成新月表页（清空日期列数据、结转上期库存）。"""
    p = Path(path)
    wb = load_workbook(p)
    try:
        target_name = pattern.format(month=month)
        norm = lambda s: re.sub(r"\s+", "", str(s))
        if any(norm(n) == norm(target_name) for n in wb.sheetnames):
            raise ValueError(f"表页“{target_name}”已存在，无需创建。")

        months = list_month_sheets(wb)
        if not months:
            raise ValueError("未在该表格中找到形如“12月”的月份表页，无法复制生成。")
        src_month, src_name = max(months)
        ws_src = wb[src_name]
        layout = detect_layout(ws_src)

        # 结转库存：优先读公式缓存值，读不到则按“上期库存 + 每日增减”直接算
        carry: dict[int, Any] = {}
        if layout.remain_col:
            try:
                wb_vals = load_workbook(p, data_only=True)
                ws_vals = wb_vals[src_name]
                for r in range(layout.first_data_row, layout.last_data_row + 1):
                    carry[r] = ws_vals.cell(row=r, column=layout.remain_col).value
                wb_vals.close()
            except Exception:
                carry = {}
        if layout.stock_col:
            date_cols = [c for cols in layout.dates.values() for c in cols.values()]
            for r in range(layout.first_data_row, layout.last_data_row + 1):
                if carry.get(r) is not None:
                    continue
                base = ws_src.cell(row=r, column=layout.stock_col).value
                total = base if isinstance(base, (int, float)) else 0
                for c in date_cols:
                    v = ws_src.cell(row=r, column=c).value
                    if isinstance(v, (int, float)):
                        total += v
                carry[r] = total

        new_ws = wb.copy_worksheet(ws_src)
        new_ws.title = target_name[:31]
        new_layout = detect_layout(new_ws)

        # 表头改为新月份、清空日期列数据
        for (m, d), cols in new_layout.dates.items():
            for kind, c in cols.items():
                text = f"{month}.{d}" + ("入库" if kind == "stock" else "销量")
                new_ws.cell(row=new_layout.header_row, column=c).value = text
            for r in range(new_layout.first_data_row, new_layout.last_data_row + 1):
                for c in cols.values():
                    new_ws.cell(row=r, column=c).value = None

        if new_layout.stock_col and carry:
            for r, v in carry.items():
                if r <= new_layout.last_data_row:
                    new_ws.cell(row=r, column=new_layout.stock_col).value = v

        save_with_backup(wb, str(p), do_backup=do_backup)
        return {"sheet": new_ws.title, "source": src_name, "source_month": src_month}
    finally:
        try:
            wb.close()
        except Exception:
            pass



def save_with_backup(wb, path: str, do_backup: bool = True) -> str | None:
    from .config import backup_file

    bak = backup_file(path) if do_backup else None
    target = Path(path)
    tmp = target.with_suffix(target.suffix + ".tmp")
    wb.save(tmp)
    # 等待 Excel/WPS 释放文件句柄（Windows 常见占用）
    last_err = None
    for _ in range(6):
        try:
            shutil.move(str(tmp), str(target))
            break
        except PermissionError as e:
            last_err = e
            time.sleep(0.6)
    else:
        raise PermissionError(
            f"无法写入 {target.name}，请先关闭正在打开该文件的 Excel/WPS 后重试。（{last_err}）"
        )
    CACHE.invalidate(str(target))
    return bak
