"""系统文件 / 文件夹选择对话框。

这个工具是「本机运行」的：后端和浏览器在同一台电脑上，所以由后端直接弹
系统原生对话框，拿到的就是真实完整路径。浏览器自己的上传控件出于安全限制
只给文件名、拿不到路径，所以不能走前端。

Windows 下用 tkinter 自带的 filedialog（不需要额外依赖）；对话框在调用线程里
创建，调用完销毁，并用一把锁保证同时只有一个对话框，避免两个 Tk 实例打架。
"""

from __future__ import annotations

import threading
from pathlib import Path

_LOCK = threading.Lock()

EXCEL_TYPES = [
    ("Excel 表格", "*.xlsx *.xls *.xlsm"),
    ("所有文件", "*.*"),
]


class PickerBusy(RuntimeError):
    """已经有一个选择窗口开着。"""


def _default_dir(start: Path | None) -> Path:
    if start and start.is_dir():
        return start
    if start and start.parent.is_dir():
        return start.parent
    for candidate in (Path.home() / "Desktop", Path.home() / "桌面", Path.home()):
        if candidate.is_dir():
            return candidate
    return Path.cwd()


def pick(kind: str = "file", title: str = "选择文件", start: str = "") -> str:
    """弹出系统对话框，返回选中的完整路径；用户取消时返回空串。"""
    if not _LOCK.acquire(blocking=False):
        raise PickerBusy("已经有一个选择窗口开着，请先关掉它")

    try:
        import tkinter as tk
        from tkinter import filedialog

        raw = Path(start.strip()) if start and start.strip() else None
        root = tk.Tk()
        root.withdraw()
        try:
            root.attributes("-topmost", True)
        except Exception:  # noqa: BLE001 - 个别环境不支持 topmost
            pass

        try:
            if kind == "dir":
                chosen = filedialog.askdirectory(
                    parent=root,
                    title=title or "选择文件夹",
                    initialdir=str(_default_dir(raw)),
                    mustexist=True,
                )
            else:
                base = _default_dir(raw)
                initialfile = raw.name if raw and raw.is_file() else ""
                chosen = filedialog.askopenfilename(
                    parent=root,
                    title=title or "选择文件",
                    initialdir=str(base),
                    initialfile=initialfile,
                    filetypes=EXCEL_TYPES,
                )
        finally:
            root.destroy()

        return str(chosen or "")
    finally:
        _LOCK.release()
