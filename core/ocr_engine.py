"""OCR 引擎适配层：新旧两代 RapidOCR 只在这里区分。

两代包的差别（其余代码不用关心）：

  新版 rapidocr>=3（合并版）
    构造  RapidOCR(params={"Det.limit_side_len": 1600, "Global.text_score": .35})
    调用  res = engine(img)           -> RapidOCROutput
          res.boxes (N,4,2 ndarray) / res.txts (tuple[str]) / res.scores (tuple[float])
    依赖  rapidocr 自己不带推理引擎，需另装 onnxruntime

  旧版 rapidocr-onnxruntime 1.2.x
    构造  RapidOCR(det_limit_side_len=1600, text_score=.35)
    调用  result, elapse = engine(img) -> [[box, text, score], ...]

对外统一（两种后端都返回这个形状）：
    engine(img) -> [{"box": [[x, y], ...], "text": str, "score": float}, ...]
"""
from __future__ import annotations

from typing import Any

MISSING_MSG = (
    "没有可用的 OCR 组件（rapidocr / onnxruntime）。"
    "其它功能不受影响；要识别图片，重新运行 start.bat 会尝试补装，"
    "或手动执行  pip install -r requirements-ocr.txt"
)

# 旧版扁平关键字 -> 新版点分参数名
PARAM_ALIASES = {
    "det_limit_side_len": "Det.limit_side_len",
    "det_limit_type": "Det.limit_type",
    "det_box_thresh": "Det.box_thresh",
    "det_thresh": "Det.thresh",
    "text_score": "Global.text_score",
    "use_angle_cls": "Global.use_cls",
    "print_verbose": "Global.print_verbose",
    "det_model_path": "Det.model_path",
    "rec_model_path": "Rec.model_path",
    "cls_model_path": "Cls.model_path",
}

BACKEND: str | None = None
VERSION: str | None = None
IMPORT_ERROR: Exception | None = None

try:  # 优先用新版合并包
    import rapidocr as _rapidocr_v3

    BACKEND = "rapidocr"
    VERSION = getattr(_rapidocr_v3, "__version__", "") or "3.x"
except Exception as _exc:  # noqa: BLE001
    try:  # 退回旧包
        import rapidocr_onnxruntime as _rapidocr_v1

        BACKEND = "rapidocr_onnxruntime"
        VERSION = getattr(_rapidocr_v1, "__version__", "") or "1.x"
    except Exception as _exc2:  # noqa: BLE001
        IMPORT_ERROR = _exc2


def available() -> bool:
    return BACKEND is not None


def describe() -> dict:
    return {"backend": BACKEND, "version": VERSION}


class Engine:
    """一个极薄的包装：延迟建模型，调用后统一成 list[dict]。"""

    def __init__(self, **options: Any) -> None:
        self.options = dict(options)
        self._impl: Any = None

    def _build(self) -> None:
        if BACKEND == "rapidocr":
            from rapidocr import RapidOCR

            # 新版对空字符串的模型路径不友好，这里把空值滤掉
            params = {
                PARAM_ALIASES.get(k, k): v
                for k, v in self.options.items()
                if v != ""
            }
            self._impl = RapidOCR(params=params) if params else RapidOCR()
        elif BACKEND == "rapidocr_onnxruntime":
            from rapidocr_onnxruntime import RapidOCR

            # 旧版只要传了 det_*/cls_*/rec_* 就必须同时给 model_path，否则 KeyError
            opts = dict(self.options)
            for prefix in ("det", "cls", "rec"):
                if any(k.startswith(prefix + "_") for k in opts):
                    opts.setdefault(prefix + "_model_path", "")
            self._impl = RapidOCR(**opts)
        else:
            raise RuntimeError(MISSING_MSG) from IMPORT_ERROR

    def __call__(self, image: Any) -> list[dict]:
        if self._impl is None:
            self._build()
        raw = self._impl(image)

        if BACKEND == "rapidocr":
            boxes = getattr(raw, "boxes", None)
            txts = getattr(raw, "txts", None) or ()
            scores = getattr(raw, "scores", None) or ()
            rows: list[dict] = []
            for idx, text in enumerate(txts):
                box: list[list[float]] = []
                if boxes is not None and idx < len(boxes):
                    box = [[float(x), float(y)] for x, y in boxes[idx]]
                score = float(scores[idx]) if idx < len(scores) else 0.0
                rows.append({"box": box, "text": "" if text is None else str(text), "score": score})
            return rows

        result, _elapse = raw
        return [
            {"box": box, "text": str(text), "score": float(score)}
            for box, text, score in (result or [])
        ]
