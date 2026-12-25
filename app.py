"""商超客服每日工作台 —— FastAPI 应用入口。"""
from __future__ import annotations

import os
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import Body, FastAPI, File, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from openpyxl.utils import get_column_letter

from core import database, ocr_memory, returns
from core.activity import format_activity, recognize_activity
from core.config import DATA_DIR, UPLOAD_DIR, ensure_dirs, load_config, update_config
from core.excel_month import (
    CACHE,
    append_product_row,
    build_index,
    create_month_sheet,
    detect_layout,
    ensure_date_col,
    find_row,
    resolve_sheet,
    save_with_backup,
    write_qty,
)
from core.ocr import format_items, recognize_image

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"

app = FastAPI(title="商超客服每日工作台", version="1.0.0")
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.middleware("http")
async def _no_cache_static(request, call_next):
    """静态资源一律不缓存：改完样式/脚本刷新页面即生效。"""
    response = await call_next(request)
    if request.url.path.startswith("/static") or request.url.path == "/":
        response.headers["Cache-Control"] = "no-store, must-revalidate"
    return response

WEEKDAYS = ["星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日"]


def _parse_date(value: str | None) -> datetime:
    if not value:
        return datetime.now()
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%m-%d"):
        try:
            dt = datetime.strptime(value.strip(), fmt)
            if fmt == "%m-%d":
                dt = dt.replace(year=datetime.now().year)
            return dt
        except ValueError:
            continue
    return datetime.now()


def _sheet_state(key: str, tcfg: dict, dt: datetime) -> dict:
    raw = str(tcfg.get("path") or "").strip()
    path = Path(raw) if raw else None
    info: dict[str, Any] = {
        "key": key,
        "label": tcfg.get("label", key),
        "path": raw,
        "exists": bool(path and path.exists()),
        "enabled": tcfg.get("enabled", True),
        "sheet": None,
        "sheet_exists": False,
        "today": {},
        "progress": {"filled": 0, "total": 0},
    }
    if path is None:
        info["hint"] = "还没选这张表的文件（设置 → 表格路径）"
        return info
    if not path.exists():
        return info
    try:
        wb, _ = CACHE.get(str(path))
        ws = resolve_sheet(wb, tcfg["sheet_pattern"], dt.month)
        if ws is None:
            info["hint"] = f"缺少 {dt.month} 月表页，可在设置中复制上月表页生成"
            return info
        layout = detect_layout(ws)
        info["sheet"] = ws.title
        info["sheet_exists"] = True
        entry = layout.dates.get((dt.month, dt.day), {})
        for kind in ("sales", "stock"):
            col = entry.get(kind)
            if col:
                header = ws.cell(row=layout.header_row, column=col).value
                info["today"][kind] = {
                    "col": col,
                    "letter": get_column_letter(col),
                    "header": str(header or f"{dt.month}.{dt.day}"),
                }
        filled = 0
        total = max(0, layout.last_data_row - layout.first_data_row + 1)
        col = entry.get("sales")
        if col:
            for r in range(layout.first_data_row, layout.last_data_row + 1):
                v = ws.cell(row=r, column=col).value
                if v not in (None, "", 0):
                    filled += 1
        info["progress"] = {"filled": filled, "total": total}
    except Exception as e:  # noqa: BLE001
        info["error"] = str(e)
    return info


@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/state")
def state(date: str | None = None) -> dict:
    dt = _parse_date(date)
    cfg = load_config()
    tables = [_sheet_state(k, v, dt) for k, v in cfg["tables"].items()]
    rcfg = cfg["returns"]
    out_dir = str(rcfg.get("output_dir") or "").strip()
    try:
        out_path = returns.resolve_output((dt.month, dt.day), rcfg) if out_dir else None
    except Exception:  # noqa: BLE001
        out_path = None
    tpl = str(rcfg.get("template") or "").strip()
    regions = list(rcfg.get("regions", []) or [])
    reasons = list(rcfg.get("reasons", []) or [])
    return {
        "today": dt.strftime("%Y-%m-%d"),
        "month": dt.month,
        "day": dt.day,
        "weekday": WEEKDAYS[dt.weekday()],
        "products": {
            "count": database.count_products(),
            "imported_at": database.get_setting("products_imported_at"),
            "source": database.get_setting("products_source"),
        },
        "tables": tables,
        "returns": {
            "path": str(out_path) if out_path else "",
            "exists": bool(out_path and out_path.exists()),
            "configured": bool(out_dir),
            "template": tpl,
            "template_exists": bool(tpl) and Path(tpl).exists(),
            "regions": regions,
            "reasons": reasons,
            "known_regions": database.known_regions(),
        },
        "ocr": {"template": cfg["ocr"]["template"]},
        "activity": {"template": cfg.get("activity", {}).get("template", "{name}{price}{unit}！")},
        "config": cfg,
    }


def _norm_name(value: str) -> str:
    """名称归一键：去掉空格与括号差异，便于「表内是否有这个商品」的判断。"""
    s = str(value or "")
    for a, b in (("(", "（"), (")", "）")):
        s = s.replace(a, b)
    return re.sub(r"\s+", "", s)


def _table_members() -> dict[str, dict[str, set[str]]]:
    """每张表里已有的商品（条码集合 + 名称集合），用于 tab 过滤。"""
    cfg = load_config()
    dt = datetime.now()
    out: dict[str, dict[str, set[str]]] = {}
    for key, tcfg in cfg["tables"].items():
        bcs: set[str] = set()
        nms: set[str] = set()
        raw = str(tcfg.get("path") or "").strip()
        if not raw:
            out[key] = {"barcodes": bcs, "names": nms}
            continue
        try:
            wb, _ = CACHE.get(raw)
            ws = resolve_sheet(wb, tcfg["sheet_pattern"], dt.month)
            if ws is not None:
                layout = detect_layout(ws)
                by_bc, by_name = build_index(ws, layout)
                for bc in by_bc:
                    bcs.add(bc)
                    bcs.add(bc.lstrip("0"))
                for nm in by_name:
                    nms.add(_norm_name(nm))
        except Exception:
            pass
        out[key] = {"barcodes": bcs, "names": nms}
    return out


@app.get("/api/products")
def products(q: str = "", limit: int = 25, table: str = "") -> dict:
    members = _table_members()
    items = database.search_products(q, limit=limit)

    def in_tables(it: dict) -> list[str]:
        bc = database.norm_barcode(it.get("barcode"))
        nm = _norm_name(it.get("name"))
        hit = []
        for key, m in members.items():
            if (bc and (bc in m["barcodes"] or bc.lstrip("0") in m["barcodes"])) or (nm and nm in m["names"]):
                hit.append(key)
        return hit

    for it in items:
        it["in_tables"] = in_tables(it)

    if not table:
        return {"items": items, "extra": [], "query": q, "table": ""}
    # 按当前 tab 的表格过滤：先给本表商品，再给「不在本表」的商品（可追加到表尾）
    hit = [it for it in items if table in it["in_tables"]]
    miss = [it for it in items if table not in it["in_tables"]]
    extra = [it for it in miss if not it["in_tables"]][:8]
    return {"items": hit, "extra": extra, "miss_count": len(miss), "query": q, "table": table}


@app.post("/api/products/import")
def import_products(payload: dict = Body(default={})) -> dict:
    try:
        res = database.import_products(payload.get("path"))
        return {"ok": True, **res}
    except Exception as e:  # noqa: BLE001
        return JSONResponse(status_code=400, content={"ok": False, "error": str(e)})


@app.get("/api/products/custom")
def custom_products(q: str = "", limit: int = 200) -> dict:
    items = database.list_custom_products(q, limit=limit)
    return {"items": items, "count": database.count_custom_products(), "query": q}


@app.post("/api/products/custom")
def add_custom_product(payload: dict = Body(default={})) -> dict:
    try:
        item = database.add_custom_product(
            barcode=payload.get("barcode"), name=payload.get("name"), price=payload.get("price")
        )
        return {"ok": True, "item": item, "count": database.count_custom_products()}
    except Exception as e:  # noqa: BLE001
        return JSONResponse(status_code=400, content={"ok": False, "error": str(e)})


@app.delete("/api/products/custom/{pid}")
def delete_custom_product(pid: int) -> dict:
    try:
        ok = database.delete_custom_product(pid)
        return {"ok": ok, "count": database.count_custom_products()}
    except Exception as e:  # noqa: BLE001
        return JSONResponse(status_code=400, content={"ok": False, "error": str(e)})


@app.post("/api/ocr")
async def ocr(file: UploadFile = File(...)) -> dict:
    ensure_dirs()
    cfg = load_config()["ocr"]
    suffix = Path(file.filename or "upload.png").suffix or ".png"
    dest = UPLOAD_DIR / f"ocr_{int(time.time() * 1000)}{suffix}"
    dest.write_bytes(await file.read())
    try:
        res = recognize_image(dest, cfg.get("drop_keywords"))
    except Exception as e:  # noqa: BLE001
        return JSONResponse(status_code=400, content={"ok": False, "error": f"识别失败：{e}"})
    text = format_items(res["items"], cfg.get("template", "{name} {price}！"))
    return {
        "ok": True,
        "items": res["items"],
        "lines": res["lines"],
        "text": text,
        "template": cfg.get("template"),
        "file": str(dest),
    }


@app.post("/api/activity")
async def activity_ocr(files: list[UploadFile] = File(...)) -> dict:
    """活动海报识别：一次可传多张，走黄底价签切块识别。"""
    ensure_dirs()
    cfg = load_config().get("activity", {})
    items: list[dict] = []
    raws: list[str] = []
    reports: list[dict] = []
    for f in files:
        suffix = Path(f.filename or "poster.png").suffix or ".png"
        dest = UPLOAD_DIR / f"activity_{int(time.time() * 1000)}_{len(reports)}{suffix}"
        dest.write_bytes(await f.read())
        try:
            res = recognize_activity(dest)
        except Exception as e:  # noqa: BLE001
            return JSONResponse(status_code=400, content={"ok": False, "error": f"识别失败：{e}"})
        src = Path(f.filename or dest.name).stem
        for it in res["items"]:
            it["source"] = src
            items.append(it)
        raws.append(f"===== {src} =====")
        raws.extend(res["lines"])
        reports.append({"file": src, "mode": res["mode"], "count": res["count"], "named": res["named"]})
    items, corrected = ocr_memory.apply(items)
    tpl = cfg.get("template") or "{name}{price}{unit}！"
    text = format_activity(items, tpl)
    return {
        "ok": True,
        "items": items,
        "files": reports,
        "raw": raws,
        "text": text,
        "template": tpl,
        "need_check": sum(1 for it in items if not it.get("ok")),
        "corrected": corrected,
    }


@app.post("/api/ocr/learn")
def ocr_learn(payload: dict = Body(...)) -> dict:
    """人工改正后的条目回传：记住「原始识别 → 改正结果」，下次识别自动套用。"""
    try:
        res = ocr_memory.record(payload.get("pairs") or [])
    except Exception as e:  # noqa: BLE001
        return JSONResponse(status_code=400, content={"ok": False, "error": str(e)})
    return {"ok": True, **res}


@app.get("/api/ocr/memory")
def ocr_memory_list() -> dict:
    items = ocr_memory.list_all()
    return {"ok": True, "items": items, "count": len(items)}


@app.post("/api/ocr/memory/delete")
def ocr_memory_delete(payload: dict = Body(...)) -> dict:
    ids = [int(i) for i in (payload.get("ids") or [])]
    deleted = ocr_memory.delete(ids)
    return {"ok": True, "deleted": deleted, "total": ocr_memory.count()}


@app.post("/api/ocr/memory/clear")
def ocr_memory_clear() -> dict:
    deleted = ocr_memory.clear()
    return {"ok": True, "deleted": deleted, "total": 0}


@app.get("/api/returns/list")
def returns_list(date: str | None = None) -> dict:
    dt = _parse_date(date)
    cfg = load_config()
    try:
        info = returns.read_returns((dt.month, dt.day), cfg["returns"])
        return {"ok": True, "date": dt.strftime("%Y-%m-%d"), **info}
    except Exception as e:  # noqa: BLE001
        return JSONResponse(status_code=400, content={"ok": False, "error": str(e)})


@app.get("/api/table/{key}/rows")
def table_rows(key: str, date: str | None = None) -> dict:
    dt = _parse_date(date)
    cfg = load_config()
    tcfg = cfg["tables"].get(key)
    if not tcfg:
        return JSONResponse(status_code=404, content={"error": "未知表格"})
    raw = str(tcfg.get("path") or "").strip()
    if not raw:
        return JSONResponse(status_code=400, content={"rows": [], "error": "还没选这张表的文件"})
    try:
        wb, _ = CACHE.get(raw)
        ws = resolve_sheet(wb, tcfg["sheet_pattern"], dt.month)
        if ws is None:
            return {"rows": [], "error": f"缺少 {dt.month} 月表页"}
        layout = detect_layout(ws)
        entry = layout.dates.get((dt.month, dt.day), {})
        col = entry.get("sales")
        rows = []
        for r in range(layout.first_data_row, layout.last_data_row + 1):
            name = ws.cell(row=r, column=layout.name_col).value
            if not name:
                continue
            barcode = ws.cell(row=r, column=layout.barcode_col).value if layout.barcode_col else None
            rows.append(
                {
                    "row": r,
                    "name": str(name),
                    "barcode": database.norm_barcode(barcode),
                    "today": ws.cell(row=r, column=col).value if col else None,
                }
            )
        return {"rows": rows, "sheet": ws.title, "today_col": col, "header": (ws.cell(row=layout.header_row, column=col).value if col else None)}
    except Exception as e:  # noqa: BLE001
        return JSONResponse(status_code=400, content={"error": str(e)})


def _commit_sales(payload: dict, dt: datetime) -> dict:
    cfg = load_config()
    items = payload.get("items") or []
    mode = payload.get("mode", "sale")
    kind = "stock" if mode == "stock" else "sales"
    targets = payload.get("targets")
    allow_append = bool(payload.get("allow_append"))
    append_key = payload.get("append_table")

    ctxs: dict[str, dict] = {}
    errors: list[str] = []
    for key, tcfg in cfg["tables"].items():
        if not tcfg.get("enabled", True):
            continue
        raw = str(tcfg.get("path") or "").strip()
        if not raw:
            errors.append(f"{tcfg.get('label', key)} 还没选择文件")
            continue
        if not Path(raw).exists():
            errors.append(f"{tcfg.get('label', key)} 文件不存在")
            continue
        try:
            wb, _ = CACHE.get(raw)
            ws = resolve_sheet(wb, tcfg["sheet_pattern"], dt.month)
            if ws is None:
                errors.append(f"{tcfg.get('label', key)} 缺少 {dt.month} 月表页")
                continue
            layout = detect_layout(ws)
            by_bc, by_name = build_index(ws, layout)
            ctxs[key] = {
                "cfg": tcfg,
                "wb": wb,
                "ws": ws,
                "layout": layout,
                "index": (by_bc, by_name),
                "dirty": False,
            }
        except Exception as e:  # noqa: BLE001
            errors.append(f"{tcfg.get('label', key)} 读取失败：{e}")

    results = []
    for it in items:
        barcode = database.norm_barcode(it.get("barcode"))
        name = (it.get("name") or "").strip()
        try:
            qty = float(it.get("qty"))
        except (TypeError, ValueError):
            results.append({"ok": False, "name": name, "barcode": barcode, "error": "数量无效"})
            continue
        if qty == 0:
            results.append({"ok": False, "name": name, "barcode": barcode, "error": "数量为 0"})
            continue

        matched: list[tuple[str, int, str]] = []
        for key, ctx in ctxs.items():
            if targets and key not in targets:
                continue
            row, how = find_row(ctx["ws"], ctx["layout"], barcode, name, ctx["index"])
            if row:
                matched.append((key, row, how))

        if not matched:
            if allow_append and append_key in ctxs:
                ctx = ctxs[append_key]
                row = append_product_row(ctx["ws"], ctx["layout"], name, barcode)
                ctx["layout"] = detect_layout(ctx["ws"])
                ctx["index"] = build_index(ctx["ws"], ctx["layout"])
                matched = [(append_key, row, "追加到表尾")]
            else:
                results.append(
                    {
                        "ok": False,
                        "name": name,
                        "barcode": barcode,
                        "error": "两张销售表里都没有这个商品",
                        "can_append": bool(ctxs),
                    }
                )
                continue

        for key, row, how in matched:
            ctx = ctxs[key]
            ws, layout = ctx["ws"], ctx["layout"]
            col, created = ensure_date_col(ws, layout, dt.month, dt.day, kind)
            if created:
                ctx["layout"] = layout = detect_layout(ws)
            sign = -1 if (kind == "sales" and int(ctx["cfg"].get("qty_sign", -1)) < 0) else 1
            header = ws.cell(row=layout.header_row, column=col).value
            info = write_qty(ws, layout, row, col, qty * sign, str(header))
            ctx["dirty"] = True
            results.append(
                {
                    "ok": True,
                    "table": key,
                    "table_label": ctx["cfg"].get("label", key),
                    "sheet": ws.title,
                    "row": row,
                    "col": col,
                    "letter": get_column_letter(col),
                    "header": str(header),
                    "name": name,
                    "barcode": barcode,
                    "qty": qty,
                    "match": how,
                    "created_col": created,
                    "before": info["before"],
                    "after": info["after"],
                }
            )

    backups = []
    for key, ctx in ctxs.items():
        if not ctx["dirty"]:
            continue
        try:
            bak = save_with_backup(ctx["wb"], ctx["cfg"]["path"], do_backup=cfg["ui"].get("auto_backup", True))
            if bak:
                backups.append(bak)
        except Exception as e:  # noqa: BLE001
            errors.append(f"{ctx['cfg'].get('label', key)} 保存失败：{e}")

    return {"ok": any(r.get("ok") for r in results), "results": results, "errors": errors, "backups": backups}


def _commit_returns(payload: dict, dt: datetime) -> dict:
    cfg = load_config()
    items = []
    for it in payload.get("items") or []:
        items.append(
            {
                "barcode": it.get("barcode"),
                "name": it.get("name"),
                "qty": it.get("qty"),
                "price": it.get("price"),
                "reason": it.get("reason") or payload.get("reason"),
                "region": it.get("region") or payload.get("region"),
                "amount": it.get("amount"),
            }
        )
    try:
        res = returns.add_returns(items, (dt.month, dt.day), cfg["returns"])
        for it in items:
            database.remember_meta(it.get("barcode") or "", it.get("region"), it.get("reason"))
        return {
            "ok": True,
            "results": [
                {
                    "ok": True,
                    "name": it["name"],
                    "qty": it["qty"],
                    "amount": it.get("amount"),
                    "region": it.get("region"),
                    "reason": it.get("reason"),
                    "header": f"退货明细 {dt.month:02d}.{dt.day:02d}",
                }
                for it in items
            ],
            "file": res,
            "errors": [],
        }
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "results": [], "errors": [str(e)]}


@app.post("/api/entry")
def entry(payload: dict = Body(...)) -> dict:
    dt = _parse_date(payload.get("date"))
    mode = payload.get("mode", "sale")
    if mode == "return":
        return _commit_returns(payload, dt)
    return _commit_sales(payload, dt)


@app.post("/api/undo")
def undo(payload: dict = Body(...)) -> dict:
    cfg = load_config()
    ops = payload.get("ops") or []
    by_file: dict[str, list[dict]] = {}
    for op in ops:
        by_file.setdefault(op["path"], []).append(op)
    done = 0
    errors = []
    for path, file_ops in by_file.items():
        try:
            wb, _ = CACHE.get(path)
            for op in file_ops:
                ws = wb[op["sheet"]] if op.get("sheet") in wb.sheetnames else wb.worksheets[0]
                cell = ws.cell(row=int(op["row"]), column=int(op["col"]))
                before = op.get("before")
                cell.value = before if before not in ("",) else None
                done += 1
            save_with_backup(wb, path, do_backup=cfg["ui"].get("auto_backup", True))
        except Exception as e:  # noqa: BLE001
            errors.append(f"{Path(path).name}: {e}")
    return {"ok": not errors, "restored": done, "errors": errors}


@app.get("/api/config")
def get_config() -> dict:
    return load_config()


@app.post("/api/config")
def set_config(patch: dict = Body(...)) -> dict:
    return update_config(patch)


@app.post("/api/month-sheet")
def month_sheet(payload: dict = Body(...)) -> dict:
    cfg = load_config()
    key = payload.get("table")
    tcfg = cfg["tables"].get(key)
    if not tcfg:
        return JSONResponse(status_code=404, content={"ok": False, "error": "未知表格"})
    raw = str(tcfg.get("path") or "").strip()
    if not raw:
        return JSONResponse(status_code=400, content={"ok": False, "error": f"{tcfg.get('label', key)} 还没选择文件"})
    month = int(payload.get("month") or datetime.now().month)
    try:
        res = create_month_sheet(raw, tcfg["sheet_pattern"], month)
        return {"ok": True, **res}
    except Exception as e:  # noqa: BLE001
        return JSONResponse(status_code=400, content={"ok": False, "error": str(e)})


@app.post("/api/pick")
def pick_path(payload: dict = Body(default={})) -> dict:
    """弹出系统对话框让用户选文件/文件夹（工具在本机运行，所以由后端取真实路径）。"""
    from core.picker import PickerBusy, pick

    kind = "dir" if str(payload.get("kind") or "") == "dir" else "file"
    title = str(payload.get("title") or ("选择文件夹" if kind == "dir" else "选择文件"))
    start = str(payload.get("start") or "")
    try:
        chosen = pick(kind, title, start)
    except PickerBusy as e:
        return {"ok": False, "error": str(e)}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"打不开系统对话框：{e}"}
    if not chosen:
        return {"ok": True, "cancelled": True, "path": ""}
    return {"ok": True, "cancelled": False, "path": str(Path(chosen))}


@app.post("/api/reveal")
def reveal(payload: dict = Body(default={})) -> dict:
    kind = payload.get("kind")
    from core.config import BACKUP_DIR, DESKTOP

    if kind == "data":
        target = DATA_DIR
    elif kind == "backup":
        target = BACKUP_DIR
    elif kind == "desktop":
        out_dir = str(load_config()["returns"].get("output_dir") or "").strip()
        target = Path(out_dir) if out_dir else DESKTOP
    else:
        target = Path(payload.get("path") or "")
    if not str(target) or not Path(target).exists():
        return {"ok": False, "error": "路径不存在"}
    p = Path(target)
    try:
        os.startfile(str(p if p.is_dir() else p.parent))  # type: ignore[attr-defined]
        return {"ok": True}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": str(e)}


@app.get("/api/health")
def health() -> dict:
    return {"ok": True, "time": datetime.now().isoformat(timespec="seconds")}


def main() -> None:
    import socket
    import threading
    import webbrowser

    import uvicorn

    ensure_dirs()
    database.init_db()

    host = "127.0.0.1"
    port = int(os.environ.get("KEFU_PORT", "8765"))
    url = f"http://{host}:{port}"
    with socket.socket() as s:
        busy = s.connect_ex((host, port)) == 0
    if busy:
        print(f"已有实例在运行，直接打开页面：{url}")
        webbrowser.open(url)
        return

    print(f"服务已启动：{url}  （关闭本窗口即停止）")
    if not os.environ.get("KEFU_NO_BROWSER"):
        threading.Timer(1.2, lambda: webbrowser.open(url)).start()
    uvicorn.run(app, host=host, port=port, log_level="warning")


if __name__ == "__main__":
    main()
