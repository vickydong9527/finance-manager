"use strict";
/* English / 中文 switch. The app is written in English; in Chinese mode every piece of text that has an entry in
   ZH (exact phrase) or ZH_PATTERNS (phrase with numbers/names in it) is replaced on screen. Anything without an entry stays in English. */
const LANG = (() => { try { return localStorage.getItem("vacc_lang") || "en"; } catch (e) { return "en"; } })();
if (LANG === "zh") document.documentElement.lang = "zh-CN";
(function () {
  const ZH = window.ZH || {}, PAT = window.ZH_PATTERNS || [];
  const tr = (t) => {
    const k = t.trim();
    if (!k) return null;
    if (ZH[k] !== undefined) return t.replace(k, () => ZH[k]);
    for (const [re, fn] of PAT) { const m = k.match(re); if (m) { const r = fn(...m.slice(1)); if (r) return t.replace(k, () => r); } }
    return null;
  };
  window.ZH_TR = tr;
  const ATTRS = ["placeholder", "title", "aria-label"];
  let busy = false;
  function walk(root) {
    if (LANG !== "zh" || !root) return;
    busy = true;
    try {
      if (root.nodeType === 3) { const v = tr(root.nodeValue); if (v !== null) root.nodeValue = v; return; }
      if (root.nodeType !== 1) return;
      const tw = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, { acceptNode: (n) => (n.parentNode && /^(SCRIPT|STYLE|TEXTAREA)$/.test(n.parentNode.nodeName) ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT) });
      let n; while ((n = tw.nextNode())) { const v = tr(n.nodeValue); if (v !== null) n.nodeValue = v; }
      const els = root.querySelectorAll ? [root, ...root.querySelectorAll("[placeholder],[title],[aria-label]")] : [];
      els.forEach((el) => ATTRS.forEach((a) => { if (el.hasAttribute && el.hasAttribute(a)) { const v = tr(el.getAttribute(a)); if (v !== null) el.setAttribute(a, v); } }));
    } finally { busy = false; }
  }
  function switcher() {
    const me = document.querySelector(".side .me");
    if (!me || me.querySelector(".lang-switch")) return;
    const d = document.createElement("div"); d.className = "lang-switch";
    d.innerHTML = `<button data-lang="en" class="${LANG === "en" ? "on" : ""}">English</button><button data-lang="zh" class="${LANG === "zh" ? "on" : ""}">中文</button>`;
    me.insertBefore(d, me.firstChild);
  }
  document.addEventListener("click", (e) => {
    const b = e.target.closest("[data-lang]");
    if (!b) return;
    try { localStorage.setItem("vacc_lang", b.dataset.lang); } catch (x) {}
    location.reload();
  });
  let queued = false;
  new MutationObserver((muts) => {
    if (busy) return;
    switcher();
    if (LANG !== "zh" || queued) return;
    queued = true;
    requestAnimationFrame(() => { queued = false; muts.forEach((m) => { if (m.type === "childList") m.addedNodes.forEach(walk); else if (m.type === "characterData") walk(m.target); }); walk(document.body); });
  }).observe(document.body, { childList: true, subtree: true, characterData: true });
  window.addEventListener("DOMContentLoaded", () => { switcher(); walk(document.body); });
  switcher(); walk(document.body);
})();
