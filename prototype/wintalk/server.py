"""HTTP + SSE + 控制端点。"""
import json
import queue
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .hub import Hub

# UI 单一来源：优先客户端新 UI（client/ui），旧 prototype/ui 仅作兜底（已废弃）。
# web 端（:8765）与 Tauri 客户端共用同一份 UI；浏览器打开时 client/ui 自带假红绿灯自适应。
_REPO = Path(__file__).resolve().parent.parent.parent
_CLIENT_UI = _REPO / "client" / "ui" / "index.html"
_LEGACY_UI = Path(__file__).resolve().parent.parent / "ui" / "index.html"
UI_PATH = _CLIENT_UI if _CLIENT_UI.exists() else _LEGACY_UI


def make_handler(hub: Hub, session, stop_flag, capture_only=False, pair_code=None):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):
            pass

        def _json(self, obj, code=200):
            body = json.dumps(obj, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _pair_ok(self):
            from urllib.parse import urlparse, parse_qs
            q = parse_qs(urlparse(self.path).query)
            return bool(pair_code) and q.get("code", [""])[0] == pair_code

        def do_GET(self):
            try:
                self._get()
            except Exception as e:
                self._json({"ok": False, "error": str(e)}, 500)

        def _get(self):
            if capture_only:
                if self.path.split("?")[0] == "/capture":
                    from .capture_page import CAPTURE_HTML, PAIR_HTML
                    b = (CAPTURE_HTML if self._pair_ok() else PAIR_HTML).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(b)))
                    self.end_headers(); self.wfile.write(b); return
                self.close_connection = True
                self._json({"ok": False, "error": "not found"}, 404); return
            if self.path == "/capture":
                from .capture_page import CAPTURE_HTML
                b = CAPTURE_HTML.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)
                return
            if self.path in ("/", "/index.html"):
                body = UI_PATH.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if self.path == "/events":
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Connection", "keep-alive")
                self.end_headers()
                q = hub.subscribe()
                try:
                    while not stop_flag.is_set():
                        try:
                            ev = q.get(timeout=1.0)
                        except queue.Empty:
                            self.wfile.write(b": keepalive\n\n")
                            self.wfile.flush()
                            continue
                        self.wfile.write(("data: " + json.dumps(ev, ensure_ascii=False) + "\n\n").encode())
                        self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError):
                    pass
                finally:
                    hub.unsubscribe(q)
                return
            if self.path == "/setup":
                proto = _REPO / "prototype"  # 模型/采集助手在 prototype/，不随 UI_PATH(可能在 client/)走
                self._json({"items": session.setup_status(proto / "models", proto / "swift" / "capture")})
                return
            if self.path == "/state":
                self._json({"state": session.state, "minimal": session.minimal,
                            "cards": session.card_id, "utterances": len(session.history),
                            "preflight": session.preflight,
                            "levels": session.levels,
                            "voiceprint_ready": bool(session.vp and session.vp.template is not None),
                            "threshold": (session.vp.threshold if session.vp else None),
                            "vp_stats": (session.vp.stats if session.vp else {}),
                            "terms": len(session.terms.list()) if session.terms else 0,
                            "mode": session.mode,
                            "clusters": session.clusterer.snapshot(),
                            "calibration": session.calibration()})
                return
            if self.path == "/prompts":
                self._json(session.enroll_prompts())
                return
            if self.path == "/terms":
                self._json({"terms": session.terms.list() if session.terms else [],
                            "hits": session.terms.hits if session.terms else 0})
                return
            if self.path == "/voiceprints":
                self._json(session.list_profiles())
                return
            if self.path == "/voices":
                self._json(session.list_voices())
                return
            if self.path == "/prep/vaults":
                from .prep import discover_vaults
                self._json({"vaults": discover_vaults()})
                return
            if self.path == "/prep":
                pr = session.prep
                self._json({
                    "topic": pr.topic if pr else "",
                    "goal": pr.goal if pr else "",
                    "role": pr.role if pr else "",
                    "boundary": pr.boundary if pr else "",
                    "thread_id": pr.thread_id if pr else "",
                    "comm_id": pr.comm_id if pr else "",
                    "memory": (pr.memory[:600] if pr else ""),
                    "notes": pr.notes if pr else "",
                    "docs": [{"source": d["source"], "added": d.get("added", ""),
                              "size": len(d["text"])} for d in (pr.docs if pr else [])],
                    "vault": pr.vault if pr else "",
                    "vault_count": len(pr.vault_docs) if pr else 0,
                    "vault_status": pr.vault_status() if pr else {},
                    "terms": session.terms.list() if session.terms else [],
                })
                return
            if self.path == "/metrics":
                self._json(session.metrics.session_stats())
                return
            if self.path == "/transcript":
                self._json({"utterances": session.history})
                return
            if self.path == "/comms":
                cm = getattr(session, "comms", None)
                self._json({"comms": cm.list() if cm else [], "active": session.prep.comm_id if session.prep else ""})
                return
            if self.path == "/cards":
                self._json({"cards": session.metrics.cards if session.metrics else []})
                return
            if self.path == "/people":
                # 屋里一共几个人、分别是谁（簇级归属的可见化）
                self._json(session.people())
                return
            self._json({"error": "not_found"}, 404)

        def do_POST(self):
            try:
                self._post()
            except Exception as e:
                self._json({"ok": False, "error": str(e)}, 500)

        def _post(self):
            if capture_only:
                p = self.path.split("?")[0]
                if p != "/ingest" or not self._pair_ok():
                    n0 = int(self.headers.get("Content-Length") or 0)
                    if n0: self.rfile.read(n0)
                    self.close_connection = True
                    self._json({"ok": False, "error": "forbidden"}, 403 if p == "/ingest" else 404); return
            n = int(self.headers.get("Content-Length") or 0)
            if self.path.split("?")[0] == "/ingest":
                raw = self.rfile.read(n) if n else b""
                from urllib.parse import urlparse, parse_qs
                track = (parse_qs(urlparse(self.path).query).get("track") or ["sys"])[0]
                wt = getattr(session, "web_track_mic" if track == "mic" else "web_track_sys", None)
                if wt is not None and raw:
                    import numpy as _np
                    x = _np.frombuffer(raw, dtype="<i2").astype(_np.float32) / 32768.0
                    wt.feed(x)
                self._json({"ok": True})
                return
            body = {}
            if n:
                try:
                    body = json.loads(self.rfile.read(n).decode("utf-8"))
                except Exception:
                    body = {}
            if self.path == "/preflight/start":
                session.start_preflight()
                self._json({"ok": True})
                return
            if self.path == "/preflight/stop":
                session.end_preflight()
                self._json({"ok": True})
                return
            if self.path == "/prompt/add":
                ok = session.add_custom_prompt(body.get("text"))
                self._json({"ok": ok})
                return
            if self.path == "/enroll":
                ok = session.start_enroll(float(body.get("seconds") or 30),
                                          profile_id=body.get("profile_id"),
                                          name=body.get("name"),
                                          append=bool(body.get("append", True)))
                self._json({"ok": ok, "profiles": session.list_profiles()})
                return
            if self.path == "/enroll/cancel":
                session.cancel_enroll()
                self._json({"ok": True})
                return
            if self.path == "/prep/topic":
                pr = session.prep
                if pr:
                    pr.set_topic(body.get("topic") or "")
                self._json({"ok": True})
                return
            if self.path == "/prep/goal":
                pr = session.prep
                if pr:
                    pr.set_goal(body.get("goal") or "")
                self._json({"ok": True})
                return
            if self.path == "/prep/role":
                if session.prep: session.prep.set_role(body.get("role") or "")
                self._json({"ok": True})
                return
            if self.path == "/prep/boundary":
                if session.prep: session.prep.set_boundary(body.get("boundary") or "")
                self._json({"ok": True})
                return
            if self.path == "/comms/save":
                cm = getattr(session, "comms", None)
                comm = cm.upsert(body.get("comm") or body) if cm else None
                self._json({"ok": bool(comm), "comm": comm})
                return
            if self.path == "/comms/delete":
                cm = getattr(session, "comms", None)
                self._json({"ok": cm.delete(body.get("id")) if cm else False})
                return
            if self.path == "/comms/select":
                cm = getattr(session, "comms", None); pr = session.prep
                comm = cm.get(body.get("id")) if cm else None
                if comm and pr:
                    mem = cm.read_memory(pr.vault, comm.get("thread_id", ""))
                    pr.load_comm(comm, mem)
                    self._json({"ok": True, "comm": comm, "memory": mem})
                else:
                    self._json({"ok": False, "error": "沟通不存在"})
                return
            if self.path == "/comms/next":
                cm = getattr(session, "comms", None)
                before = {c["id"] for c in cm.comms} if cm else set()
                child = cm.next_comm(body.get("parent_id"), body.get("title"), body.get("scheduled_at")) if cm else None
                existed = bool(child and child["id"] in before)
                self._json({"ok": bool(child), "comm": child, "existed": existed})
                return
            if self.path == "/prep/notes":
                pr = session.prep
                if pr:
                    pr.set_notes(body.get("text") or "")
                self._json({"ok": True})
                return
            if self.path == "/prep/doc":
                pr = session.prep
                ok = pr.add_doc(body.get("source") or "粘贴材料", body.get("text") or "") if pr else False
                self._json({"ok": ok})
                return
            if self.path == "/prep/doc/remove":
                pr = session.prep
                ok = pr.remove_doc(body.get("source")) if pr else False
                self._json({"ok": ok})
                return
            if self.path == "/prep/vault/set":
                pr = session.prep
                if pr:
                    pr.set_vault(body.get("path") or "")
                self._json({"ok": True, "vault": pr.vault if pr else ""})
                return
            if self.path == "/prep/vault":
                pr = session.prep
                if not pr:
                    self._json({"ok": False, "error": "会前准备未初始化"})
                    return
                n, err = pr.index_vault(body.get("path") or "")
                self._json({"ok": not err, "count": n, "error": err,
                            "vault": pr.vault})
                return
            if self.path == "/prep/terms":
                pr = session.prep
                ok = pr.add_terms(body.get("text")) if pr else False
                self._json({"ok": ok, "terms": session.terms.list() if session.terms else []})
                return
            if self.path == "/cards/archive":
                import time as _t
                from .paths import data_path
                cards = body.get("cards") or []
                fp = data_path(write=True) / f"cards-archive-{int(_t.time())}.json"
                fp.write_text(json.dumps(cards, ensure_ascii=False, indent=1), encoding="utf-8")
                self._json({"ok": True, "count": len(cards), "file": str(fp)})
                return
            if self.path == "/prep/ask":
                self._json(session.try_ask(body.get("text") or "",
                                           use_prep=body.get("use_prep", True)))
                return
            if self.path == "/voiceprint/new":
                pid = session.new_profile(body.get("name"))
                self._json({"ok": bool(pid), "id": pid, "profiles": session.list_profiles()})
                return
            if self.path == "/voiceprint/select":
                ok = session.select_profile(body.get("id"))
                self._json({"ok": ok, "profiles": session.list_profiles()})
                return
            if self.path == "/voiceprint/delete":
                ok = session.delete_profile(body.get("id"))
                self._json({"ok": ok, "profiles": session.list_profiles()})
                return
            if self.path == "/voiceprint/rename":
                ok = session.rename_profile(body.get("id"), body.get("name"))
                self._json({"ok": ok, "profiles": session.list_profiles()})
                return
            if self.path == "/terms/add":
                ok = session.terms.add(body.get("text")) if session.terms else False
                self._json({"ok": ok, "terms": session.terms.list() if session.terms else []})
                return
            if self.path == "/terms/remove":
                ok = session.terms.remove(body.get("text")) if session.terms else False
                self._json({"ok": ok, "terms": session.terms.list() if session.terms else []})
                return
            if self.path == "/mode":
                mode = session.set_mode(body.get("mode") or "dual")
                self._json({"ok": True, "mode": mode})
                return
            if self.path == "/voice/enroll":
                ok = session.start_enroll_other(body.get("name"), body.get("seconds", 15))
                self._json({"ok": ok})
                return
            if self.path == "/voice/enroll/cancel":
                session.cancel_enroll_other()
                self._json({"ok": True})
                return
            if self.path == "/voice/name":
                ok = session.name_voice(body.get("id"), body.get("name"))
                self._json({"ok": ok, "voices": session.list_voices()})
                return
            if self.path == "/voice/forget":
                ok = session.forget_voice(body.get("name"))
                self._json({"ok": ok})
                return
            if self.path == "/cluster/label":
                # 人工指定某个说话人簇的身份：True=这是我 / False=不是我
                # **点一次修一个人**（整簇所有话一起改），不是点一次修一句。
                ok = session.label_cluster(int(body.get("id") or -1),
                                           bool(body.get("is_me")))
                self._json({"ok": ok, "people": session.people()})
                return
            if self.path == "/utterance/label":
                ok = session.mark_label(body.get("id"), bool(body.get("needs_response")),
                                        body.get("text") or "", body.get("cue") or "")
                self._json({"ok": ok})
                return
            if self.path == "/utterance/card":
                ok = session.make_card_from_utterance(body.get("id"))
                self._json({"ok": ok})
                return
            if self.path == "/utterance/text":
                ok = session.fix_utterance_text(body.get("id"), body.get("text"))
                self._json({"ok": ok})
                return
            if self.path == "/utterance/fix":
                ok = session.fix_attribution(body.get("id"), bool(body.get("is_me")))
                self._json({"ok": True, "applied": ok})
                return
            if self.path == "/utterance/confirm":
                ok = session.confirm_label(body.get("id"))
                self._json({"ok": ok})
                return
            if self.path == "/card/regenerate":
                card, ok = session.regenerate(body.get("text"), body.get("note") or "")
                self._json({"ok": ok, "card": card})
                return
            if self.path == "/summary":
                self._json({"ok": True, "summary": session.generate_summary()})
                return
            if self.path == "/stop":
                session.stop()
                self._json({"ok": True})
                return
            if self.path == "/start":
                session.start()
                self._json({"ok": True})
                return
            if self.path == "/click":
                hit = session.mark_clicked(body.get("card_id"))
                self._json({"ok": True, "known": hit})
                return
            if self.path == "/minimal":
                session.set_minimal(bool(body.get("on")))
                self._json({"ok": True, "on": session.minimal})
                return
            self._json({"error": "not_found"}, 404)

    return Handler


def serve(hub, session, stop_flag, port):
    handler = make_handler(hub, session, stop_flag)
    srv = ThreadingHTTPServer(("127.0.0.1", port), handler)
    srv.daemon_threads = True
    return srv
