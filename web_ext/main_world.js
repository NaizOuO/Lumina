// 在 Gemini 網頁本身的 JS 環境（MAIN world）執行。
// 隔離環境（content.js）建立的 DataTransfer 傳不到網頁的事件處理程式，所以附件要在這裡建檔案、發事件。
// content.js 用 window.postMessage 送來 {type:"sb-upload", nonce, name, mime, b64, how}，這裡回 {type:"sb-upload-done"}。

// 視窗被使用者打開再縮小後，頁面變 hidden，Chrome 不再執行 requestAnimationFrame：Gemini 靠它把回覆的字放上去，
// 縮小那一刻正在排隊的就永遠不會跑，回覆一直是空的（12/21 實測）。hidden 時改用計時器執行，視窗不用動。
(() => {
  const raf = window.requestAnimationFrame.bind(window), caf = window.cancelAnimationFrame.bind(window);
  const pending = new Map();
  let seq = 0;
  const arm = (p) => { if (!p.timer) p.timer = setTimeout(p.run, 30); };
  window.requestAnimationFrame = (cb) => {
    const id = ++seq;
    const p = { timer: 0, run: () => {
      if (!pending.delete(id)) return;
      clearTimeout(p.timer);
      caf(p.raf);
      cb(performance.now());
    } };
    pending.set(id, p);
    p.raf = raf(p.run);
    if (document.hidden) arm(p);
    return id;
  };
  window.cancelAnimationFrame = (id) => {
    const p = pending.get(id);
    if (!p) return;
    pending.delete(id);
    clearTimeout(p.timer);
    caf(p.raf);
  };
  document.addEventListener("visibilitychange", () => { if (document.hidden) pending.forEach(arm); });
})();

(() => {
  const EDITOR = "div.ql-editor[contenteditable='true'], rich-textarea div[contenteditable='true']";
  const ZONE = "[xapfileselectordropzone], .xap-uploader-dropzone";

  function toFile(name, mime, b64) {
    const bin = atob(b64);
    const arr = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) arr[i] = bin.charCodeAt(i);
    return new File([arr], name, { type: mime || "application/octet-stream" });
  }

  window.addEventListener("message", (ev) => {
    const m = ev.data;
    if (ev.source !== window || !m || m.type !== "sb-upload") return;
    const expected = document.documentElement.dataset.sbNonce;
    if (!expected || m.nonce !== expected) return;
    let ok = false, error = "";
    try {
      const file = toFile(m.name, m.mime, m.b64);
      const dt = new DataTransfer();
      dt.items.add(file);
      if (m.how === "paste") {
        const ed = document.querySelector(EDITOR);
        if (!ed) throw new Error("找不到輸入框");
        ed.dispatchEvent(new ClipboardEvent("paste", { bubbles: true, cancelable: true, clipboardData: dt }));
      } else {
        const zone = document.querySelector(ZONE) || document.querySelector(EDITOR);
        if (!zone) throw new Error("找不到拖放區");
        dt.dropEffect = "copy";
        for (const t of ["dragenter", "dragover", "drop"]) {
          zone.dispatchEvent(new DragEvent(t, { bubbles: true, cancelable: true, dataTransfer: dt }));
        }
      }
      ok = true;
    } catch (e) {
      error = String((e && e.message) || e);
    }
    window.postMessage({ type: "sb-upload-done", nonce: m.nonce, seq: m.seq, ok, error }, location.origin);
  });
})();
