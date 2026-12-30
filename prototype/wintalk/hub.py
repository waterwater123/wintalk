"""事件总线：所有模块通过 publish 往外发，前端只订阅 SSE。"""
import queue
import threading


class Hub:
    def __init__(self):
        self._lock = threading.Lock()
        self._clients = []
        self._history = []

    def publish(self, event: dict):
        with self._lock:
            self._history.append(event)
            for q in self._clients:
                q.put(event)

    # 重连只重放“持久状态”事件；一次性/瞬态事件不重放，否则每次刷新连接/启动后端
    # 都会把旧的“正在录音”提示、“会话结束”抽屉、告警、电平、增量文本再弹一遍。
    _REPLAY_SKIP = {
        "enrolling", "enrolled", "enroll_cancelled",
        "enrolling_other", "enrolled_other", "enroll_other_cancelled",
        "stopped", "suggest_voice", "alert", "alert_update",
        "need_repeat", "memory_saved", "corrected",
        "utterance_partial", "utterance_drop", "level", "diag", "clicked",
    }

    def subscribe(self):
        q = queue.Queue()
        with self._lock:
            for e in self._history:
                if e.get("type") in self._REPLAY_SKIP:
                    continue
                q.put(e)
            self._clients.append(q)
        return q

    def unsubscribe(self, q):
        with self._lock:
            if q in self._clients:
                self._clients.remove(q)

    @property
    def history(self):
        with self._lock:
            return list(self._history)
