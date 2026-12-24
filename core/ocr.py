"""离线 OCR：识别小票/价签图片，抽取“商品名称 + 价格”。"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

PRICE_AT_END = re.compile(
    r"(?:[¥￥]\s*)?(\d{1,6}(?:[.,]\d{1,2})?)\s*(?:元|块)?\s*$"
)
PURE_PRICE = re.compile(r"^[¥￥]?\s*(\d{1,6}(?:[.,]\d{1,2})?)\s*(?:元|块)?$")
NOISE_CHARS = re.compile(r"[^\w\u4e00-\u9fff（）()·\-+*/.,%]")
UNIT_WORDS = ("单价", "小计", "金额", "合计", "数量")

_engine = None

OCR_MISSING_MSG = (
    "没有可用的 OCR 组件（rapidocr-onnxruntime / onnxruntime）。"
    "其它功能不受影响；要识别图片，请用 Python 3.10–3.12 建环境后重新运行 start.bat，"
    "或执行  pip install -r requirements-ocr.txt"
)


def get_engine():
    global _engine
    if _engine is None:
        try:
            from rapidocr_onnxruntime import RapidOCR
        except Exception as exc:  # noqa: BLE001
            raise RuntimeError(OCR_MISSING_MSG) from exc

        _engine = RapidOCR()
    return _engine


def _cluster_lines(boxes: list[tuple[list, str, float]]) -> list[str]:
    """按纵坐标把文字块拼成行。"""
    if not boxes:
        return []
    items = []
    for box, text, score in boxes:
        xs = [p[0] for p in box]
        ys = [p[1] for p in box]
        items.append(
            {
                "x0": min(xs),
                "x1": max(xs),
                "y": sum(ys) / len(ys),
                "h": max(ys) - min(ys),
                "text": str(text).strip(),
                "score": score,
            }
        )
    heights = sorted(i["h"] for i in items)
    med_h = heights[len(heights) // 2] or 10
    items.sort(key=lambda i: (i["y"], i["x0"]))

    lines: list[list[dict]] = []
    current: list[dict] = []
    anchor = None
    for it in items:
        if anchor is None or abs(it["y"] - anchor) <= med_h * 0.65:
            current.append(it)
            anchor = it["y"] if anchor is None else (anchor * len(current) + it["y"]) / (len(current) + 1)
        else:
            lines.append(current)
            current = [it]
            anchor = it["y"]
    if current:
        lines.append(current)

    out = []
    for line in lines:
        line.sort(key=lambda i: i["x0"])
        parts: list[str] = []
        prev_x1 = None
        for it in line:
            gap = (it["x0"] - prev_x1) if prev_x1 is not None else 0
            if parts and gap > med_h * 0.8:
                parts.append("  ")
            parts.append(it["text"])
            prev_x1 = it["x1"]
        text = "".join(parts).strip()
        if text:
            out.append(text)
    return out


def _clean_name(text: str) -> str:
    t = NOISE_CHARS.sub(" ", text)
    t = re.sub(r"\s+", " ", t).strip(" :：-·*|")
    for unit in ("单价", "小计", "金额"):
        t = t.replace(unit, "")
    return t.strip()


def _fmt_price(p: float) -> str:
    if float(p).is_integer():
        return str(int(p))
    return f"{p:.2f}".rstrip("0").rstrip(".")


def _starts_with_noise(text: str, keywords: list[str]) -> bool:
    t = text.lstrip("：:·-—*|#").strip()
    return any(t.startswith(k) for k in keywords if k)


def parse_lines(lines: list[str], drop_keywords: list[str] | None = None) -> list[dict]:
    drop = list(drop_keywords or [])
    entries: list[dict] = []
    pending_name: str | None = None

    for raw in lines:
        text = raw.strip()
        if not text:
            continue
        squashed = re.sub(r"\s+", "", text)
        if _starts_with_noise(squashed, drop):
            continue
        if any(k in squashed for k in drop) and not PRICE_AT_END.search(squashed):
            continue

        pure = PURE_PRICE.match(squashed)
        if pure:
            price = float(pure.group(1).replace(",", "."))
            if pending_name:
                entries.append({"name": pending_name, "price": price, "raw": text})
                pending_name = None
            elif entries:
                entries[-1]["price"] = price
            continue

        m = PRICE_AT_END.search(squashed)
        if m:
            price_str = m.group(1).replace(",", ".")
            name_part = squashed[: m.start()]
            price = float(price_str)
            name = _clean_name(name_part)
            if name:
                entries.append({"name": name, "price": price, "raw": text})
                pending_name = None
                continue
        name = _clean_name(squashed)
        if len(name) >= 2 and not re.fullmatch(r"[\d.,]+", name):
            pending_name = name
    return entries


def recognize_image(image_path: str | Path, drop_keywords: list[str] | None = None) -> dict:
    engine = get_engine()
    result, _ = engine(str(image_path))
    boxes = result or []
    lines = _cluster_lines([(b, t, s) for b, t, s in boxes])
    entries = parse_lines(lines, drop_keywords)
    return {"lines": lines, "items": entries}


def format_items(items: list[dict], template: str = "{name} {price}！") -> str:
    out = []
    for it in items:
        price = _fmt_price(float(it["price"])) if it.get("price") is not None else ""
        out.append(template.format(name=it.get("name", ""), price=price))
    return "\n".join(out)
