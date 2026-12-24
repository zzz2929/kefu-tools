"""活动海报识别：把「促销价签」海报解析成 商品名称 + 价格 + 单位。

海报特点是规整卡片网格：每张卡片自上而下是
    商品名称  →  「促销价 / 超值推荐」标签  →  黄底大字价格  →  单位（元/斤、元/袋…）

因此不按整图读文本行（像素太密，价格会被切碎），而是：
    1) 整图 OCR 一次，拿到所有文字块（用于取商品名称、生成原始文本）；
    2) 用 HSV 找出黄色价签块，逐个裁下来放大 3～4 倍再识别 —— 价格准确率显著提高；
    3) 价格碎片按 x 排序拼接，按两位小数规则补齐小数点和前导 0；
    4) 每个价签向上找最近的商品名称文字块，取最贴近的「元/…」作为单位。
识别结果一律可在界面上改，不能识别的价格会标「待核对」。
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

try:  # 海报识别依赖 opencv / numpy，缺了也不该拖垮整个应用
    import cv2
    import numpy as np

    HAVE_CV = True
except Exception:  # noqa: BLE001
    cv2 = None
    np = None
    HAVE_CV = False

from . import ocr_engine

OCR_MISSING_MSG = ocr_engine.MISSING_MSG

NUM_ONLY = re.compile(r"^[0-9.]+$")
MONEY_STRICT = re.compile(r"^\d{1,3}\.\d{2}$")
CJK = re.compile(r"[\u4e00-\u9fff]")

# 海报上不是商品名的文字（标题、页脚、促销说明、卖点小字）
NOISE_NAMES = {
    "尉来鲜生活", "活动", "活动时间", "营业时间", "扫码关注", "暖冬欢聚", "至特惠", "特惠",
    "健康特惠集", "鲜肉熟食特惠", "蔬菜水果", "水果蔬菜", "促销价", "超值推荐", "超值",
    "官方", "正品", "双温双控", "安全防水", "单双人", "遥控", "系列", "全场", "限时",
    "新鲜", "现卤", "散称", "特价", "热卖", "推荐", "详情", "咨询",
    # 价签上方的促销横幅：不是商品名，认到它说明这张卡的名字没读出来
    "超低价", "超低", "低价", "惊爆价", "惊爆", "抢购", "秒杀", "爆款", "新品", "上市",
    "特惠价", "超值价", "今日特价", "促销", "大促销", "限时特惠", "特惠价", "冰点价",
}
NOISE_PARTS = ("活动时间", "营业时间", "扫码", "生活", "特惠", "促销", "推荐", "元/", "元／", "元斤", "超低价")

# 单位类文字（元/斤、元/袋…）不能当商品名，也不参与合并
UNIT_LIKE = re.compile(r"^(?:元|完)?\s*[/／]?\s*(?:斤|袋|个|套|桶|提|件|台|包|折|捆|把|盒|瓶|支|只|双|卷|颗|枚|张|公斤|kg)$")
CLOCK_LIKE = re.compile(r"\d\s*[:：]\s*\d")


def _unit_like(text: str) -> bool:
    t = re.sub(r"\s+", "", text)
    return bool(UNIT_LIKE.match(t)) or ("元" in t and len(t) <= 5) or bool(CLOCK_LIKE.search(t))

# 价格裁剪：padding 比例 + 放大倍数（两档互补，取更像价格的那个）
PASSES = ((0.20, 3.2), (0.27, 4.2))

_engine = None


def get_engine():
    """大图检测：det_limit_side_len 放大后小字与价格更完整。"""
    global _engine
    if _engine is None:
        if not ocr_engine.available():
            raise RuntimeError(OCR_MISSING_MSG)
        _engine = ocr_engine.Engine(
            det_limit_side_len=1600,
            det_limit_type="max",
            text_score=0.35,
            det_box_thresh=0.35,
        )
    return _engine


# ---------------------------------------------------------------- 基础工具
def _read_image(path: str | Path) -> np.ndarray:
    data = np.fromfile(str(path), dtype=np.uint8)
    img = cv2.imdecode(data, cv2.IMREAD_COLOR)
    if img is None:
        raise ValueError(f"图片读取失败：{path}")
    return img


def _ocr_boxes(mat: np.ndarray, scale: float = 1.0) -> list[dict]:
    if scale != 1.0:
        mat = cv2.resize(mat, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    rows = get_engine()(cv2.cvtColor(mat, cv2.COLOR_BGR2RGB))
    out = []
    for row in rows:
        box, text, score = row["box"], row["text"], row["score"]
        if not box:
            continue
        xs = [p[0] for p in box]
        ys = [p[1] for p in box]
        out.append(
            {
                "text": str(text).strip(),
                "x0": min(xs) / scale,
                "x1": max(xs) / scale,
                "y0": min(ys) / scale,
                "y1": max(ys) / scale,
                "h": (max(ys) - min(ys)) / scale,
                "score": float(score),
            }
        )
    return out


def _cluster_lines(boxes: list[dict]) -> list[str]:
    if not boxes:
        return []
    heights = sorted(b["h"] for b in boxes) or [10]
    med_h = heights[len(heights) // 2] or 10
    items = sorted(boxes, key=lambda b: ((b["y0"] + b["y1"]) / 2, b["x0"]))
    lines: list[list[dict]] = []
    current: list[dict] = []
    anchor = None
    for it in items:
        cy = (it["y0"] + it["y1"]) / 2
        if anchor is None or abs(cy - anchor) <= med_h * 0.6:
            current.append(it)
            anchor = cy if anchor is None else (anchor * len(current) + cy) / (len(current) + 1)
        else:
            lines.append(current)
            current = [it]
            anchor = cy
    if current:
        lines.append(current)
    out = []
    for line in lines:
        line.sort(key=lambda b: b["x0"])
        parts = []
        prev_x1 = None
        for it in line:
            if parts and prev_x1 is not None and it["x0"] - prev_x1 > med_h * 0.8:
                parts.append("  ")
            parts.append(it["text"])
            prev_x1 = it["x1"]
        text = "".join(parts).strip()
        if text:
            out.append(text)
    return out


# ---------------------------------------------------------------- 黄底价签
def _yellow_tags(img: np.ndarray) -> list[tuple[int, int, int, int]]:
    h, w = img.shape[:2]
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    mask = cv2.inRange(hsv, (20, 120, 180), (35, 255, 255))
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
    n, _labels, stats, _cents = cv2.connectedComponentsWithStats(mask, 8)
    tags = []
    for i in range(1, n):
        x, y, ww, hh, area = stats[i]
        if not (0.07 * w < ww < 0.4 * w):
            continue
        if not (0.025 * h < hh < 0.17 * h):
            continue
        if area < 3500:
            continue
        tags.append((int(x), int(y), int(ww), int(hh)))
    return tags


def _crop(img: np.ndarray, tag: tuple[int, int, int, int], pad_ratio: float) -> np.ndarray:
    x, y, ww, hh = tag
    px, py = int(ww * pad_ratio), int(hh * pad_ratio * 0.8)
    h, w = img.shape[:2]
    return img[max(0, y - py):min(h, y + hh + py), max(0, x - px):min(w, x + ww + px)]


def _price_score(raw: str) -> int:
    s = raw.strip(".")
    if not s:
        return 0
    if MONEY_STRICT.match(s):
        return 5 if len(s.split(".")[0]) == 2 else 4
    if re.fullmatch(r"\d{3,4}", s):
        return 3
    if re.fullmatch(r"\d\.\d{1,2}", s):
        return 2
    if re.fullmatch(r"\d{1,2}", s):
        return 1
    return 0


def _normalize_price(raw: str) -> tuple[str, bool]:
    """把 OCR 出来的数字串整成两位小数的价格，第二个返回值表示是否需要人工核对。"""
    s = raw.strip().strip(".")
    if not s:
        return "", False
    if s.count(".") > 1:
        first = s.find(".")
        s = s[: first + 1] + s[first + 1:].replace(".", "")
    if "." in s:
        intp, dec = s.split(".", 1)
        dec = dec[:2]
        if not dec:
            return intp or "", False
        return f"{intp or '0'}.{dec}", len(dec) == 2
    if len(s) >= 4:
        s2 = s[:2] + "." + s[2:4]
        return s2, True
    if len(s) == 3:
        return s[0] + "." + s[1:], True
    if len(s) == 2:
        return "0." + s, True
    return s, True


def _normalize_unit(text: str) -> str:
    t = text.replace("／", "/").replace(" ", "").strip()
    if "完" in t and "元" not in t:
        t = t.replace("完", "元")
    # 价签上的价格数字常被一起读进单位里（"88元"、"10.00元/8根"），先掐掉重复的数字
    t = re.sub(r"^\d{1,5}(?:\.\d{1,2})?(?=元|/|$)", "", t)
    t = t.lstrip("/")
    if t.startswith("元") and len(t) == 3 and "/" not in t:
        t = "元/" + t[1:]
    if t == "元":
        return "元"
    return t


def _trim_price(price: str) -> str:
    """88.00 → 88、9.90 → 9.9、0.90 → 0.9：输出用自然数字，好读也好发。"""
    s = str(price or "").strip()
    if not s:
        return ""
    if "." not in s:
        return s
    s = s.rstrip("0").rstrip(".")
    return s or "0"


def _dedupe_price_in_name(name: str, price: str, unit: str) -> tuple[str, str]:
    """名称里已经写了价格（如「水果玉米10元8根」）时，别再单独输出一遍价格和单位。"""
    if not name or "元" not in name:
        return price, unit
    digits = re.sub(r"\D", "", str(price or ""))
    if not digits:
        return price, unit
    base = digits.lstrip("0") or "0"
    if digits not in name and base not in name:
        return price, unit
    # 单位里的数量（"元/8根" 的 "8根"）也出现在名称里，一并去掉
    unit_tail = re.sub(r"^(?:元)?[/／]?", "", str(unit or ""))
    if unit_tail and unit_tail not in name:
        return "", unit
    return "", ""


def _join_fragments(frags: list[tuple[float, str]]) -> str:
    """把同一行按 x 排序的文字碎片拼成一个数字串，顺手修正 OCR 常错的间隔符。"""
    text = "".join(t for _, t in sorted(frags))
    text = text.replace(" ", "")
    for bad in ("-", "·", "~", "：", ":", "，", ","):
        text = text.replace(bad, ".")
    return text.strip(".")


def _band_fragments(boxes: list[dict], tag: tuple[int, int, int, int]) -> tuple[str, int]:
    """整图识别里落在这块价签范围内的数字碎片（与大图裁剪结果互补）。"""
    x, y, ww, hh = tag
    left, right = x - 0.25 * ww, x + 1.0 * ww
    frags = []
    for b in boxes:
        cy = (b["y0"] + b["y1"]) / 2
        if not (y - hh * 0.1 <= cy <= y + hh * 1.1):
            continue
        if not (left <= (b["x0"] + b["x1"]) / 2 <= right):
            continue
        t = b["text"].replace(" ", "")
        if not re.fullmatch(r"[0-9.,\-·~：:]{1,6}", t):
            continue
        frags.append((b["x0"], t))
    return _join_fragments(frags), len(frags)


def _dup_leading_digit(short: str, longer: str) -> bool:
    """细看一遍时把斜体数字的笔画多认了一遍：整图读到 7.90，放大后读成 77.90。"""
    return (
        len(longer) == len(short) + 1
        and longer[1:] == short
        and longer[0] == short[0]
        and short[:1].isdigit()
    )


def _read_tag(img: np.ndarray, tag: tuple[int, int, int, int], boxes: list[dict]) -> dict | None:
    """裁一块价签放大识别，再和整图碎片合并，取最像「两位小数价格」的那个。"""
    candidates: list[tuple[str, int]] = []  # (原始串, 加减分)
    unit = ""
    label = ""
    crop_best = 0
    for pad_ratio, scale in PASSES:
        crop = _crop(img, tag, pad_ratio)
        if crop.size == 0:
            continue
        items = _ocr_boxes(crop, scale=scale)
        nums = [(b["x0"], b["text"].replace(" ", "")) for b in items
                if NUM_ONLY.match(b["text"].replace(" ", "")) and len(b["text"]) <= 6]
        raw = _join_fragments(nums)
        if raw:
            crop_best = max(crop_best, _price_score(raw))
            candidates.append((raw, 0))
        for b in items:
            if "元" in b["text"] or re.match(r"^[完元]\s*[/／]", b["text"]):
                unit = unit or _normalize_unit(b["text"])
            if "促销" in b["text"] or "超值" in b["text"]:
                label = label or b["text"]

    band, frag_count = _band_fragments(boxes, tag)
    if band:
        # 整图碎片更粗，只在裁剪结果不像价格时采用；碎片过多说明串到邻格了
        penalty = 0 if crop_best <= 2 else 1
        if frag_count > 2:
            penalty += 1
        # 裁剪结果只是在整图结果前多重复了一位（7.90 -> 77.90），说明是斜体笔画被重复识别，
        # 这种情况反过来信整图那一遍
        for i, (raw, p) in enumerate(candidates):
            if raw and _dup_leading_digit(band, raw):
                candidates[i] = (raw, p + 2)
                penalty = 0
        candidates.append((band, penalty))

    best = None
    for raw, penalty in candidates:
        price, ok = _normalize_price(raw)
        score = _price_score(raw) - penalty
        if best is None or score > best["score"]:
            best = {"raw": raw, "price": price, "ok": ok, "score": score}
    if best is None:
        return None
    best["ok"] = best["ok"] and best["score"] >= 3
    best.update({"unit": unit, "label": label})
    return best


# ---------------------------------------------------------------- 名称关联
def _merge_line_boxes(boxes: list[dict]) -> list[dict]:
    """同一行被切碎的文字（如「电热」+「毯」）先合并，避免商品名残缺。"""
    items = [b for b in boxes if b["text"].strip()]
    if not items:
        return []
    heights = sorted(b["h"] for b in items)
    med_h = heights[len(heights) // 2] or 10

    # 先按行分组
    items.sort(key=lambda b: ((b["y0"] + b["y1"]) / 2, b["x0"]))
    lines: list[list[dict]] = []
    for b in items:
        cy = (b["y0"] + b["y1"]) / 2
        if lines and abs(cy - (lines[-1][0]["y0"] + lines[-1][0]["y1"]) / 2) <= med_h * 0.45:
            lines[-1].append(b)
        else:
            lines.append([b])

    out: list[dict] = []
    for line in lines:
        line.sort(key=lambda b: b["x0"])
        merged: list[dict] = []
        for b in line:
            if merged:
                last = merged[-1]
                gap = b["x0"] - last["x1"]
                if (
                    0 - min(last["h"], b["h"]) * 0.6 <= gap < max(12.0, min(last["h"], b["h"]) * 1.6)
                    and (len(last["text"]) == 1 or len(b["text"]) == 1)
                    and CJK.search(b["text"])
                    and CJK.search(last["text"])
                    and not _unit_like(b["text"])
                    and not _unit_like(last["text"])
                ):
                    last["text"] = last["text"] + b["text"]
                    last["x1"] = max(last["x1"], b["x1"])
                    last["y0"] = min(last["y0"], b["y0"])
                    last["y1"] = max(last["y1"], b["y1"])
                    last["h"] = max(last["h"], b["h"])
                    continue
            merged.append(dict(b))
        out.extend(merged)
    return out


def _name_candidates(boxes: list[dict]) -> list[dict]:
    out = []
    for b in _merge_line_boxes(boxes):
        t = b["text"].strip()
        if not CJK.search(t):
            continue
        flat = re.sub(r"\s+", "", t)
        if flat in NOISE_NAMES or len(flat) < 2:
            continue
        if any(p in flat for p in NOISE_PARTS):
            continue
        if _unit_like(flat):
            continue
        if re.fullmatch(r"[\d.,]+", flat):
            continue
        out.append({**b, "text": flat})
    return out


def _pick_name(names: list[dict], tag: tuple[int, int, int, int]) -> dict | None:
    x, y, ww, hh = tag
    # 第一轮：只看离价签最近的那一排名称（卡片内名称到价签的间距是固定的）
    nearby: list[tuple[float, dict]] = []
    for b in names:
        if b["y1"] < y - hh * 3.2 or b["y1"] > y + hh * 0.35:
            continue
        nearby.append((y - b["y1"], b))
    if not nearby:
        return None
    d_min = min(d for d, _ in nearby)

    def _best(limit: float | None) -> dict | None:
        best: tuple[tuple[float, float], dict] | None = None
        for dist, b in nearby:
            if limit is not None and dist > limit:
                continue
            overlap = min(b["x1"], x + ww) - max(b["x0"], x)
            ratio = overlap / max(1.0, min(b["x1"] - b["x0"], ww))
            cx_gap = abs((b["x0"] + b["x1"]) / 2 - (x + ww / 2))
            if ratio >= 0.12:
                score = (2.0 + ratio, -dist)
            elif cx_gap <= ww * 1.25:
                score = (1.0 - cx_gap / (ww * 1.6), -dist)
            else:
                continue
            if best is None or score > best[0]:
                best = (score, b)
        return best[1] if best else None

    # 先按「最近一排」找，找不到再放开到整个卡片高度
    return _best(d_min + max(hh * 0.65, d_min * 0.6)) or _best(None)


# ---------------------------------------------------------------- 兜底解析
def _fallback_items(boxes: list[dict]) -> list[dict]:
    """没有黄底价签时（普通价签/小票式海报），按「数字块 + 上方最近名称」配对。"""
    names = _name_candidates(boxes)
    items = []
    for b in boxes:
        t = b["text"].replace(" ", "")
        m = re.fullmatch(r"(\d{1,3})[.,](\d{2})", t)
        if not m:
            continue
        price = f"{m.group(1)}.{m.group(2)}"
        cx = (b["x0"] + b["x1"]) / 2
        cand = None
        for n in names:
            if n["y1"] > b["y0"] + b["h"] * 0.3:
                continue
            if b["y0"] - n["y1"] > b["h"] * 6:
                continue
            if min(n["x1"], b["x1"]) - max(n["x0"], b["x0"]) <= 0:
                continue
            if cand is None or n["y1"] > cand["y1"]:
                cand = n
        items.append(
            {
                "name": cand["text"] if cand else "",
                "price": price,
                "unit": "",
                "ok": bool(cand),
                "source": "兜底",
                "box": b,
            }
        )
    return items


# ---------------------------------------------------------------- 主入口
def recognize_activity(image_path: str | Path) -> dict:
    if not HAVE_CV:
        raise RuntimeError(
            "缺少 opencv / numpy，海报识别用不了（其它页面不受影响）。"
            "重新运行 start.bat 会尝试补装；或手动执行  pip install -r requirements-ocr.txt"
        )
    img = _read_image(image_path)
    boxes = _ocr_boxes(img)
    lines = _cluster_lines(boxes)
    names = _name_candidates(boxes)
    tags = _yellow_tags(img)

    items: list[dict] = []
    if len(tags) >= 3:
        tags.sort(key=lambda t: (t[1], t[0]))
        heights = sorted(t[3] for t in tags)
        med_h = heights[len(heights) // 2]
        # 按行归组，行内按 x 排序，保证输出顺序与海报一致
        rows: list[list[tuple[int, int, int, int]]] = []
        for tag in tags:
            if rows:
                row_y = sum(t[1] for t in rows[-1]) / len(rows[-1])
                if abs(tag[1] - row_y) <= max(20, med_h * 0.85):
                    rows[-1].append(tag)
                    continue
            rows.append([tag])
        for row in rows:
            row.sort(key=lambda t: t[0])
            for tag in row:
                res = _read_tag(img, tag, boxes)
                if not res or not res["price"]:
                    continue
                name_box = _pick_name(names, tag)
                name = name_box["text"] if name_box else ""
                items.append(
                    {
                        "name": name,
                        "price": res["price"],
                        "unit": res["unit"],
                        "label": res["label"],
                        "ok": bool(name) and res["ok"] and res["score"] >= 3,
                        "raw": res["raw"],
                        "box": (tag[0], tag[1]),
                    }
                )
    else:
        items = _fallback_items(boxes)

    for it in items:
        it.pop("box", None)
        it["price"] = _trim_price(it.get("price", ""))
        it["unit"] = (it.get("unit") or "").strip()
        p, u = _dedupe_price_in_name(it.get("name") or "", it["price"], it["unit"])
        if (p, u) != (it["price"], it["unit"]):
            it["price"], it["unit"] = p, u
            it["deduped"] = True
        if not it.get("name"):
            it["ok"] = False  # 只认到价签没认到名字，必须人工补
    found = sum(1 for it in items if it["name"])
    return {
        "items": items,
        "lines": lines,
        "count": len(items),
        "named": found,
        "mode": "价签网格" if len(tags) >= 3 else "通用文本",
        "size": {"w": int(img.shape[1]), "h": int(img.shape[0])},
    }


def format_activity(items: list[dict], template: str = "{name}{price}{unit}！") -> str:
    out = []
    for it in items:
        if not str(it.get("name") or "").strip():
            continue  # 没名字的行不进文案（等人工补名字）
        line = (
            template.replace("{name}", str(it.get("name") or ""))
            .replace("{price}", _trim_price(str(it.get("price") or "")))
            .replace("{unit}", str(it.get("unit") or ""))
        )
        line = re.sub(r"\s+", " ", line).strip()
        line = re.sub(r"\s+([！!，,。：:；;])", r"\1", line)
        if line:
            out.append(line)
    return "\n".join(out)
