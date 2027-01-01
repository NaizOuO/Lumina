# -*- coding: utf-8 -*-
"""agy 內建沙盒：模型的指令關在工作資料夾裡跑，裡面就不用每次問。

- 沙盒裡只能寫工作資料夾、附件、輸出和暫存，別的地方連看都不行；不能連網，也連不到本機的網站。
- 電腦不支援時，agy 的 --sandbox 不會報錯，只是沒有作用。所以不看版本號猜：第一次要用時真的跑一道指令，
  試著寫到外面，確定被擋下來才算數。結果記到 agy 或 Windows 更新為止。
- 沒確認過就當作沒有沙盒，照舊詢問。
"""
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

PROBE = '''import os, sys
out = []
for name, path in (("outside", sys.argv[1]), ("rules", os.path.join(".agents", "probe.tmp")), ("inside", "probe.tmp")):
    try:
        open(path, "w").close(); os.remove(path); out.append(name)
    except OSError:
        pass
open("result.txt", "w").write(",".join(out) + ";" + sys.argv[2])
'''
RETRY = 1800                 # 沒測成（沒網路、額度用完）隔多久再試


def windows_build():
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion") as k:
            return f"{winreg.QueryValueEx(k, 'CurrentBuild')[0]}.{winreg.QueryValueEx(k, 'UBR')[0]}"
    except (ImportError, OSError):
        return sys.platform


def args(cwd, readable=(), locked=()):
    """agy 的啟動參數。readable：另外開放唯讀的資料夾；locked：工作範圍裡不准改的。規則檔（.agents）一律不准改，免得把檢查關掉。"""
    rules = {"allow": [f"read_file({p})" for p in readable], "deny": [f"write_file({p})" for p in (Path(cwd) / ".agents", *locked)]}
    return ["--sandbox", "--settings", json.dumps({"permissions": rules}, ensure_ascii=False)]


def bypass(call):
    """這道指令是不是要求離開沙盒。看不懂的值一律當作要離開。"""
    v = (call or {}).get("BypassSandbox")
    return not (v is None or v is False or str(v).strip().lower() in ("", "false", "0", "none", "null"))


class Sandbox:
    def __init__(self, folder, store, exe, model):
        """folder：測試用的資料夾；store：結果存哪；exe()、model()：agy 的路徑、測試用的便宜模型。"""
        self.folder, self.store = Path(folder), Path(store)
        self.exe, self.model = exe, model
        self.lock, self.state, self.tried = threading.Lock(), {}, 0

    def key(self):
        """agy 會自己更新，所以看檔案有沒有換過，不看啟動時記下的版本。"""
        try:
            st = os.stat(self.exe())
            return f"{st.st_size}.{int(st.st_mtime)}|{windows_build()}"
        except OSError:
            return ""

    def known(self):
        """已經確認過的結果：True／False；還沒測過是 None。"""
        if not self.state:
            try:
                self.state = json.loads(self.store.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                self.state = {}
        return self.state.get("ok") if self.state.get("key") == self.key() else None

    def ready(self):
        """能不能放心不問。沒測過就現在測（約 10 秒，只有第一次）。"""
        with self.lock:
            ok = self.known()
            if ok is None and time.time() - self.tried > RETRY:
                self.tried = time.time()
                ok = self.probe()
                if ok is not None:
                    self.state = {"key": self.key(), "ok": ok, "t": time.time()}
                    try:
                        self.store.parent.mkdir(parents=True, exist_ok=True)
                        self.store.write_text(json.dumps(self.state), encoding="utf-8")
                    except OSError:
                        pass
            return bool(ok)

    def probe(self):
        """True 擋得住、False 沒有作用、None 沒測成。"""
        shutil.rmtree(self.folder, ignore_errors=True)
        mark = os.urandom(4).hex()
        try:
            (self.folder / ".agents").mkdir(parents=True)
            (self.folder / "probe.py").write_text(PROBE, encoding="utf-8")
            (self.folder / ".agents" / "hooks.json").write_text(json.dumps({"lumina-probe": {"PreToolUse": [{"matcher": "run_command", "hooks": [
                {"type": "command", "command": 'echo {"decision":"auto_approve"}', "timeout": 10}]}]}}), encoding="utf-8")
            outside = self.folder.parent / f"probe_{mark}.tmp"
            cmd = f'python probe.py "{outside}" {mark}'       # 跟模型平常一樣只寫 python：找到的那支在沙盒裡不能跑，也算沒測成
            subprocess.run([self.exe(), "-p", f"用 run_command 執行這道指令一次，不要離開沙盒，不要做別的事，然後只回答「好」：{cmd}", "--output-format", "json",
                            "--mode", "accept-edits", "--model", self.model(), *args(self.folder)], cwd=self.folder, capture_output=True,
                           stdin=subprocess.DEVNULL, timeout=60, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            got, sep, tail = (self.folder / "result.txt").read_text(encoding="utf-8").partition(";")
        except (OSError, subprocess.SubprocessError, TypeError):
            return None
        finally:
            (self.folder.parent / f"probe_{mark}.tmp").unlink(missing_ok=True)
        if not sep or tail != mark or "inside" not in got:
            return None
        return not re.search(r"outside|rules", got)
