"""活动海报识别的回归检查。

用法：
    .venv\\Scripts\\python.exe tests\\activity_smoke.py                 # 跑仓库里那张基准海报
    .venv\\Scripts\\python.exe tests\\activity_smoke.py 图片1 图片2 ...   # 跑任意海报（只打印结果）

基准海报（黄底价签老版）断言 14 条的价格与单位；换成别的模板时只打印，
重点看：条数对不对、名称有没有串行、单位有没有丢。
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.activity import format_activity, recognize_activity  # noqa: E402

BASELINE = ROOT / "data" / "uploads" / "activity_1798032547583_0.jpg"

# 老版海报的人工核对结果：(名称关键词, 价格, 单位)
EXPECT = [
    ("车厘子", "88", "元/件"),
    ("土豆", "0.88", "元/斤"),
    ("水果玉米", "", ""),
    ("莲菜", "1.98", "元/斤"),
    ("蓝莓", "9.9", "元/2盒"),
    ("苹果", "1.98", "元/斤"),
    ("柑", "1.98", "元/斤"),
    ("后腿肉", "7.9", "元/斤"),
    ("五花肉", "9.9", "元/斤"),
    ("三黄鸡", "5.58", "元/斤"),
    ("肉馅", "5.9", "元/斤"),
    ("猪头肉", "9.9", "元/斤"),
    ("猪肝", "6.8", "元/斤"),
    ("牛肉", "41.8", "元/斤"),
]


def check_baseline(items: list[dict]) -> int:
    bad = 0
    if len(items) != len(EXPECT):
        print(f"  ✗ 条数 {len(items)}，应为 {len(EXPECT)}")
        bad += 1
    for i, (key, price, unit) in enumerate(EXPECT):
        if i >= len(items):
            print(f"  ✗ 缺第 {i + 1} 条（应含 {key}）")
            bad += 1
            continue
        it = items[i]
        name, p, u = it.get("name") or "", it.get("price") or "", it.get("unit") or ""
        if key not in name or p != price or u != unit:
            print(f"  ✗ 第 {i + 1} 条 期望 {key}/{price}/{unit}，实际 {name}/{p}/{u}")
            bad += 1
    return bad


def main(argv: list[str]) -> int:
    images = [Path(a) for a in argv] or ([BASELINE] if BASELINE.exists() else [])
    if not images:
        print("没有可检查的海报（data/uploads 里那张基准图不在）")
        return 0
    bad = 0
    for img in images:
        if not img.exists():
            print(f"跳过（不存在）：{img}")
            continue
        print(f"\n=== {img.name} ===")
        res = recognize_activity(img)
        items = res["items"]
        print(f"模式 {res['mode']} · {res['count']} 条 · 有名字 {res['named']} 条")
        for it in items:
            flag = "" if it.get("ok") else "  ← 待核对"
            print(f"  {it.get('name') or '(无名)'} | {it.get('price')} | {it.get('unit')} | {it.get('source')}{flag}")
        print("--- 文案 ---")
        print(format_activity(items))
        if img == BASELINE:
            n = check_baseline(items)
            bad += n
            print("基准海报：通过" if not n else f"基准海报：{n} 处不符")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
