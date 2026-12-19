"""数据目录：`~/.wintalk`（向后兼容旧版 `~/.meetinghelper`）。

策略（不做静默搬数据）：
  · **读**：新目录存在 → 用新目录；否则旧目录存在 → 仍从旧目录读，并提示一次；
    两者都不存在 → 用新目录（按需创建）。
  · **写**：第一次真正要写的时候，把旧目录里已有的数据**复制**到新目录，
    然后切到新目录；**旧目录原件保留不删**，并打印一行迁移日志。

涉及五项数据：`voiceprints/`、`terms.json`、`prep.json`、`voices.json`、`last_session/`。
"""
import shutil
from pathlib import Path

CURRENT = Path.home() / ".wintalk"
LEGACY = Path.home() / ".meetinghelper"   # legacy：v0.3 及更早版本使用的目录名
ITEMS = ("voiceprints", "terms.json", "prep.json", "voices.json", "last_session")

_announced = False


def store_root() -> Path:
    """当前生效的数据目录（读语义）。"""
    global _announced
    if not CURRENT.exists() and LEGACY.exists():
        if not _announced:
            _announced = True
            print(f"[wintalk] 检测到旧数据目录 {LEGACY}：本次继续从旧目录读取，"
                  f"首次写入时会复制到 {CURRENT}（旧目录不删除）", flush=True)
        return LEGACY
    return CURRENT


def writable_root() -> Path:
    """写入前调用。若仍在读旧目录，先把已有数据复制进新目录再返回新目录。"""
    root = store_root()
    if root != LEGACY:
        root.mkdir(parents=True, exist_ok=True)
        return root
    CURRENT.mkdir(parents=True, exist_ok=True)
    moved = []
    for name in ITEMS:
        src, dst = LEGACY / name, CURRENT / name
        if not src.exists() or dst.exists():
            continue
        try:
            shutil.copytree(src, dst) if src.is_dir() else shutil.copy2(src, dst)
            moved.append(name)
        except OSError:
            pass
    print(f"[wintalk] 数据目录迁移：已复制 {', '.join(moved) or '（无内容）'} "
          f"到 {CURRENT}；旧目录 {LEGACY} 原件保留", flush=True)
    return CURRENT


def data_path(rel: str = "", write: bool = False) -> Path:
    base = writable_root() if write else store_root()
    return base / rel if rel else base
