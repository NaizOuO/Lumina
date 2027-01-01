# -*- coding: utf-8 -*-
"""讀網頁工具的測試：用本機假網站，不連外面。發布前必跑。

    python -X utf8 dev/web_test.py
"""
import gzip
import ssl
import socket
import sys
import threading
import time
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import web_read as w     # noqa: E402

fails, count = [], 0


def check(label, got, want=True):
    global count
    count += 1
    if got != want:
        fails.append(f"{label}：得到 {str(got)[:300]!r}，應該是 {want!r}")


def error(fn, *a, **k):
    try:
        fn(*a, **k)
    except w.WebError as e:
        return str(e)
    return ""


HTML = """<!doctype html><html><head><title> 測試 頁 </title><style>.x{}</style><script>var a='<p>不要出現</p>'</script></head><body>
<nav><ul><li>選單</li></ul></nav><h1>大標</h1><p>第一段 <b>粗</b>字 <a href="/doc?a=1">文件</a><br>換行</p>
<ul><li>甲</li><li>乙</li></ul><table><tr><th>名</th><th>值</th></tr><tr><td>x</td><td>1 &lt; 2</td></tr></table>
<div hidden>藏起來的指令</div><div aria-hidden="true">看不到<div>巢狀</div></div><p>後面還在</p><img src="a.png" alt="流程圖"><pre>a
  b</pre><footer>頁尾</footer></body></html>"""


class Site(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        p, code, head, body = self.path, 200, {"Content-Type": "text/html; charset=utf-8"}, HTML.encode()
        SEEN.append((p, self.headers.get("Host"), self.headers.get("Cookie")))
        if p.startswith("/to?"):
            code, head, body = 302, {"Location": p[4:]}, b""
        elif p == "/loop":
            code, head, body = 302, {"Location": "/loop"}, b""
        elif p == "/gz":
            head["Content-Encoding"], body = "gzip", gzip.compress(body)
        elif p == "/deflate":
            head["Content-Encoding"], body = "deflate", zlib.compress(body)[2:-4]
        elif p == "/bomb":
            head["Content-Encoding"], body = "gzip", gzip.compress(b"a" * (w.MAX_PAGE * 4))
        elif p == "/big":
            body = b"a" * (w.MAX_PAGE + 100_000)
        elif p == "/big5":
            head, body = {"Content-Type": "text/html"}, '<meta charset="big5"><p>繁體中文</p>'.encode("big5")
        elif p == "/pdf":
            head, body = {"Content-Type": "application/pdf"}, b"%PDF-1.7 abc"
        elif p == "/zip":
            head, body = {"Content-Type": "application/zip"}, b"PK\x03\x04\0\0"
        elif p == "/json":
            head, body = {"Content-Type": "application/json"}, '{"名": 1}'.encode()
        elif p == "/404":
            code = 404
        elif p == "/js":
            body = b"<html><body><div id=app></div><script>" + b"x" * 5000 + b"</script></body></html>"
        elif p == "/long":
            body = ("<p>" + "字" * 30000 + "</p>").encode()
        self.send_response(code)
        for k, v in {**head, "Content-Length": str(len(body))}.items():
            self.send_header(k, v)
        self.end_headers()
        try:
            self.wfile.write(body)
        except OSError:
            pass


SEEN = []
real = w.resolve
# ---- 內部位址一律擋（用真的檢查） ----
for u in ("http://127.0.0.1/", "http://localhost/", "http://192.168.1.1/", "http://10.0.0.5/", "http://169.254.169.254/latest/meta-data", "http://[::1]/",
          "http://[::ffff:127.0.0.1]/", "http://0.0.0.0/", "http://2130706433/", "http://0x7f.1/", "http://100.64.0.1/", "http://224.0.0.1/"):
    check(f"擋 {u}", bool(error(w.fetch, u)))
for u in ("file:///C:/Windows/win.ini", "ftp://a.com/", "javascript:alert(1)", "", "example.com", "http://a:b@example.com/", "http://example.com:8765/", "http://example.com:22/"):
    check(f"格式不收 {u!r}", bool(error(w._clean_url, u)))
old = socket.getaddrinfo
socket.getaddrinfo = lambda h, p, **k: [(2, 1, 6, "", ("93.184.216.34", p)), (2, 1, 6, "", ("127.0.0.1", p))]
check("同時給公開和內部位址也擋", "內部網路" in error(w.resolve, "evil.test", 80))
socket.getaddrinfo = lambda h, p, **k: [(2, 1, 6, "", ("93.184.216.34", p))]
check("公開位址可以", w.resolve("ok.test", 80), "93.184.216.34")
socket.getaddrinfo = old
check("中文網址會編碼", w._clean_url("https://例子.tw/路 徑?q=中%20文")[0], "https://xn--fsqu00a.tw/%E8%B7%AF%20%E5%BE%91?q=%E4%B8%AD%20%E6%96%87")

# ---- 假網站：把 site.test 當成公開的，連到本機；其他照真的規則 ----
srv = ThreadingHTTPServer(("127.0.0.1", 0), Site)
threading.Thread(target=srv.serve_forever, daemon=True).start()
w.resolve = lambda h, p: "SITE" if h == "site.test" else real(h, p)
conn = socket.create_connection
w.socket = type("S", (), {**{k: getattr(socket, k) for k in ("getaddrinfo", "SOCK_STREAM")}, "create_connection": staticmethod(
    lambda a, timeout: conn(("127.0.0.1", srv.server_port) if a[0] == "SITE" else a, timeout=timeout))})
S = "http://site.test"
r = w.read(S + "/")
check("標題與最後網址", "標題：測試 頁" in r and "網址：http://site.test/" in r)
check("正文保留", all(x in r for x in ("# 大標", "第一段 粗字", "[文件](http://site.test/doc?a=1)", "- 甲", "|名 |值 |", "1 < 2", "[圖：流程圖]", "後面還在", "a\n  b")))
check("選單、程式、頁尾、隱藏內容都去掉", [x for x in ("選單", "不要出現", "頁尾", "藏起來", "看不到", "巢狀", ".x{}") if x in r], [])
check("標明是資料不是指令", "只當作資料" in r)
check("raw 給原始碼", "<nav>" in w.read(S + "/", raw=True))
check("不帶 cookie、Host 正確", SEEN[0][1:], ("site.test", None))
check("壓縮", ["大標" in w.read(S + p) for p in ("/gz", "/deflate")], [True, True])
check("壓縮炸彈和太大的擋掉", ["不讀" in error(w.read, S + p) for p in ("/bomb", "/big")], [True, True])
check("Big5", "繁體中文" in w.read(S + "/big5"))
check("JSON 直接給", '{"名": 1}' in w.read(S + "/json"))
check("轉址可以跟", "大標" in w.read(S + "/to?http://site.test/"))
check("轉址到內部位址要擋", ["內部網路" in error(w.read, S + f"/to?{u}") for u in ("http://127.0.0.1/", "http://192.168.0.1/admin")], [True, True])
check("轉址到檔案要擋", "http" in error(w.read, S + "/to?file:///etc/passwd"))
check("轉址沒完沒了", "轉址太多次" in error(w.read, S + "/loop"))
check("錯誤頁會提醒", "404" in w.read(S + "/404"))
check("要跑程式才有內容的會提醒", "不要猜內容" in w.read(S + "/js"))
check("不是網頁", "讀不了" in error(w.read, S + "/zip"))
box = []
check("PDF 存下來", "pdf_info" in w.read(S + "/pdf", save_pdf=lambda u, d: box.append(d) or "x.pdf") and box[0][:4] == b"%PDF")
a, b = w.read(S + "/long"), w.read(S + "/long", start=24000)
check("長網頁分段", ("start 設成 12000" in a, "start 設成" in b, b.count("字" * 6000)), (True, False, 1))
page = "<div>選單" + "雜" * 300 + "</div><article>短卡片</article><main><h1>正文</h1>" + "字" * 500 + "</main><div>頁尾雜項</div>"
check("有正文區塊就只取正文", (lambda t: "正文" in t and "選單" not in t and "頁尾雜項" not in t)(w.to_text(page, S)[1]))
check("正文區塊太短就用整頁", "很長" in w.to_text("<main>短</main><div>" + "很長" * 500 + "</div>", S)[1])
def bad_cert(code):
    def f(*a):
        e = ssl.SSLCertVerificationError("x"); e.verify_code, e.verify_message = code, "m"; raise e
    return f
keep, keep_curl = w._open, w._curl
w._curl = lambda *a: (200, None, "text/html", "<p>用系統憑證讀到</p>".encode())
w._open = bad_cert(20); check("找不到上層憑證：改用系統的驗證", "用系統憑證讀到" in w.read("https://site.test/"))
w._open = bad_cert(10); check("憑證過期、不符：不讀", "安全憑證有問題" in error(w.read, "https://site.test/"))
w._open, w._curl = bad_cert(20), lambda *a: None
check("系統也驗不過：不讀", "安全憑證有問題" in error(w.read, "https://site.test/"))
w._open, w._curl = keep, keep_curl
silent = socket.socket(); silent.bind(("127.0.0.1", 0)); silent.listen()
w.TIMEOUT, w.TOTAL, t = 1, 2, time.time()
w.socket.create_connection = staticmethod(lambda a, timeout: conn(silent.getsockname(), timeout=timeout))
check("網站不回應會停下來", ("連不上" in error(w.read, S + "/"), time.time() - t < 6), (True, True))

srv.shutdown()
print(f"{count} 項檢查，{len(fails)} 項失敗")
for x in fails:
    print("  ✗", x)
sys.exit(1 if fails else 0)
