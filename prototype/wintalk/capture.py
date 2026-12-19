"""采集进程管理：随会话启停。

现象：停止后仍在记录（左栏在 stopped 状态下继续增长）。
⇒ 停止 = **真的停**：终止采集子进程（麦克风释放、系统音频 tap 撤销）；
  下次开始再拉起（起停成本约 0.3s，实测 Swift 助手 SIGINT 退出干净）。
预检模式也复用它：预检时临时拉起，结束预检且无会话时收回。
"""
import signal
import subprocess
import threading
import time
from pathlib import Path


class Capture:
    def __init__(self, cap_bin: Path, err_log: Path, on_line):
        self.cap_bin = Path(cap_bin)
        self.err_log = Path(err_log)
        self.on_line = on_line
        self.proc = None
        self._thread = None
        self._lock = threading.Lock()
        self.err_f = None

    @property
    def running(self):
        return self.proc is not None and self.proc.poll() is None

    def start(self):
        with self._lock:
            if self.running:
                return False
            if not self.cap_bin.exists():
                raise FileNotFoundError(f"找不到采集助手 {self.cap_bin}")
            self.err_log.parent.mkdir(parents=True, exist_ok=True)
            self.err_f = open(self.err_log, "a")
            self.proc = subprocess.Popen([str(self.cap_bin)], stdout=subprocess.PIPE,
                                        stderr=self.err_f, bufsize=0)
            self._thread = threading.Thread(target=self._read, daemon=True)
            self._thread.start()
            return True

    def _read(self):
        proc = self.proc
        if proc is None or proc.stdout is None:
            return
        try:
            for raw in proc.stdout:
                try:
                    self.on_line(raw)
                except Exception:
                    pass
        except Exception:
            pass

    def stop(self, grace=1.5):
        with self._lock:
            proc = self.proc
            self.proc = None
        if proc is None:
            return
        try:
            proc.send_signal(signal.SIGINT)
            proc.wait(timeout=grace)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
        try:
            if self.err_f:
                self.err_f.close()
        except Exception:
            pass
