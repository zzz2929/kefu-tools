"""HTTP 接口自检：状态、搜索、表内行、OCR、写入+撤销。"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import requests
from PIL import Image, ImageDraw, ImageFont

BASE = os.environ.get("KEFU_BASE") or f"http://127.0.0.1:{os.environ.get('KEFU_PORT', '8765')}"
TMP = Path.home() / "AppData/Local/Temp/kefu_ocr_test"
TMP.mkdir(parents=True, exist_ok=True)


def make_receipt() -> Path:
    font_path = r"C:\Windows\Fonts\msyh.ttc"
    font = ImageFont.truetype(font_path, 26)
    big = ImageFont.truetype(font_path, 30)
    img = Image.new("RGB", (640, 860), "white")
    d = ImageDraw.Draw(img)
    y = 30
    d.text((150, y), "尉来鲜生活 购物小票", font=big, fill="black")
    y += 60
    d.text((40, y), "单号：20261222008", font=font, fill="black")
    y += 45
    lines = [
        ("可口可乐330ml", "2.50"),
        ("康师傅红烧牛肉面", "4.50"),
        ("老街口散称瓜子", "15.20"),
        ("家家宜除薰衣草洗衣液1kg", "9.90"),
        ("鸡蛋糕", "8.30"),
        ("双汇火腿肠", "3.00"),
    ]
    for name, price in lines:
        d.text((40, y), name, font=font, fill="black")
        w = d.textlength(price, font=font)
        d.text((600 - w, y), price, font=font, fill="black")
        y += 46
    y += 10
    d.text((40, y), "合计：43.40", font=font, fill="black")
    y += 46
    d.text((40, y), "实收：50.00", font=font, fill="black")
    y += 46
    d.text((40, y), "找零：6.60", font=font, fill="black")
    out = TMP / "receipt.png"
    img.save(out)
    return out


def main() -> int:
    ok = 0
    bad = 0

    def check(label, cond, extra=""):
        nonlocal ok, bad
        if cond:
            ok += 1
            print(f"  [PASS] {label} {extra}")
        else:
            bad += 1
            print(f"  [FAIL] {label} {extra}")

    print("1) /api/state")
    st = requests.get(f"{BASE}/api/state").json()
    check("商品库数量", st["products"]["count"] > 60000, str(st["products"]["count"]))
    for t in st["tables"]:
        check(f"{t['label']} 表页", t["sheet_exists"], f"{t.get('sheet')}")
        check(f"{t['label']} 今日销量列", bool(t["today"].get("sales")), str(t["today"].get("sales")))
    import datetime as _dt
    _today = _dt.date.today()
    _expect = f"{_today.month}.{_today.day:02d}退货明细.xlsx"
    check("退货输出路径", st["returns"]["path"].endswith(_expect), st["returns"]["path"])

    print("\n2) /api/products")
    pr = requests.get(f"{BASE}/api/products", params={"q": "指甲", "limit": 5}).json()
    check("模糊搜索", len(pr["items"]) > 0, pr["items"][0]["name"] if pr["items"] else "")
    pr4 = requests.get(f"{BASE}/api/products", params={"q": "9214"}).json()
    check("后四位搜索带所属表", any(i.get("in_tables") for i in pr4["items"]), str(pr4["items"][0].get("in_tables")) if pr4["items"] else "")

    print("\n3) /api/table/other/rows")
    rows = requests.get(f"{BASE}/api/table/other/rows").json()
    check("表内商品行", len(rows.get("rows", [])) > 50, f"{len(rows.get('rows', []))} 行, 列={rows.get('header')}")

    print("\n4) /api/ocr")
    img = make_receipt()
    with img.open("rb") as f:
        r = requests.post(f"{BASE}/api/ocr", files={"file": ("receipt.png", f, "image/png")}, timeout=180)
    data = r.json()
    items = data.get("items", [])
    check("识别条目数", len(items) >= 5, f"{len(items)} 条")
    names = [i["name"] for i in items]
    check("识别到可口可乐", any("可乐" in n for n in names), str(names[:6]))
    check("价格解析", any(abs(float(i["price"]) - 4.5) < 0.01 for i in items), str([i["price"] for i in items]))
    check("过滤合计/找零", not any(("合计" in n or "找零" in n) for n in names), str(names))
    check("输出文本格式", data.get("text", "").splitlines()[0].endswith("！"), data.get("text", "").splitlines()[0] if data.get("text") else "")

    print("\n5) /api/entry 写入 + /api/undo 撤销（真实表格，写入后立即撤销）")
    payload = {
        "mode": "sale",
        "date": st["today"],
        "items": [{"barcode": "6974735491362", "name": "荣硕弯口指甲钳", "qty": 1}],
    }
    res = requests.post(f"{BASE}/api/entry", json=payload, timeout=120).json()
    good = [r for r in res.get("results", []) if r.get("ok")]
    check("写入成功", bool(good), json.dumps(good[:1], ensure_ascii=False)[:160])
    if good:
        g = good[0]
        check("写入列=今日销量列", g["header"].endswith("销量"), g["header"])
        rows2 = requests.get(f"{BASE}/api/table/other/rows").json()["rows"]
        cur = [x for x in rows2 if x["barcode"] == "6974735491362"]
        check("表内可见 -1", cur and cur[0]["today"] == -1, str(cur[0]["today"]) if cur else "")
        undo_ops = [{"path": t["path"], "sheet": g["sheet"], "row": g["row"], "col": g["col"], "before": g["before"]}
                    for t in st["tables"] if t["key"] == g["table"]]
        un = requests.post(f"{BASE}/api/undo", json={"ops": undo_ops}, timeout=120).json()
        check("撤销成功", un.get("ok"), str(un))
        rows3 = requests.get(f"{BASE}/api/table/other/rows").json()["rows"]
        cur3 = [x for x in rows3 if x["barcode"] == "6974735491362"]
        check("已恢复原值", cur3 and cur3[0]["today"] in (None, ""), str(cur3[0]["today"]) if cur3 else "")

    print("\n6) 未在表内的商品应报错")
    res2 = requests.post(
        f"{BASE}/api/entry",
        json={"mode": "sale", "date": st["today"], "items": [{"barcode": "0000000000000", "name": "不存在商品XYZ", "qty": 2}]},
        timeout=60,
    ).json()
    check("返回明确错误", any("没有这个商品" in (r.get("error") or "") for r in res2.get("results", [])),
          str([r.get("error") for r in res2.get("results", [])]))

    print(f"\n结果：通过 {ok} 项，失败 {bad} 项")
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
