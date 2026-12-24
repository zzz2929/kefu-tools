"""第二轮改造自检：每日销售 tab 过滤、每日退货读写、每日活动海报识别。

用法：先启动服务（start.bat 或 python app.py），再执行
    python tests\round2_selftest.py
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import requests

BASE = os.environ.get("KEFU_BASE") or f"http://127.0.0.1:{os.environ.get('KEFU_PORT', '8765')}"
DESKTOP = Path.home() / "Desktop"
# 活动海报放桌面根目录或其下任意子文件夹都能找到；找不到就跳过该段测试
POSTERS = sorted(DESKTOP.glob("**/微信图片_2026122207*.jpg"))


def main() -> int:
    ok = bad = 0

    def check(label: str, cond, extra: str = "") -> None:
        nonlocal ok, bad
        if cond:
            ok += 1
            print(f"  [PASS] {label} {extra}")
        else:
            bad += 1
            print(f"  [FAIL] {label} {extra}")

    print("1) /api/state 新增字段")
    st = requests.get(f"{BASE}/api/state", timeout=30).json()
    check("活动输出模板", st.get("activity", {}).get("template") == "{name} {price}{unit}",
          str(st.get("activity")))
    check("退货文件路径", st["returns"]["path"].endswith("退货明细.xlsx"), st["returns"]["path"])

    print("\n2) /api/products 按表过滤（tab 切换的后端）")
    other = requests.get(f"{BASE}/api/products", params={"q": "钥匙扣", "table": "other", "limit": 20}, timeout=60).json()
    cig = requests.get(f"{BASE}/api/products", params={"q": "黄金叶", "table": "cigarette", "limit": 20}, timeout=60).json()
    check("其他物品 tab 命中本表商品", len(other["items"]) > 0, f"{len(other['items'])} 条")
    check("香烟 tab 命中本表商品", len(cig["items"]) > 0, f"{len(cig['items'])} 条")
    check("香烟 tab 结果都标了所属表", all("cigarette" in it["in_tables"] for it in cig["items"]),
          str(cig["items"][0]["in_tables"]) if cig["items"] else "")
    check("不属于本表的商品进 extra", all("cigarette" not in (it.get("in_tables") or []) for it in cig["extra"]),
          f"{len(cig['extra'])} 条")

    print("\n3) /api/returns/list")
    rl = requests.get(f"{BASE}/api/returns/list", timeout=30).json()
    check("返回当天退货文件信息", rl.get("ok") and "path" in rl, rl.get("path", ""))
    check("条目是列表", isinstance(rl.get("items"), list), f"{len(rl.get('items') or [])} 条")

    print("\n4) /api/activity 海报识别")
    posters = [p for p in POSTERS if p.exists()]
    if not posters:
        print("  [SKIP] 桌面没有活动海报，跳过识别测试")
    else:
        files = [("files", (p.name, p.open("rb"), "image/jpeg")) for p in posters]
        try:
            data = requests.post(f"{BASE}/api/activity", files=files, timeout=600).json()
        finally:
            for _, (_, fh, _) in files:
                fh.close()
        items = data.get("items", [])
        check("识别出条目", len(items) >= 20, f"{len(items)} 条")
        check("名称基本齐全", sum(1 for i in items if i["name"]) >= len(items) * 0.8,
              f"{sum(1 for i in items if i['name'])}/{len(items)}")
        check("价格全是两位小数", all("." in i["price"] for i in items), str([i["price"] for i in items[:6]]))
        check("单位基本识别", sum(1 for i in items if i["unit"]) >= len(items) * 0.8,
              f"{sum(1 for i in items if i['unit'])}/{len(items)}")
        check("输出文本不为空", bool(data.get("text", "").strip()), data.get("text", "").splitlines()[0])
        check("待核对条数有返回", isinstance(data.get("need_check"), int), f"{data.get('need_check')} 条")
        known = {"6.98", "0.68", "3.98", "5.98", "4.58", "23.80", "29.90", "19.90", "5.90", "9.90",
                 "7.90", "5.58", "6.80", "41.80", "0.18", "0.38", "6.90", "3.90", "4.90"}
        hits = sum(1 for i in items if i["price"] in known)
        check("已知价格命中率 ≥70%", hits >= len(items) * 0.7, f"{hits}/{len(items)}")

    print(f"\n结果：通过 {ok} 项，失败 {bad} 项")
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
