"""A/B 对比：同一张海报，用当前环境里的 OCR 引擎跑一次，打印结果。

用法（两个环境各跑一次，再 diff）：
    .venv\\Scripts\\python.exe tests\\ocr_ab.py data\\uploads\\activity_xxx.jpg old.json
    D:\\...\\_kefu-venv-ocr3\\Scripts\\python.exe tests\\ocr_ab.py data\\uploads\\activity_xxx.jpg new.json
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import ocr_engine  # noqa: E402
from core.activity import format_activity, recognize_activity  # noqa: E402


def main() -> None:
    img = sys.argv[1] if len(sys.argv) > 1 else str(ROOT / "data" / "uploads" / "activity_1798032547583_0.jpg")
    out_path = sys.argv[2] if len(sys.argv) > 2 else ""

    started = time.time()
    res = recognize_activity(img)
    elapse = round(time.time() - started, 2)

    items = [
        {"name": it.get("name", ""), "price": it.get("price", ""), "unit": it.get("unit", ""), "ok": it.get("ok")}
        for it in res.get("items", [])
    ]
    payload = {
        "backend": ocr_engine.describe(),
        "elapse_sec": elapse,
        "count": len(items),
        "check_count": res.get("check_count"),
        "text": format_activity(res.get("items", []), "{name}{price}{unit}！"),
        "items": items,
    }
    if out_path:
        Path(out_path).write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(payload, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
