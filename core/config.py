"""配置读写：data/config.json"""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
BACKUP_DIR = DATA_DIR / "backups"
UPLOAD_DIR = DATA_DIR / "uploads"
TEMPLATE_DIR = DATA_DIR / "templates"
CONFIG_PATH = DATA_DIR / "config.json"
DB_PATH = DATA_DIR / "kefu.db"

DESKTOP = Path(os.path.expanduser("~")) / "Desktop"

# 表格路径一律留空：由首次引导 / 设置里让用户当场选。
# 写死任何默认文件名，新装的人会以为「已经选好了」，跑到一半才发现表不对。
DEFAULT_CONFIG: dict[str, Any] = {
    "products": {
        "path": "",
        "sheet": "商品档案",
        "header_row": 2,
        "barcode_col": "B",
        "name_col": "C",
        "price_col": "D",
        "start_row": 3,
    },
    "tables": {
        "other": {
            "label": "其他物品库存销量表",
            "path": "",
            "sheet_pattern": "{month}月",
            "qty_sign": -1,
            "enabled": True,
        },
        "cigarette": {
            "label": "香烟每日销售记录表",
            "path": "",
            "sheet_pattern": "{month}月香烟每日销售汇总表",
            "qty_sign": -1,
            "enabled": True,
        },
    },
    "returns": {
        "template": "",
        "output_dir": "",
        "filename": "{mm}.{dd}退货明细.xlsx",
        "regions": ["食品区", "百货区", "整件区", "生鲜区", "熟食区", "鲜肉区", "冷冻区", "客服台", "其他"],
        "reasons": ["调换", "多扫", "称错", "凑整", "烂了", "坏了", "大小不合适", "不要了", "POP未及时更换", "其他"],
    },
    "ocr": {
        "template": "{name} {price}！",
        "drop_keywords": [
            "合计", "应收", "实收", "实付", "找零", "现金", "微信", "支付宝", "银行卡",
            "会员", "优惠", "折扣", "小计", "数量", "单价", "收款", "打印", "单号",
            "时间", "电话", "地址", "欢迎", "谢谢", "收银员", "门店", "积分", "储值",
            "支付", "抹零", "流水", "机号", "订单", "退单", "挂单",
        ],
    },
    "activity": {
        "template": "{name}{price}{unit}！",
    },
    "ui": {
        "default_mode": "sale",
        "auto_backup": True,
        "onboarded": False,
        "tour_done": False,
    },
}


def _deep_merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def ensure_dirs() -> None:
    for d in (DATA_DIR, BACKUP_DIR, UPLOAD_DIR, TEMPLATE_DIR):
        d.mkdir(parents=True, exist_ok=True)


def load_config() -> dict[str, Any]:
    ensure_dirs()
    if not CONFIG_PATH.exists():
        save_config(DEFAULT_CONFIG)
        return copy.deepcopy(DEFAULT_CONFIG)
    try:
        raw = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except Exception:
        raw = {}
    cfg = _deep_merge(DEFAULT_CONFIG, raw)
    return cfg


def save_config(cfg: dict[str, Any]) -> dict[str, Any]:
    ensure_dirs()
    CONFIG_PATH.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    return cfg


def update_config(patch: dict[str, Any]) -> dict[str, Any]:
    cfg = _deep_merge(load_config(), patch)
    return save_config(cfg)


def backup_file(path: str | Path) -> str | None:
    """写入前备份原始表格，返回备份路径。"""
    from datetime import datetime
    import shutil

    p = Path(path)
    if not p.exists():
        return None
    ensure_dirs()
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    target = BACKUP_DIR / f"{p.stem}_{stamp}{p.suffix}"
    shutil.copy2(p, target)
    # 只保留最近 40 份，避免堆积
    backups = sorted(BACKUP_DIR.glob(f"{p.stem}_*{p.suffix}"), key=lambda x: x.stat().st_mtime)
    for old in backups[:-40]:
        try:
            old.unlink()
        except OSError:
            pass
    return str(target)
