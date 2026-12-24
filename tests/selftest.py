"""自检脚本：在临时副本上跑通 建库 / 定位 / 写入 / 退货 / 新建表页。

用法（项目根目录）：python tests\selftest.py（用哪个解释器都行，装好依赖即可）
不会改动桌面上的原始表格。
"""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import database, returns  # noqa: E402
from core.config import CONFIG_PATH, load_config, save_config  # noqa: E402
from core.excel_month import (  # noqa: E402
    CACHE,
    build_index,
    create_month_sheet,
    detect_layout,
    ensure_date_col,
    find_row,
    resolve_sheet,
    save_with_backup,
    write_qty,
)

_cfg = load_config()
FILES = {
    # 路径全部来自 data/config.json（设置页里选的），不在代码里写死
    "products": Path(_cfg["products"]["path"]),
    "other": Path(_cfg["tables"]["other"]["path"]),
    "cigarette": Path(_cfg["tables"]["cigarette"]["path"]),
    "returns": Path(_cfg["returns"]["template"]),
}

ok_count = 0
fail_count = 0


def check(label: str, cond: bool, extra: str = "") -> None:
    global ok_count, fail_count
    if cond:
        ok_count += 1
        print(f"  [PASS] {label} {extra}")
    else:
        fail_count += 1
        print(f"  [FAIL] {label} {extra}")


def main() -> int:
    for name, p in FILES.items():
        if not p.exists():
            print(f"缺少测试素材：{p}")
            return 2

    tmp = Path(tempfile.mkdtemp(prefix="kefu_test_"))
    copies = {}
    for name, p in FILES.items():
        dest = tmp / p.name
        shutil.copy2(p, dest)
        copies[name] = dest
    print(f"临时副本目录：{tmp}")

    original_cfg = CONFIG_PATH.read_text(encoding="utf-8") if CONFIG_PATH.exists() else None
    cfg = load_config()
    cfg["products"]["path"] = str(copies["products"])
    cfg["tables"]["other"]["path"] = str(copies["other"])
    cfg["tables"]["cigarette"]["path"] = str(copies["cigarette"])
    cfg["returns"]["template"] = str(copies["returns"])
    cfg["returns"]["output_dir"] = str(tmp)
    cfg["ui"]["auto_backup"] = False
    save_config(cfg)

    try:
        print("\n1) 商品建档")
        database.init_db()
        res = database.import_products()
        check("导入商品档案", res["imported"] > 60000, f"{res['imported']} 条")
        hits = database.search_products("指甲")
        check("按名称搜索", len(hits) > 0, f"{len(hits)} 条，例：{hits[0]['name'] if hits else '-'}")
        hits4 = database.search_products("9214")
        check("按条码后四位搜索", any(h["barcode"].endswith("9214") for h in hits4), f"{len(hits4)} 条")

        print("\n2) 月度表结构识别")
        wb, _ = CACHE.get(str(copies["other"]))
        ws = resolve_sheet(wb, cfg["tables"]["other"]["sheet_pattern"], 12)
        check("定位 12 月表页", ws is not None, ws.title if ws else "")
        layout = detect_layout(ws)
        check("表头行", layout.header_row == 1, f"row={layout.header_row}")
        check("名称列/条码列", layout.name_col == 2 and layout.barcode_col == 3, f"{layout.name_col}/{layout.barcode_col}")
        check("总行识别", layout.total_row == 98, f"row={layout.total_row}")
        has_sales = (12, 22) in layout.dates and "sales" in layout.dates[(12, 22)]
        check("找到 12.22 销量列", has_sales, str(layout.dates.get((12, 22))))
        check("剩余库存列", layout.remain_col is not None, f"col={layout.remain_col}")

        print("\n3) 写入销量（模拟 12.22 卖 3 个指甲钳）")
        row, how = find_row(ws, layout, "6974735491362", "荣硕弯口指甲钳")
        check("按条码定位商品行", row is not None, f"row={row} ({how})")
        col = layout.dates[(12, 22)]["sales"]
        before = ws.cell(row=row, column=col).value
        info = write_qty(ws, layout, row, col, -3, "12.22销量")
        check("写入 -3", info["after"] == -3, f"before={before} after={info['after']}")
        save_with_backup(wb, str(copies["other"]), do_backup=False)
        CACHE.invalidate(str(copies["other"]))

        from openpyxl import load_workbook

        wb2 = load_workbook(copies["other"])
        ws2 = wb2["12月 "]
        check("落盘校验", ws2.cell(row=row, column=col).value == -3, f"={ws2.cell(row=row, column=col).value}")
        check("剩余库存公式仍在", str(ws2.cell(row=row, column=layout.remain_col).value).startswith("=SUM("),
              str(ws2.cell(row=row, column=layout.remain_col).value))
        check("总计行公式仍在", str(ws2.cell(row=98, column=col).value).startswith("=SUM("),
              str(ws2.cell(row=98, column=col).value))
        wb2.close()

        print("\n4) 香烟表：入库 + 缺失日期列自动补列")
        wb, _ = CACHE.get(str(copies["cigarette"]))
        ws = resolve_sheet(wb, cfg["tables"]["cigarette"]["sheet_pattern"], 12)
        lay = detect_layout(ws)
        check("香烟 12 月表头行", lay.header_row == 1, f"row={lay.header_row}")
        row2, how2 = find_row(ws, lay, "6901028161800", "黄金叶（炫尚）")
        check("香烟按条码定位", row2 is not None, f"row={row2} ({how2})")
        col_new, created = ensure_date_col(ws, lay, 12, 22, "stock")
        check("12.22 缺入库列则自动补", created, f"col={col_new} created={created}")
        lay2 = detect_layout(ws)
        info2 = write_qty(ws, lay2, row2, col_new, 20, "12.22入库")
        check("写入入库 +20", info2["after"] == 20, f"after={info2['after']}")
        rem = ws.cell(row=row2, column=lay2.remain_col).value
        check("补列后剩余库存公式已修复", str(rem).startswith("=SUM("), str(rem))
        save_with_backup(wb, str(copies["cigarette"]), do_backup=False)
        CACHE.invalidate(str(copies["cigarette"]))

        print("\n5) 退货明细：按模板生成当天表")
        r1 = returns.add_returns(
            [{"name": "老街口散称瓜子", "qty": 0.554, "price": 27.44, "reason": "称错", "region": "食品区"}],
            (12, 22),
            load_config()["returns"],
        )
        check("创建 12.22 退货明细", Path(r1["path"]).exists(), r1["path"])
        r2 = returns.add_returns(
            [{"name": "鸡蛋糕", "qty": 0.522, "price": 15.9, "reason": "多扫", "region": "食品区"}],
            (12, 22),
            load_config()["returns"],
        )
        check("同日再追加一条", r2["rows"] == 2, f"rows={r2['rows']}")
        wb3 = load_workbook(r1["path"])
        ws3 = wb3[wb3.sheetnames[0]]
        amounts = [ws3.cell(row=r, column=6).value for r in range(3, 5)]
        total = ws3.cell(row=5, column=6).value
        check("金额按数量×单价", all(isinstance(a, (int, float)) for a in amounts), str(amounts))
        check("金额第三位直接舍去（0.554×27.44=15.20 / 0.522×15.9=8.29）",
              amounts == [15.2, 8.29], str(amounts))
        check("合计行公式", str(total).startswith("=SUM("), str(total))
        check("合并单元格保留", len(ws3.merged_cells.ranges) > 0, str([str(m) for m in ws3.merged_cells.ranges]))
        wb3.close()

        print("\n6) 复制上月表页生成 1 月表")
        res2 = create_month_sheet(str(copies["other"]), cfg["tables"]["other"]["sheet_pattern"], 1, do_backup=False)
        check("生成 1 月表页", res2["sheet"].strip() == "1月", str(res2))
        CACHE.invalidate(str(copies["other"]))
        wb4 = load_workbook(copies["other"])
        ws4 = wb4["1月"]
        headers = [ws4.cell(row=1, column=c).value for c in range(1, 10)]
        check("表头改成 1 月", any(str(h or "").startswith("1.1") for h in headers), str(headers))
        lay4 = detect_layout(ws4)
        carry = ws4.cell(row=2, column=lay4.stock_col).value if lay4.stock_col else None
        check("上期库存已结转", carry is not None, f"row2={carry}")
        wb4.close()

        print(f"\n结果：通过 {ok_count} 项，失败 {fail_count} 项")
        return 0 if fail_count == 0 else 1
    finally:
        if original_cfg is not None:
            CONFIG_PATH.write_text(original_cfg, encoding="utf-8")
        CACHE.invalidate(str(copies["other"]))
        CACHE.invalidate(str(copies["cigarette"]))
        print(f"（临时目录保留以便复查：{tmp}）")


if __name__ == "__main__":
    raise SystemExit(main())
