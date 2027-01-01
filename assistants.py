# -*- coding: utf-8 -*-
"""接到 Lumina 的 AI 助手：每個助手各自的通行碼，和可以直接貼上的設定內容。

- 通行碼存在 setting/assistants.json，模型的工具讀不到那個資料夾。設定內容裡只寫助手的代號（--as），不寫通行碼。
- 以前就接好的沒有代號，用的是 setting/claude_token，照常能用。它連進來時會說自己是哪個助手，記在 assistants_seen.json，只用來顯示。
- 每個助手可以設成「不能改檔」，也可以單獨移除，不影響別的助手。
"""
import json
import os
import re
import secrets
import sys
import threading
import time
from pathlib import Path

KINDS = {"claude-code": "Claude Code", "claude-desktop": "Claude 桌面版", "codex": "Codex", "other": "其他助手"}


class Assistants:
    def __init__(self, folder, root):
        self.file, self.root, self.lock = Path(folder) / "assistants.json", Path(root), threading.Lock()
        self.seen_file, self._seen = Path(folder) / "assistants_seen.json", None

    def seen(self):
        """以前接好的（沒有代號的）助手，各自最後一次連進來的時間。"""
        if self._seen is None:
            try:
                d = json.loads(self.seen_file.read_text(encoding="utf-8"))
                self._seen = {k: float(v) for k, v in d.items() if k in KINDS}
            except (OSError, ValueError, AttributeError, TypeError):
                self._seen = {}
        return self._seen

    def saw(self, name):
        """沒有代號的助手連進來了。name 是它自己報的名字，不能拿來判斷權限。"""
        n = str(name or "").lower()
        if not n:
            return
        kind = "claude-code" if "claude-code" in n else "claude-desktop" if "claude" in n or "local-agent-mode" in n else "codex" if "codex" in n else "other"
        with self.lock:
            d = self.seen()
            if time.time() - d.get(kind, 0) > 60:
                d[kind] = time.time()
                try:
                    self.seen_file.parent.mkdir(parents=True, exist_ok=True)
                    self.seen_file.write_text(json.dumps(d), encoding="utf-8")
                except OSError:
                    pass

    def load(self):
        try:
            d = json.loads(self.file.read_text(encoding="utf-8"))
            return {k: v for k, v in d.items() if k in KINDS and isinstance(v, dict) and v.get("token")}
        except (OSError, ValueError, AttributeError):
            return {}

    def _save(self, d):
        self.file.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.file.with_suffix(".tmp")
        tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, self.file)

    def find(self, token):
        """通行碼 → (代號, 資料)；不認得就 None。順便記下最後一次使用的時間。"""
        if not token:
            return None
        with self.lock:
            d = self.load()
            for k, v in d.items():
                if secrets.compare_digest(str(token).encode(), str(v["token"]).encode()):
                    if time.time() - (v.get("used") or 0) > 60:
                        v["used"] = time.time()
                        self._save(d)
                    return k, v
        return None

    def public(self):
        """給設定頁看的，不含通行碼。"""
        d, s = self.load(), self.seen()
        return [{"id": k, "name": n, "added": k in d, "seen": s.get(k), "used": (d.get(k) or {}).get("used"), "read_only": bool((d.get(k) or {}).get("read_only"))}
                for k, n in KINDS.items()]

    def add(self, kind):
        """建立通行碼（已經有就沿用），回傳可以貼上的設定內容。"""
        if kind not in KINDS:
            raise ValueError("不認得的助手")
        with self.lock:
            d = self.load()
            if kind not in d:
                d[kind] = {"token": secrets.token_hex(24), "read_only": False, "created": time.time()}
                self._save(d)
        return self.setup(kind)

    def change(self, kind, read_only):
        with self.lock:
            d = self.load()
            if kind in d:
                d[kind]["read_only"] = bool(read_only)
                self._save(d)

    def remove(self, kind):
        with self.lock:
            d = self.load()
            if d.pop(kind, None):
                self._save(d)

    def setup(self, kind, python=None):
        """{"text": 要貼上的內容, "how": 貼到哪裡, "undo": 怎麼拿掉}"""
        py = Path(python or sys.executable)
        if py.name.lower() == "pythonw.exe":
            py = py.with_name("python.exe")
        py, script = str(py), str(self.root / "tools" / "claude_bridge_mcp.py")
        args = [script, "--as", kind]
        entry = {"command": py, "args": args, "env": {"PYTHONUTF8": "1"}}
        if kind == "claude-code":
            return {"text": f'claude mcp add lumina --scope user --env PYTHONUTF8=1 -- "{py}" "{script}" --as {kind}',
                    "how": "貼到終端機執行，再重開 Claude Code。", "undo": "claude mcp remove lumina --scope user"}
        if kind == "codex":
            lit = lambda s: f"'{s}'" if "'" not in s else json.dumps(s, ensure_ascii=False)
            return {"text": f"[mcp_servers.lumina]\ncommand = {lit(py)}\nargs = [{', '.join(map(lit, args))}]\ntool_timeout_sec = 660\n\n"
                            "[mcp_servers.lumina.env]\nPYTHONUTF8 = \"1\"\nLUMINA_WAIT = \"600\"\n",
                    "how": r"貼到 %USERPROFILE%\.codex\config.toml 的最後面，再重開 Codex。", "undo": "刪掉 config.toml 裡 [mcp_servers.lumina] 這兩段。"}
        return {"text": json.dumps({"mcpServers": {"lumina": entry}}, ensure_ascii=False, indent=2),
                "how": "Claude 桌面版：設定 → 開發者 → 編輯設定，把 lumina 這一項加進 mcpServers，再重開。" if kind == "claude-desktop"
                else "加進那個助手的 MCP 設定。",
                "undo": "刪掉 mcpServers 裡的 lumina。"}


def token_for(root, argv):
    """橋接程式用：--as 代號 → 那個助手的通行碼；沒有代號用舊的那一個。"""
    who = argv[argv.index("--as") + 1] if "--as" in argv[:-1] else ""
    folder = Path(root) / "setting"
    try:
        if re.fullmatch(r"[a-z-]{1,30}", who):
            return str((json.loads((folder / "assistants.json").read_text(encoding="utf-8")).get(who) or {}).get("token") or "")
        return (folder / "claude_token").read_text(encoding="utf-8").strip()
    except (OSError, ValueError, AttributeError):
        return ""
