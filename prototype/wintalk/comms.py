# -*- coding: utf-8 -*-
"""沟通排期 + 线程 + Obsidian 长期记忆（MVP）。
- 排期/准备 = app 状态 ~/.wintalk/comms.json（私有、不入库）。
- 长期记忆 = 用户私有 vault 的「沟通记忆/」专用文件夹（可编辑、可检索、不进公开仓库）。
- 线程串联：comm.thread_id ↔ 记忆笔记 frontmatter.thread。
"""
import json, time, re, uuid
from pathlib import Path

MEM_DIR = "沟通记忆"


def _slug(s):
    s = re.sub(r"[^\w\u4e00-\u9fff-]+", "-", (s or "").strip())
    return s.strip("-")[:40] or "thread"


class CommStore:
    def __init__(self, store_dir):
        self.dir = Path(store_dir)
        self.file = self.dir / "comms.json"
        self.comms = []
        self.load()

    def load(self):
        try:
            self.comms = json.loads(self.file.read_text(encoding="utf-8")).get("comms", [])
        except Exception:
            self.comms = []

    def save(self):
        try:
            self.dir.mkdir(parents=True, exist_ok=True)
            self.file.write_text(json.dumps({"comms": self.comms}, ensure_ascii=False, indent=1), encoding="utf-8")
        except OSError:
            pass

    def list(self):
        return sorted(self.comms, key=lambda c: str(c.get("scheduled_at") or c.get("created") or ""))

    def get(self, cid):
        return next((c for c in self.comms if c["id"] == cid), None)

    def upsert(self, comm):
        cid = comm.get("id") or f"c-{int(time.time()*1000)}-{uuid.uuid4().hex[:4]}"
        comm["id"] = cid
        comm.setdefault("thread_id", comm.get("thread_id") or _slug(comm.get("title") or cid))
        comm.setdefault("created", int(time.time()))
        comm.setdefault("status", "planned")
        old = self.get(cid)
        if old:
            old.update(comm)
        else:
            self.comms.append(comm)
        self.save()
        return comm

    def delete(self, cid):
        n = len(self.comms)
        self.comms = [c for c in self.comms if c["id"] != cid]
        if len(self.comms) != n:
            self.save(); return True
        return False

    def mark_status(self, cid, status):
        """更新某场状态：planned/running/done。"""
        c = self.get(cid)
        if not c:
            return False
        c["status"] = status
        self.save()
        return True

    def next_comm(self, parent_id, title=None, scheduled_at=None):
        """增加下一场：同线程，继承角色/边界/材料，未决项→候选目标。
        防重复：一个线程同时只保留一条“待开的下一场”（有 parent 且未完成）；
        已有则直接返回它，不再新建，避免连点刷屏。标题用“第N场”序号。"""
        p = self.get(parent_id)
        if not p:
            return None
        thread = p["thread_id"]
        existing = next((c for c in self.comms
                         if c.get("thread_id") == thread and c.get("parent_id")
                         and c.get("status") != "done"), None)
        if existing:
            return existing
        n = sum(1 for c in self.comms if c.get("thread_id") == thread)
        child = {
            "thread_id": thread, "parent_id": parent_id,
            "title": title or f"第{n + 1}场",
            "scheduled_at": scheduled_at or "",
            "participants": p.get("participants", []),
            "goal": "",  # 由用户从继承的未决项里定
            "role": p.get("role", ""), "boundary": p.get("boundary", ""),
            "materials": p.get("materials", []),
            "inherited_open": p.get("open_items", []),
            "status": "planned",
        }
        return self.upsert(child)

    # ---------- Obsidian 记忆 ----------
    def mem_path(self, vault, thread_id):
        return Path(vault) / MEM_DIR / f"{_slug(thread_id)}.md"

    def read_memory(self, vault, thread_id):
        if not vault:
            return ""
        p = self.mem_path(vault, thread_id)
        try:
            return p.read_text(encoding="utf-8")
        except Exception:
            return ""

    def write_memory(self, vault, comm, summary):
        """会后追加/更新记忆笔记（只动专用文件夹，不覆盖用户手写正文区）。
        summary: {decisions:[], open_items:[], owners:[], counterpart_stance:str}"""
        if not vault:
            return None
        p = self.mem_path(vault, comm["thread_id"])
        p.parent.mkdir(parents=True, exist_ok=True)
        fm = (f"---\nthread: {comm['thread_id']}\n对象: {','.join(comm.get('participants',[]))}\n"
              f"我的角色: {comm.get('role','')}\n边界: {comm.get('boundary','')}\nupdated: {time.strftime('%Y-%m-%d %H:%M')}\n---\n")
        def sec(name, items):
            if not items:
                return ""
            if isinstance(items, str):
                items = [items]
            return f"## {name}\n" + "\n".join(f"- {x}" for x in items if x) + "\n"
        body = (sec("已定决议", summary.get("decisions")) + sec("未决项", summary.get("open_items"))
                + sec("谁负责什么", summary.get("owners")) + sec("对方立场", summary.get("counterpart_stance")))
        stamp = f"\n## 时间线\n- {time.strftime('%Y-%m-%d %H:%M')} {comm.get('title','')}\n"
        # 保留用户手写的自由区（<!-- user --> 之后），仅更新机器区
        existing = ""
        try:
            existing = p.read_text(encoding="utf-8")
        except Exception:
            pass
        user_zone = ""
        if "<!-- user -->" in existing:
            user_zone = existing[existing.index("<!-- user -->"):]
        else:
            # 旧笔记里非机器生成的段落尽量保留为用户区
            user_zone = "<!-- user -->\n（在此手写补充，WinTalk 不会覆盖）\n"
        # 累积时间线
        old_tl = re.findall(r"## 时间线\n((?:- .*\n?)+)", existing)
        tl = stamp
        if old_tl:
            tl = "\n## 时间线\n" + old_tl[-1].rstrip() + f"\n- {time.strftime('%Y-%m-%d %H:%M')} {comm.get('title','')}\n"
        content = fm + body + tl + "\n" + user_zone
        p.write_text(content, encoding="utf-8")
        # 回写未决项到 comm，供「下一场」继承
        comm["open_items"] = summary.get("open_items", [])
        self.upsert(comm)
        return str(p)
