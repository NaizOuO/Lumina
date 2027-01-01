# -*- coding: utf-8 -*-
"""實測換副帳：用真的 Gemini 網頁，但每件工作的第二則都假裝撞上限，不用真的把額度用完。

先關掉正式的 Lumina（要用同一個連接埠，擴充功能才連得到），跑完再開回來：
    python -X utf8 dev/web_swap_live.py 2
參數是要用的副帳。那一格會複製到第 3 格當「下一個副帳」，只用一個帳號也測得到換格（只在記憶體，不寫進帳號檔）。
"""
import copy
import sys
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import server   # noqa: E402
import webgem   # noqa: E402

W, src = server.WEB, int(sys.argv[1]) - 1
if src == 2 or not W.slot(src):
    sys.exit("請給第 1 或第 2 格，而且要已經登入")
W.save = lambda: None                              # 假的上限和假的第 3 格都不寫進使用者的帳號檔
W.data["slots"][2] = copy.deepcopy(W.slot(src))
W.data["current"] = src
for i in range(2):
    if i != src and W.slot(i):
        W.data["slots"][i]["state"] = "signed_out"     # 其他真的帳號不參與
real = W._send


def send(i, text, files, url, model, timeout, on_log):
    if i == src and url:                           # 同一段對話的後續訊息 → 假裝用完
        threading.Timer(20, lambda: W.slot(src).pop("limited_until", None)).start()      # 讓下一件可以再測

        def boom():
            raise webgem.WebError("limit", "已達限制. 將於下午11:59 重設")
        return W._guard(i, boom)
    return real(i, text, files, url, model, timeout, on_log)


W._send = send
sys.argv = [sys.argv[0], "--no-browser", "--wait-port"]
server.main()
