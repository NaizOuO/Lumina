# -*- coding: utf-8 -*-
"""整理：Lumina 的東西都存在本機，會一直變多。這裡負責挑出不用久留的、可以復原的刪除、定期清掉殘留。

三層，越上面越謹慎：
1. 對話：只「建議」，使用者勾選後才移到回收區（data/trash/），KEEP_DAYS 天內可以復原，之後才真的刪除。
2. 殘留：對話已經刪掉、agy 卻還留著的資料庫和暫存；可以重新產生的 PDF 頁面圖。使用者按了，或打開「每週自動清理」才清。
3. 使用者自己問的對話，除非開頭就寫明是測試、或根本沒有回答，永遠不會自動出現在建議裡。
"""
import json
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

KEEP_DAYS = 30              # 回收區保留幾天
OLD_TASK = 30               # Claude 派的一次性工作，幾天後建議清理
OLD_REPEAT = 7              # 同一種例行工作重複很多次，幾天後建議清理
REPEAT_MIN = 4              # 開頭一樣的出現幾次算例行工作
OLD_TEST_DIR = 45           # Code 區的測試資料夾，幾天沒動建議清理
IMAGE_DAYS = 30             # PDF 頁面圖留幾天（之後要用會重新產生）
GRACE = 2                   # 殘留至少放幾天才清，避免碰到正在用的

TEST_START = re.compile(r"^[\s【\[]*(v?\d+(\.\d+)+\s*)?(發布前|重啟後|階段\s*\d+)?(功能|簡單)?測試(\d+)?[\s】\]:：（(]", re.I)
ONLY_REPLY = re.compile(r"(請)?只(要)?(回覆|回答|回)\s*[「\"“]?(收到|ok|好)", re.I)
FROM_CLAUDE = "[交辦說明] 這件工作是 Claude 交給你的"
# Claude 派的工作裡，查資料、討論設計這類以後還會回頭看，不自動建議
WORTH = re.compile(r"論文|文獻|上網|搜尋|研究|討論|設計|辯論|規劃|方案")
TEST_NAME = re.compile(r"(^|[^a-z])(test|qa|demo)([^a-z]|$)|測試|試做", re.I)


class Tidy:
    def __init__(self, data, uploads, images, agy_home, ours, busy, agy_exe, on_change=None):
        """ours()：Lumina 建立過的 agy 對話編號。busy()：正在回答的對話。on_change(對話, 還在不在)：同步專案裡的副本。"""
        self.data, self.uploads, self.images, self.agy = Path(data), Path(uploads), Path(images), Path(agy_home)
        self.ours, self.busy, self.agy_exe, self.on_change = ours, busy, agy_exe, on_change or (lambda *_: None)
        self.history, self.trash, self.marks_file = self.data / "history", self.data / "trash", self.data / "tidy.json"
        self.lock = threading.RLock()

    # ---- 標記：使用者說要保留的、人工（或 Claude）另外挑出來的 ----
    def marks(self):
        try:
            m = json.loads(self.marks_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            m = {}
        return {"keep": list(m.get("keep") or []), "suggest": dict(m.get("suggest") or {}), "last_auto": m.get("last_auto") or 0}

    def _save_marks(self, m):
        self.marks_file.write_text(json.dumps(m, ensure_ascii=False, indent=1), encoding="utf-8")

    def keep(self, ids):
        with self.lock:
            m = self.marks()
            m["keep"] = sorted({*m["keep"], *map(str, ids)})
            for i in ids:
                m["suggest"].pop(i, None)
            self._save_marks(m)

    # ---- 讀取 ----
    def _all(self):
        out = {}
        for p in self.history.glob("*.json"):
            try:
                h = json.loads(p.read_text(encoding="utf-8"))
                out[h["id"]] = h
            except (OSError, ValueError, KeyError):
                continue
        return out

    @staticmethod
    def _files(h):
        return {str(Path(f)) for m in h.get("messages", []) for f in (m.get("files") or [])}

    def _size(self, h, shared):
        n = 0
        for f in self._files(h):
            try:
                st = Path(f).stat()
                if shared.get(f.lower(), 0) <= 1 and st.st_nlink <= 1:      # 硬連結不佔空間；別的對話也用到的不算
                    n += st.st_size
            except OSError:
                pass
        try:
            n += (self.agy / "conversations" / f"{h['id']}.db").stat().st_size
        except OSError:
            pass
        return n

    # ---- 建議 ----
    def suggest(self, workspaces=None, projects=None):
        """[{"id", "title", "where", "updated", "size", "reason", "sure"}]。sure：很確定不用留（測試、沒有回答），介面會先幫忙勾起來。"""
        hs, m, now, busy = self._all(), self.marks(), time.time(), set(self.busy())
        workspaces, projects = workspaces or {}, projects or {}
        shared, heads = {}, {}
        first = lambda h: next((x.get("text") or "" for x in h.get("messages", []) if x.get("role") == "user"), "")
        for h in hs.values():
            for f in self._files(h):
                shared[f.lower()] = shared.get(f.lower(), 0) + 1
            heads.setdefault(re.sub(r"\s+", "", first(h))[:28], []).append(h["id"])
        out = []
        for cid, h in hs.items():
            if cid in busy or cid in m["keep"]:
                continue
            msgs, text, days = h.get("messages", []), first(h), (now - (h.get("updated") or now)) / 86400
            turns = sum(x.get("role") == "user" for x in msgs)
            last = next((x.get("text") or "" for x in reversed(msgs) if x.get("role") == "assistant"), "")
            ws, by_claude, sure, why = workspaces.get(h.get("code") or ""), FROM_CLAUDE in text, False, None
            head = re.sub(r"\s+", "", text)[:28]
            if turns <= 3 and (TEST_START.search(text[:60]) or (len(text) < 80 and ONLY_REPLY.search(text))):
                why, sure = "開頭就寫明是測試", True
            elif days > 1 and turns <= 1 and (not last.strip() or last.startswith("（已中止或無回覆）")):
                why, sure = "沒有得到回答", True
            elif cid in m["suggest"]:
                why = m["suggest"][cid]
            elif h.get("code") and not ws:
                why = "工作資料夾已經從 Lumina 移除"
            elif ws and not Path(ws.get("work_dir") or "").is_dir():
                why = "工作資料夾已經不在了"
            elif ws and days > OLD_TEST_DIR and TEST_NAME.search(ws.get("name") or ""):
                why = f"測試用的資料夾，{int(days)} 天沒動"
            elif turns <= 2 and days > OLD_REPEAT and len(head) >= 20 and len(heads[head]) >= REPEAT_MIN:
                why = f"例行工作，同樣的做了 {len(heads[head])} 次"
            elif by_claude and turns <= 2 and days > OLD_TASK and not WORTH.search(text.split(FROM_CLAUDE)[0]):
                why = f"Claude 派的一次性工作，{int(days)} 天前就交回結果了"
            if why:
                out.append({"id": cid, "title": h.get("title") or "（未命名）", "updated": h.get("updated"), "reason": why, "sure": sure,
                            "where": f"Code：{ws['name']}" if ws else "Code" if h.get("code") else projects.get(h.get("project") or "", "一般對話"),
                            "claude": by_claude, "turns": turns, "size": self._size(h, shared)})
        return sorted(out, key=lambda r: (not r["sure"], r["reason"][:4], r["updated"] or 0))

    # ---- 回收區 ----
    def move(self, ids):
        """把對話移到回收區，連同只有它用到的附件。回傳移走幾段。"""
        done = 0
        with self.lock:
            busy = set(self.busy())
            for cid in dict.fromkeys(map(str, ids)):
                src = self.history / f"{re.sub(r'[^0-9a-zA-Z-]', '', cid)}.json"
                if cid in busy or not src.is_file():
                    continue
                h = json.loads(src.read_text(encoding="utf-8"))
                others = {f.lower() for i, o in self._all().items() if i != cid for f in self._files(o)}
                box = self.trash / cid
                (box / "files").mkdir(parents=True, exist_ok=True)
                moved = []
                for n, f in enumerate(sorted(self._files(h))):
                    p = Path(f)
                    if f.lower() in others or self.uploads.resolve() not in p.resolve().parents or not p.is_file():
                        continue
                    dest = box / "files" / f"{n}{p.suffix}"
                    try:
                        shutil.move(str(p), str(dest))
                        moved.append([str(p), dest.name])
                    except OSError:                       # 檔案正被占用：留在原地，不影響對話
                        continue
                (box / "meta.json").write_text(json.dumps({"id": cid, "title": h.get("title"), "t": time.time(), "files": moved},
                                                          ensure_ascii=False), encoding="utf-8")
                shutil.move(str(src), str(box / "history.json"))
                self.on_change(h, False)
                done += 1
        return done

    def in_trash(self):
        out = []
        for f in self.trash.glob("*/meta.json"):
            try:
                m = json.loads(f.read_text(encoding="utf-8"))
                out.append({"id": m["id"], "title": m.get("title") or "（未命名）", "t": m["t"],
                            "size": sum(p.stat().st_size for p in f.parent.rglob("*") if p.is_file()),
                            "left": max(0, round(KEEP_DAYS - (time.time() - m["t"]) / 86400))})
            except (OSError, ValueError, KeyError):
                continue
        return sorted(out, key=lambda r: -r["t"])

    def restore(self, ids):
        done = 0
        with self.lock:
            for cid in map(str, ids):
                box = self.trash / re.sub(r"[^0-9a-zA-Z-]", "", cid)
                dest = self.history / f"{box.name}.json"
                if not box.name or not (box / "history.json").is_file() or dest.exists():
                    continue
                for path, name in json.loads((box / "meta.json").read_text(encoding="utf-8")).get("files") or []:
                    if not Path(path).exists() and (box / "files" / name).is_file():
                        Path(path).parent.mkdir(parents=True, exist_ok=True)
                        shutil.move(str(box / "files" / name), path)
                shutil.move(str(box / "history.json"), str(dest))
                shutil.rmtree(box, ignore_errors=True)
                h = json.loads(dest.read_text(encoding="utf-8"))
                self.on_change(h, True)
                self.keep([cid])                          # 特地拿回來的，之後不要再建議清掉
                done += 1
        return done

    def purge(self, days=KEEP_DAYS, ids=None):
        """真的刪除回收區裡放滿 days 天的（或指定的）。agy 那邊的資料庫和暫存一起刪。"""
        gone = []
        with self.lock:
            for r in self.in_trash():
                if (ids is not None and r["id"] in ids) or (ids is None and time.time() - r["t"] > days * 86400):
                    box = self.trash / r["id"]
                    meta = (box / "meta.json").read_bytes()
                    shutil.rmtree(box, ignore_errors=True)
                    if box.exists():                       # 有檔案正被占用，沒刪乾淨：留在清單裡，下次再刪
                        (box / "meta.json").write_bytes(meta)
                        continue
                    gone.append(r["id"])
        self._agy_delete([i for i in gone if i in self.ours()])
        return len(gone)

    # ---- 殘留 ----
    def _agy_delete(self, ids):
        """用 agy 官方的指令刪它的對話資料庫；brain 裡的暫存資料夾如果還在就一起刪。"""
        ids = [i for i in ids if re.fullmatch(r"[0-9a-fA-F-]{30,40}", i)]
        for n in range(0, len(ids), 150):
            try:
                subprocess.run([self.agy_exe(), "conversations", "clean", "--yes", *ids[n:n + 150]], capture_output=True,
                               stdin=subprocess.DEVNULL, timeout=300, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            except (OSError, subprocess.SubprocessError):
                pass
        for i in ids:
            shutil.rmtree(self.agy / "brain" / i, ignore_errors=True)

    def _orphans(self):
        """Lumina 建立、但對話已經不在（也不在回收區）的 agy 對話：[(編號, 大小)]。"""
        live = {p.stem for p in self.history.glob("*.json")} | {p.name for p in self.trash.glob("*")} | set(self.busy())
        old, out = time.time() - GRACE * 86400, []
        for i in set(self.ours()) - live:
            size, newest = 0, 0
            db, brain = self.agy / "conversations" / f"{i}.db", self.agy / "brain" / i
            for p in [db, *(brain.rglob("*") if brain.is_dir() else [])]:
                try:
                    st = p.stat()
                    size, newest = size + (st.st_size if p.is_file() else 0), max(newest, st.st_mtime)
                except OSError:
                    pass
            if newest and newest < old:
                out.append((i, size))
        return out

    def _old_images(self):
        old, out = time.time() - IMAGE_DAYS * 86400, []
        for p in [*self.images.glob("*.png"), *self.images.glob("web_*.pdf")] if self.images.is_dir() else []:
            try:
                st = p.stat()
                if st.st_mtime < old:
                    out.append((p, st.st_size))
            except OSError:
                pass
        return out

    def leftovers(self):
        a, b = self._orphans(), self._old_images()
        return {"agy": {"count": len(a), "size": sum(s for _, s in a)}, "images": {"count": len(b), "size": sum(s for _, s in b)}}

    def clean_leftovers(self):
        a, b = self._orphans(), self._old_images()
        self._agy_delete([i for i, _ in a])
        for p, _ in b:
            try:
                p.unlink()
            except OSError:
                pass
        return {"count": len(a) + len(b), "size": sum(s for _, s in a) + sum(s for _, s in b)}

    def weekly(self, auto):
        """每次啟動和每天叫一次：回收區到期的一定清；殘留只有使用者打開自動清理時，每週清一次。"""
        self.purge()
        m = self.marks()
        if auto and time.time() - m["last_auto"] > 7 * 86400:
            self.clean_leftovers()
            with self.lock:
                m = self.marks()
                m["last_auto"] = time.time()
                self._save_marks(m)
