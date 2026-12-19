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

    def subscribe(self):
        q = queue.Queue()
        with self._lock:
            for e in self._history:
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
