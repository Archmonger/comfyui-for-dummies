import { renderMarkdown } from "./md.js";

const $ = (s, el = document) => el.querySelector(s);
const el = (tag, cls, html) => { const e = document.createElement(tag); if (cls) e.className = cls; if (html != null) e.innerHTML = html; return e; };
const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const api = async (path, opts = {}) => {
  const r = await fetch("/simple/api" + path, { headers: opts.body && !(opts.body instanceof FormData) ? { "Content-Type": "application/json" } : {}, ...opts,
    body: opts.body instanceof FormData ? opts.body : opts.body ? JSON.stringify(opts.body) : undefined });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.error || `HTTP ${r.status}`);
  return j;
};

const state = { convs: [], cid: null, settings: null, pending: [], running: false, streamToken: 0, cur: null, limits: {}, view: "chat", editFrom: 0, sending: false, queue: [] };
const isMobile = () => matchMedia("(max-width: 760px)").matches;
const messagesEl = $("#messages");

// ------------------------------------------------------------------ rendering
function scrollDown(force) {
  const near = messagesEl.scrollHeight - messagesEl.scrollTop - messagesEl.clientHeight < 160;
  if (force || near) messagesEl.scrollTop = messagesEl.scrollHeight;
}

const MENU_ICON = '<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M4 7h16M4 12h16M4 17h16"/></svg>';
const dlUrl = (u) => u + (u.includes("?") ? "&" : "?") + "download=1";
function fileNameOf(m) { return (m.name || decodeURIComponent((m.url.split("ref=")[1] || "file").split("%3A").pop())).split("/").pop() || "file"; }
function downloadMedia(m) { const a = el("a"); a.href = dlUrl(m.url); a.download = fileNameOf(m); document.body.appendChild(a); a.click(); a.remove(); }
function mediaNode(m) {
  const w = el("div", "mwrap " + (["image", "video", "audio"].includes(m.kind) ? m.kind : "file"));
  if (m.kind === "image") { const i = el("img"); i.src = m.url; i.loading = "lazy"; i.alt = m.name || ""; i.onclick = () => openLightbox(m.url, i); w.appendChild(i); }
  else if (m.kind === "video") { const v = el("video"); v.src = m.url; v.controls = true; v.loop = true; v.preload = "metadata"; w.appendChild(v); }
  else if (m.kind === "audio") { const a = el("audio"); a.src = m.url; a.controls = true; w.appendChild(a); }
  else { const a = el("a", "filechip", `📄 ${esc(m.name || "file")}`); a.href = dlUrl(m.url); a.download = fileNameOf(m); w.appendChild(a); return w; }
  const b = el("button", "mmenu", MENU_ICON); b.type = "button"; b.title = "Download or open"; b.setAttribute("aria-label", "Media menu");
  b.onclick = (e) => { e.stopPropagation(); showMenu(b, [{ value: "dl", label: "Download" }, { value: "open", label: "Open in new tab" }], null, (v) => { if (v === "dl") downloadMedia(m); else window.open(m.url, "_blank", "noopener"); }); };
  w.appendChild(b);
  return w;
}
function mediaBlock(items) {
  const d = el("div", "media");
  items.forEach((m) => d.appendChild(mediaNode(m)));
  return d;
}
const REDUCED = matchMedia("(prefers-reduced-motion: reduce)");
// FLIP: transform that maps the lightbox image's final box onto the source thumbnail's box.
function flipFrom(img, src) {
  const a = src.getBoundingClientRect(), b = img.getBoundingClientRect();
  if (!a.width || !b.width) return null;
  return `translate(${a.left - b.left}px, ${a.top - b.top}px) scale(${a.width / b.width}, ${a.height / b.height})`;
}
function closeLightbox(lb, src) {
  const img = lb.querySelector("img"); lb.classList.remove("zoomed");
  const done = () => { lb.hidden = true; lb.style.backgroundColor = ""; if (src) src.style.visibility = ""; };
  const visible = src && src.isConnected && src.getBoundingClientRect().width && !REDUCED.matches;
  const t = visible && img && flipFrom(img, src);
  lb.animate([{ backgroundColor: "rgba(0,0,0,.8)" }, { backgroundColor: "rgba(0,0,0,0)" }], { duration: 220, easing: "ease", fill: "forwards" });
  if (t) img.animate([{ transform: "none", borderRadius: "0px" }, { transform: t, borderRadius: "12px" }], { duration: 260, easing: "cubic-bezier(.2,.8,.2,1)", fill: "forwards" }).onfinish = done;
  else if (img) img.animate([{ opacity: 1 }, { opacity: 0 }], { duration: 180, fill: "forwards" }).onfinish = done;
  else done();
}
function openLightbox(url, src) {
  const lb = $("#lightbox"); lb.getAnimations().forEach((x) => x.cancel()); lb.innerHTML = ""; const i = el("img"); i.src = url; lb.appendChild(i); lb.hidden = false;
  lb.classList.remove("zoomed");
  const play = () => {
    if (REDUCED.matches) return;
    lb.animate([{ backgroundColor: "rgba(0,0,0,0)" }, { backgroundColor: "rgba(0,0,0,.8)" }], { duration: 220, easing: "ease" });
    const t = src && flipFrom(i, src);
    if (t) { i.animate([{ transform: t, borderRadius: "12px" }, { transform: "none", borderRadius: "0px" }], { duration: 280, easing: "cubic-bezier(.2,.8,.2,1)" }); src.style.visibility = "hidden"; }
    else i.animate([{ opacity: 0, transform: "scale(.96)" }, { opacity: 1, transform: "none" }], { duration: 200 });
  };
  if (i.complete) play(); else i.onload = play;
  let last = 0, timer = null;
  lb.onclick = (e) => {
    const now = Date.now();
    if (now - last < 300) {  // double tap/click: toggle zoom around the tapped point
      clearTimeout(timer); last = 0;
      const zoomed = lb.classList.toggle("zoomed");
      if (zoomed) { requestAnimationFrame(() => { lb.scrollLeft = (lb.scrollWidth - lb.clientWidth) * (e.clientX / innerWidth); lb.scrollTop = (lb.scrollHeight - lb.clientHeight) * (e.clientY / innerHeight); }); }
      else { lb.scrollLeft = 0; lb.scrollTop = 0; }
      return;
    }
    last = now;
    timer = setTimeout(() => { if (!lb.classList.contains("zoomed")) closeLightbox(lb, src); }, 300);
  };
}

function ensureAssistant() {
  if (!state.cur) {
    $("#empty")?.remove();
    const m = el("div", "msg assistant");
    state.cur = { root: m, bubble: null, text: "", think: null, thinkText: "", tools: {}, raf: 0 };
    messagesEl.appendChild(m);
  }
  return state.cur;
}

function renderBubble(c) {
  if (c.raf) return;
  c.raf = requestAnimationFrame(() => {
    c.raf = 0;
    if (c.bubble) { c.bubble.innerHTML = renderMarkdown(c.text); c.bubble.classList.toggle("cursor", c.streaming); scrollDown(); }
  });
}

function handleEvent(ev) {
  switch (ev.type) {
    case "user_message": refreshQueue(); return addUser(ev.message);
    case "memory_update": return addMemUpdate(ev.message);
    case "tools_update": return addToolsUpdate(ev.message);
    case "model_switch": state.cur = null; return addModelSwitch(ev.message);
    case "assistant_start": {
      const c = ensureAssistant();
      c.bubble = null; c.text = ""; c.think = null; c.thinkText = ""; c.streaming = true;
      break;
    }
    case "reasoning": {
      const c = ensureAssistant();
      if (!c.think) {
        c.think = el("details", "think", `<summary><span class="tic"><svg class="g-main" viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="1.6"/><ellipse cx="12" cy="12" rx="9" ry="3.8"/><ellipse cx="12" cy="12" rx="9" ry="3.8" transform="rotate(60 12 12)"/><ellipse cx="12" cy="12" rx="9" ry="3.8" transform="rotate(120 12 12)"/></svg><svg class="g-chev" viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M6 9l6 6 6-6"/></svg></span><span class="tlabel">Think</span><span class="tsnip brief"></span></summary><div class="body"></div>`); if (state.settings?.expand_reasoning) c.think.open = true;
        c.root.appendChild(c.think);
      }
      c.thinkText += ev.delta; $(".body", c.think).textContent = c.thinkText; $(".tsnip", c.think).textContent = c.thinkText.trim().split("\n")[0];
      scrollDown(); break;
    }
    case "text": {
      const c = ensureAssistant();
      if (!c.bubble) { c.bubble = el("div", "bubble cursor"); c.root.appendChild(c.bubble); }
      c.text += ev.delta; renderBubble(c); break;
    }
    case "tool_call": {
      const c = ensureAssistant();
      if (c.bubble) c.bubble.classList.remove("cursor");
      const d = el("details", "tool"); if (state.settings?.expand_tool_calls) d.open = true;
      d.innerHTML = `<summary><span class="tic"><svg class="g-main" viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M5 8l5 4-5 4"/><path d="M12 17h7"/></svg><svg class="g-chev" viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M6 9l6 6 6-6"/></svg></span><span class="tname">${esc(ev.name)}</span><span class="brief">${esc(brief(ev.args))}</span><span class="st">running…</span></summary>
        <div class="body"><div class="args">${esc(JSON.stringify(ev.args, null, 2))}</div><div class="res"></div></div>
        <div class="progress-label"></div><div class="progressbar" hidden><div></div></div>`;
      c.root.appendChild(d); c.tools[ev.id] = d; scrollDown(); break;
    }
    case "tool_progress": {
      const d = state.cur?.tools[ev.id]; if (!d) break;
      const lab = $(".progress-label", d), bar = $(".progressbar", d);
      let t = ev.stage === "queued" ? "Queued…" : ev.stage === "starting" ? "Starting…" : `Running${ev.title ? ": " + ev.title : ""}`;
      const tv = ev.total_max ? ev.total_value : ev.value, tm = ev.total_max || ev.max;   // overall across all stages when known
      if (ev.max) { t += ev.total_max ? ` — step ${tv}/${tm} overall (stage ${ev.value}/${ev.max})` : ` — step ${ev.value}/${ev.max}`; bar.hidden = false; $("div", bar).style.width = `${(100 * tv) / tm}%`; }
      lab.textContent = t;
      const st = $(".st", d); if (st && !d.classList.contains("ok") && !d.classList.contains("err")) st.textContent = ev.max ? `${tv} of ${tm}` : ev.stage === "queued" ? "queued…" : "running…";
      break;
    }
    case "tool_result": {
      const c = ensureAssistant();
      const d = c.tools[ev.id];
      if (d) {
        d.classList.add(ev.is_error ? "err" : "ok");
        $(".st", d).textContent = ev.is_error ? "error" : `${ev.seconds ?? ""}s`;
        $(".res", d).textContent = ev.text.slice(0, 4000);
        $(".progress-label", d).remove(); $(".progressbar", d).remove();
        if (ev.display?.length) {
          if (state.settings?.embed_in_tools !== false) $(".body", d).appendChild(mediaBlock(ev.display));
          else c.root.appendChild(mediaBlock(ev.display));
        }
        if (ev.present?.length) {
          // Results sit side by side and wrap; back-to-back display_result calls share one row instead of stacking.
          let blk = c.root.lastElementChild;
          if (!blk?.classList.contains("presented")) { blk = el("div", "media presented"); c.root.appendChild(blk); }
          ev.present.forEach((p) => {
            const item = el("figure", "pitem"); item.appendChild(mediaNode(p));
            if (p.caption) item.appendChild(el("figcaption", "pcap", esc(p.caption)));
            blk.appendChild(item);
          });
        }
      }
      scrollDown(); break;
    }
    case "assistant_end": {
      const c = state.cur; if (!c) break;
      c.streaming = false; if (c.bubble) { c.bubble.classList.remove("cursor"); c.bubble.innerHTML = renderMarkdown(c.text); }
      if (ev.usage && ev.usage.input !== undefined) setMetrics(ev.usage);
      break;
    }
    case "error": {
      state.cur = null;
      const m = el("div", "msg error"); m.appendChild(el("div", "bubble", esc(ev.message))); messagesEl.appendChild(m); scrollDown(true); break;
    }
    case "status": { $("#status-note")?.remove(); if (ev.text) { const n = el("div", "compact-note", esc(ev.text)); n.id = "status-note"; messagesEl.appendChild(n); scrollDown(true); } break; }
    case "compaction": addCompaction(ev.text); break;
    case "done": $("#status-note")?.remove(); settleRun(); state.cur = null; markFinals(); refreshQueue(); break;
  }
}
// An error noticed by this page (a failed upload, a refused edit...). Unlike the server's "error" event it is not part of the
// reply being streamed, so what follows keeps going into the same message.
function clientError(message) { const cur = state.cur; handleEvent({ type: "error", message }); state.cur = cur; }
// The run is over: nothing is in progress any more, whatever its last event was (Stop ends a reply without an "end" event).
function settleRun() {
  if (state.cur) state.cur.streaming = false;
  messagesEl.querySelectorAll(".bubble.cursor").forEach((b) => b.classList.remove("cursor"));
  messagesEl.querySelectorAll("details.tool:not(.ok):not(.err)").forEach((d) => {
    d.classList.add("err"); $(".st", d).textContent = "stopped"; $(".progress-label", d)?.remove(); $(".progressbar", d)?.remove();
  });
}
const brief = (a) => { const v = a?.query ?? a?.name ?? a?.workflow ?? a?.path ?? a?.url ?? a?.class_type ?? a?.folder ?? ""; return typeof v === "string" ? v.slice(0, 70) : ""; };

function addCompaction(text) {
  const d = el("div", "compaction", '<span class="line"></span><button type="button" title="Show the summary">Compacted</button><span class="line"></span>');
  $("button", d).onclick = () => { $("#compact-text").textContent = text || ""; $("#compact-dialog").showModal(); };
  messagesEl.appendChild(d); scrollDown(true);
}
function addUser(m) {
  $("#empty")?.remove(); state.cur = null;
  const w = el("div", "msg user");
  if (m.attachments?.length) w.appendChild(mediaBlock(m.attachments.map((a) => ({ kind: a.kind, url: a.url, name: a.name }))));
  if (m.text) w.appendChild(el("div", "bubble", renderMarkdown(m.text)));
  w.dataset.mid = m.id || ""; w._msg = m;
  attachActions(w, "user", () => m.text || "");
  messagesEl.appendChild(w); scrollDown(true);
}

// ---- per-message actions: hover icons on desktop, long-press drop-down on mobile
const ICON = {
  copy: '<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="9" y="9" width="11" height="11" rx="2"/><path d="M5 15V6a2 2 0 0 1 2-2h9"/></svg>',
  edit: '<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M12 20h9"/><path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4Z"/></svg>',
  fork: '<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="6" cy="5" r="2.2"/><circle cx="6" cy="19" r="2.2"/><circle cx="18" cy="8" r="2.2"/><path d="M6 7.2v9.6"/><path d="M18 10.2c0 3.5-3 4.3-6 4.6-2.6.3-5 .6-5.8 2.2"/></svg>',
  check: '<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12l5 5 9-10"/></svg>',
};
async function copyText(t) {
  try { await navigator.clipboard.writeText(t); }
  catch { const a = document.createElement("textarea"); a.value = t; document.body.appendChild(a); a.select(); try { document.execCommand("copy"); } catch {} a.remove(); }
}
function editMessage(w) {
  const m = w._msg; if (!m) return;
  if (!state.editFrom) { saveDraft(); state.editStash = { text: $("#input").value, pending: state.pending }; }   // the unsent draft comes back afterwards
  state.editFrom = m.id; state.pending = (m.attachments || []).map((a) => ({ id: a.id, name: a.name, kind: a.kind, preview: a.kind === "image" ? a.url : null }));
  renderPending(); const i = $("#input"); i.value = m.text || ""; autosize(); i.focus(); i.setSelectionRange(i.value.length, i.value.length);
  document.body.classList.add("editing");
}
// Leave edit mode (Escape, or switching to another chat or view): what was loaded into the composer for it goes, and the
// draft that was there before comes back.
function cancelEdit() {
  if (!state.editFrom) return;
  state.editFrom = 0; document.body.classList.remove("editing");
  const s = state.editStash || { text: "", pending: [] }; state.editStash = null;
  $("#input").value = s.text; state.pending = s.pending; renderPending(); autosize();
}
// Clone the chat up to this message into a new chat (an assistant reply keeps its whole turn) and open it.
async function forkFrom(w, kind) {
  let u = w;
  while (u && !u.classList.contains("user")) u = u.previousElementSibling;
  try {
    if (!state.cid || !u?.dataset.mid) throw new Error("This message can't be forked yet. Try again once the reply has finished.");
    const c = await api(`/conversations/${state.cid}/fork`, { method: "POST", body: { message_id: +u.dataset.mid, whole_turn: kind !== "user" } });
    await openConv(c.id);
    // A fork that ends on your own message has no reply yet: load it into the composer so it can be sent (or changed first).
    if (kind === "user" && state.cid === c.id) { const last = [...messagesEl.querySelectorAll(".msg.user")].pop(); if (last) editMessage(last); }
  } catch (e) { clientError(e.message); }
}
function actionList(w, kind, getText) {
  const acts = [{ k: "copy", label: "Copy", run: (btn) => { copyText(getText()); if (btn) { btn.innerHTML = ICON.check; setTimeout(() => (btn.innerHTML = ICON.copy), 1200); } } }];
  if (kind === "user") acts.push({ k: "edit", label: "Edit", run: () => editMessage(w) });
  acts.push({ k: "fork", label: "Fork conversation", run: () => forkFrom(w, kind) });
  return acts;
}
function attachActions(w, kind, getText) {
  const bar = el("div", "msg-actions");
  actionList(w, kind, getText).forEach((a) => {
    const b = el("button", "", ICON[a.k]); b.title = a.label; b.setAttribute("aria-label", a.label);
    b.onclick = (e) => { e.stopPropagation(); a.run(b); };
    bar.appendChild(b);
  });
  w.appendChild(bar);
  // long press (touch) -> drop-down menu
  let timer = 0, sx = 0, sy = 0;
  const cancel = () => { clearTimeout(timer); timer = 0; };
  w.addEventListener("touchstart", (e) => {
    if (e.touches.length !== 1 || e.target.closest("a, video, audio, button, input")) return;
    sx = e.touches[0].clientX; sy = e.touches[0].clientY;
    timer = setTimeout(() => { timer = 0; navigator.vibrate?.(15); openMsgMenu(w, kind, getText, sx, sy); }, 500);
  }, { passive: true });
  w.addEventListener("touchmove", (e) => { if (timer && Math.hypot(e.touches[0].clientX - sx, e.touches[0].clientY - sy) > 10) cancel(); }, { passive: true });
  w.addEventListener("touchend", cancel); w.addEventListener("touchcancel", cancel);
  w.addEventListener("contextmenu", (e) => { if (isMobile()) e.preventDefault(); });
}
function openMsgMenu(w, kind, getText, x, y) {
  closeMsgMenu();
  const m = el("div", "ctx-menu");
  actionList(w, kind, getText).forEach((a) => {
    const b = el("button", "", ICON[a.k] + `<span>${a.label}</span>`);
    b.onclick = () => { closeMsgMenu(); a.run(null); };
    m.appendChild(b);
  });
  document.body.appendChild(m);
  const r = m.getBoundingClientRect();
  m.style.left = Math.max(8, Math.min(x - r.width / 2, innerWidth - r.width - 8)) + "px";
  m.style.top = Math.max(8, Math.min(y + 8, innerHeight - r.height - 8)) + "px";
  // Close on an outside press only: a press on the menu itself must survive until its click fires, otherwise the
  // menu is removed on pointerdown and the click lands on whatever is behind it.
  const outside = (e) => { if (e.target.closest(".ctx-menu")) return; document.removeEventListener("pointerdown", outside, true); closeMsgMenu(); e.preventDefault(); e.stopPropagation(); };
  setTimeout(() => document.addEventListener("pointerdown", outside, true), 0);
  // The finger that opened the menu lifts right after: swallow that click and any ghost click for a moment.
  const swallow = (e) => { if (!e.target.closest(".ctx-menu")) { e.preventDefault(); e.stopPropagation(); } };
  document.addEventListener("click", swallow, true);
  setTimeout(() => document.removeEventListener("click", swallow, true), 450);
}
function closeMsgMenu() { document.querySelectorAll(".ctx-menu").forEach((n) => n.remove()); }
// The final response of each turn (the last text bubble before the next user message) gets copy actions.
function markFinals() {
  messagesEl.querySelectorAll(".msg.assistant").forEach((w) => { w.classList.remove("final"); w.querySelector(":scope > .msg-actions")?.remove(); });
  let last = null;
  const flush = () => {
    const w = last; last = null;   // the getter runs later, on click: it must not read the loop variable
    if (w && w.textContent.trim()) { w.classList.add("final"); attachActions(w, "assistant", () => [...w.querySelectorAll(":scope > .bubble")].pop().innerText); }
  };
  for (const n of messagesEl.children) {
    if (n.classList.contains("user")) flush();
    else if (n.classList.contains("assistant") && n.querySelector(":scope > .bubble")) last = n;
  }
  flush();
}

// After opening a chat, stay at the bottom while lazy media loads and changes the layout height.
function pinBottom() {
  const jump = () => { messagesEl.style.scrollBehavior = "auto"; messagesEl.scrollTop = messagesEl.scrollHeight; messagesEl.style.scrollBehavior = ""; };
  jump();
  let active = true;
  const onLoad = () => active && jump();
  messagesEl.addEventListener("load", onLoad, true);
  messagesEl.addEventListener("loadedmetadata", onLoad, true);
  const stop = () => { active = false; messagesEl.removeEventListener("load", onLoad, true); messagesEl.removeEventListener("loadedmetadata", onLoad, true); };
  setTimeout(stop, 4000);
  messagesEl.addEventListener("wheel", stop, { once: true, passive: true });
  messagesEl.addEventListener("touchmove", stop, { once: true, passive: true });
}

function addToolsUpdate(m) {
  const wrap = el("div", "msg assistant");
  const d = el("details", "tool review ok");
  const n = (m.added || []).length + (m.changed || []).length + (m.removed || []).length;
  d.innerHTML = `<summary><span class="tic"><svg class="g-main" viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M5 8l5 4-5 4"/><path d="M12 17h7"/></svg><svg class="g-chev" viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M6 9l6 6 6-6"/></svg></span><span class="tname">Updated Tools</span><span class="brief">${n} change${n === 1 ? "" : "s"} since the assistant last saw them</span></summary><div class="body"></div>`;
  const body = $(".body", d);
  const row = (html) => body.appendChild(el("div", "res", html));
  (m.added || []).forEach((x) => row(`<b>Added</b> ${esc(x.name)}<br><span class="muted">${esc(x.description || "")}</span>`));
  (m.changed || []).forEach((x) => row(`<b>Changed</b> ${esc(x.name)}<br><span class="muted">${esc(x.description || "")}</span>`));
  (m.removed || []).forEach((x) => row(`<b>Removed</b> ${esc(x.name)}`));
  wrap.appendChild(d); $("#empty")?.remove(); messagesEl.appendChild(wrap); scrollDown();
}

// Informational only (never sent to the model): the user changed this chat's model while it was working.
function addModelSwitch(m) {
  const wrap = el("div", "msg assistant");
  const d = el("div", "tool review ok");
  d.innerHTML = `<summary style="display:flex;align-items:center;gap:8px;padding:6px 10px"><span class="tic"><svg class="g-main" viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M7 7h11l-3-3"/><path d="M17 17H6l3 3"/></svg></span><span class="tname">Model Switched</span><span class="brief">${esc(m.from)} → ${esc(m.to)}</span></summary>`;
  wrap.appendChild(d); $("#empty")?.remove(); messagesEl.appendChild(wrap); scrollDown();
}

function addMemUpdate(m) {
  const wrap = el("div", "msg assistant");
  const d = el("details", "tool review ok");
  const n = (m.added || []).length + (m.updated || []).length + (m.removed || []).length;
  d.innerHTML = `<summary><span class="tic"><svg class="g-main" viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M5 8l5 4-5 4"/><path d="M12 17h7"/></svg><svg class="g-chev" viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M6 9l6 6 6-6"/></svg></span><span class="tname">Updated Memories</span><span class="brief">${n} change${n === 1 ? "" : "s"} since the assistant last saw them</span></summary><div class="body"></div>`;
  const body = $(".body", d);
  const row = (html) => body.appendChild(el("div", "res", html));
  (m.added || []).forEach((x) => row(`<b>Added</b> [${esc(x.id)}] ${esc(x.text)}`));
  (m.updated || []).forEach((x) => row(`<b>Updated</b> [${esc(x.id)}] ${esc(x.text)}<br><span class="muted">was: ${esc(x.old_text)}</span>`));
  (m.removed || []).forEach((x) => row(`<b>Removed</b> [${esc(x.id)}] ${esc(x.text)}`));
  wrap.appendChild(d); $("#empty")?.remove(); messagesEl.appendChild(wrap); scrollDown();
}

function addReview(m) {
  const wrap = el("div", "msg assistant");
  const d = el("details", "tool review " + (m.status === "running" ? "" : m.status === "done" ? "ok" : "err"));
  d.dataset.rid = m.id;
  const st = m.status === "running" ? "reviewing…" : m.status === "done" ? `${m.seconds ?? ""}s` : m.status;
  const n = (m.actions || []).length;
  const brief = m.status === "running" ? "looking for lessons and preferences" : n ? `${n} memory change${n > 1 ? "s" : ""}` : "nothing to save";
  d.innerHTML = `<summary><span class="tic"><svg class="g-main" viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M5 8l5 4-5 4"/><path d="M12 17h7"/></svg><svg class="g-chev" viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M6 9l6 6 6-6"/></svg></span><span class="tname">Memory auto review</span><span class="brief">${esc(brief)}</span><span class="st">${esc(st)}</span></summary><div class="body"></div>`;
  const body = $(".body", d);
  body.appendChild(el("div", "args", `Reviewer model: ${esc(m.model || "?")} · ${m.memories_seen ?? 0} existing memories shown`));
  (m.steps || []).forEach((s, i) => {
    const blk = el("div", "res");
    if (s.text) blk.appendChild(el("div", "", `<b>Response ${i + 1}:</b> ` + esc(s.text)));
    (s.calls || []).forEach((c) => blk.appendChild(el("div", c.is_error ? "err" : "", `<b>Action:</b> ${esc(c.name)} ${esc(JSON.stringify(c.args))}<br>→ ${esc(c.result || "")}`)));
    if (!s.text && !(s.calls || []).length) blk.appendChild(el("div", "", `<b>Response ${i + 1}:</b> (no changes)`));
    body.appendChild(blk);
  });
  if (m.error) body.appendChild(el("div", "res err", esc(m.error)));
  if (m.status === "timeout") body.appendChild(el("div", "res err", "Stopped: the reviewer timed out."));
  wrap.appendChild(d);
  const prev = messagesEl.querySelector(`details[data-rid="${m.id}"]`);
  if (prev) { d.open = prev.open; prev.closest(".msg").replaceWith(wrap); } else { $("#empty")?.remove(); messagesEl.appendChild(wrap); }
  scrollDown();
}

// Background reviews run while the chat is idle: refresh the open chat when a review appears or changes.
const reviewSigOf = (msgs) => (msgs || []).filter((m) => m.role === "review").map((m) => m.id + m.status + (m.steps || []).length).join("|");
setInterval(async () => {
  if (!state.cid || state.running || document.hidden) return;
  try {
    const cid = state.cid, c = await api(`/conversations/${cid}`);
    if (c.running || cid !== state.cid || state.running) return;   // the user moved on while this was loading
    const sig = reviewSigOf(c.messages);
    if (state.reviewSig === sig) return;   // compared with what is on screen (set when the chat was drawn), not with the first poll
    state.reviewSig = sig;
    for (const m of c.messages) if (m.role === "review") addReview(m);
  } catch (e) {}
}, 4000);

function replayPersisted(msgs) {
  messagesEl.innerHTML = ""; state.cur = null;
  if (!msgs.length) { messagesEl.appendChild(emptyState()); return; }
  for (const m of msgs) {
    if (m.role === "user") addUser(m);
    else if (m.role === "assistant") {
      handleEvent({ type: "assistant_start" });
      if (m.reasoning) handleEvent({ type: "reasoning", delta: m.reasoning });
      if (m.text) handleEvent({ type: "text", delta: m.text });
      (m.tool_calls || []).forEach((c) => handleEvent({ type: "tool_call", ...c }));
      handleEvent({ type: "assistant_end", usage: m.usage });
    } else if (m.role === "tool") handleEvent({ type: "tool_result", id: m.tool_call_id, text: m.text || "", is_error: m.is_error, display: m.display, present: m.present, seconds: m.seconds });
    else if (m.role === "summary") addCompaction(m.text);
    else if (m.role === "review") { state.cur = null; addReview(m); }
    else if (m.role === "memory_update") { state.cur = null; addMemUpdate(m); }
    else if (m.role === "tools_update") { state.cur = null; addToolsUpdate(m); }
    else if (m.role === "model_switch") { state.cur = null; addModelSwitch(m); }
    else if (m.role === "error") { state.cur = null; handleEvent({ type: "error", message: m.text }); }
  }
  state.cur = null; markFinals();
  messagesEl.querySelectorAll("video").forEach((v) => { v.pause(); });
  scrollDown(true);
}

function emptyState() {
  const e = el("div"); e.id = "empty";
  e.innerHTML = `<h1>What would you like to create?</h1><p>Describe it in plain words. I'll pick the workflow, settings and models, run it on your ComfyUI, and show you the result.</p>
    <div class="suggestions"><button data-s="Make a cinematic photo of a lighthouse on a stormy coast at sunset">🖼️ A cinematic lighthouse photo</button>
    <button data-s="Make a 5 second video of a paper boat sailing down a rainy street">🎬 A short video clip</button>
    <button data-s="What image and video models do I have installed, and what are they good at?">📦 What can my setup do?</button></div>`;
  if (state.settings?.auto_suggestions !== false) api("/suggestions").then((items) => {
    if (!items.length || !e.isConnected) return;
    $(".suggestions", e).innerHTML = items.map((i) => `<button data-s="${esc(i.prompt)}" title="${esc(i.prompt)}">✨ ${esc(i.label)}</button>`).join("");
  }).catch(() => {});
  return e;
}
messagesEl.addEventListener("click", (e) => { const b = e.target.closest("[data-s]"); if (b) { $("#input").value = b.dataset.s; send(); } });

// ------------------------------------------------------------------ metrics
const fmtN = (n) => (n >= 10000 ? (n / 1000).toFixed(0) + "k" : n >= 1000 ? (n / 1000).toFixed(1) + "k" : String(n));
function setMetrics(u) {
  const set = (k, v, show = true) => { const e = document.querySelector(`#metrics [data-m=${k}]`); if (!e) return; e.hidden = !show; $("b", e).textContent = v; };
  const has = (v) => v !== undefined && v !== null;
  const ep = state.settings?.endpoints?.find((e) => e.id === $("#endpoint-select").value);
  set("in", u && has(u.input) ? fmtN(u.input) : "—"); set("out", u && has(u.output) ? fmtN(u.output) : "—");
  set("tps", u && has(u.tps) ? u.tps.toFixed(1) : "—"); set("ttft", u && has(u.ttft) ? u.ttft.toFixed(2) + "s" : "—");
  set("time", u && has(u.seconds) ? u.seconds.toFixed(1) + "s" : "—");
  set("cached", u && u.cached && u.input ? "Cache hit " + Math.min(100, Math.round((u.cached / u.input) * 100)) + "%" : "—", !!(u && u.cached)); set("reasoning", u && u.reasoning ? fmtN(u.reasoning) : "—", !!(u && u.reasoning));
  if (ep && !+ep.context_window && !(ep.id in state.limits)) {   // unset in settings: ask the server what the model reports
    state.limits[ep.id] = 0;
    api(`/endpoint-limits?id=${encodeURIComponent(ep.id)}`).then((r) => { state.limits[ep.id] = r.context_window || 0; if (state.lastUsage) setMetrics(state.lastUsage); }).catch(() => { delete state.limits[ep.id]; });
  }
  const win = +ep?.context_window || state.limits[ep?.id] || 0;
  set("ctx", u && has(u.input) && win ? Math.min(100, Math.round(((u.input + (u.output || 0)) / win) * 100)) + "%" : "—");
  const c = $("#metrics .ctx"); const pct = win && u && has(u.input) ? Math.min(100, ((u.input + (u.output || 0)) / win) * 100) : 0; c.style.setProperty("--p", pct + "%"); c.title = win && u?.input ? `Context used: ${fmtN(u.input + (u.output || 0))} of ${fmtN(win)} tokens` : "Context window used";
  state.lastUsage = u || null;
}

// ------------------------------------------------------------------ conversations
if ("serviceWorker" in navigator) navigator.serviceWorker.register("/simple/sw.js", { scope: "/simple/" }).catch(() => {});
const ui = { sort: localStorage.getItem("fd.sort") || "recent", running: false, archived: localStorage.getItem("fd.archived") === "1" };
const setTitle = (t) => { document.title = t ? `${t} · ComfyUI` : "ComfyUI"; const m = document.querySelector("#m-title"); if (m) m.textContent = t || "ComfyUI"; };
async function refreshList() {
  state.convs = await api("/conversations");
  const list = $("#conv-list"); list.innerHTML = "";
  const q = ($("#search-input").value || "").toLowerCase();
  let convs = state.convs.filter((c) => (!q || c.title.toLowerCase().includes(q)) && (!ui.running || c.running) && (ui.archived || !c.archived));
  if (ui.sort === "oldest") convs = [...convs].reverse();
  else if (ui.sort === "alpha") convs = [...convs].sort((a, b) => a.title.localeCompare(b.title));
  convs = [...convs.filter((c) => c.pinned), ...convs.filter((c) => !c.pinned)];
  const nPinned = convs.filter((c) => c.pinned).length;
  for (const [i, c] of convs.entries()) {
    if (nPinned && i === nPinned) list.appendChild(el("div", "pin-sep"));
    const row = el("div", "conv" + (c.id === state.cid ? " active" : "") + (c.archived ? " archived" : ""));
    row.title = c.title;
    row.innerHTML = `<span class="name">${c.pinned ? '<svg class="pinned-ic" viewBox="0 0 24 24" fill="currentColor" aria-label="Pinned"><path d="M16 3a1 1 0 0 1 .7 1.7L16 5.4V10l2.6 3.6a1 1 0 0 1-.8 1.6H13v5.2a1 1 0 0 1-2 0v-5.2H6.2a1 1 0 0 1-.8-1.6L8 10V5.4l-.7-.7A1 1 0 0 1 8 3z"/></svg>' : ""}${esc(c.title)}</span>${c.running ? '<span class="busy"></span>' : ""}<button class="x" title="Options">⋮</button>`;
    row.onclick = () => openConv(c.id);
    const rename = async () => { const t = prompt("Rename chat", c.title); if (t) { await api(`/conversations/${c.id}`, { method: "PATCH", body: { title: t } }); refreshList(); if (c.id === state.cid) setTitle(t); } };
    const del = async () => { if (!confirm(`Delete "${c.title}"?`)) return; await api(`/conversations/${c.id}`, { method: "DELETE" }); if (c.id === state.cid) newChat(); else refreshList(); };
    row.ondblclick = rename;
    $(".x", row).onclick = (e) => {
      e.stopPropagation(); document.querySelectorAll(".conv-menu").forEach((m) => m.remove());
      const m = el("div", "conv-menu"); m.innerHTML = '<div class="split"><button class="ren">Rename</button><button class="auto" title="Auto rename with AI" aria-label="Auto rename with AI">✨</button></div><button class="pin">' + (c.pinned ? "Unpin" : "Pin") + '</button><button class="arch">' + (c.archived ? "Unarchive" : "Archive") + '</button><button class="del">Delete</button>';
      $(".pin", m).onclick = async () => { m.remove(); await api(`/conversations/${c.id}`, { method: "PATCH", body: { pinned: !c.pinned } }); refreshList(); };
      $(".arch", m).onclick = async () => { m.remove(); await api(`/conversations/${c.id}`, { method: "PATCH", body: { archived: !c.archived } }); refreshList(); };
      const r = e.currentTarget.getBoundingClientRect(); m.style.left = r.left + "px"; m.style.top = r.bottom + 4 + "px";
      $(".ren", m).onclick = () => { m.remove(); rename(); };
      $(".auto", m).onclick = async () => {
        m.remove(); row.classList.add("renaming");
        try { const r = await api(`/conversations/${c.id}/auto-rename`, { method: "POST", body: { endpoint_id: state.settings.active_endpoint } }); if (c.id === state.cid) setTitle(r.title); }
        catch (err) { alert(err.message); }
        refreshList();
      }; $(".del", m).onclick = () => { m.remove(); del(); };
      document.body.appendChild(m); setTimeout(() => document.addEventListener("click", () => m.remove(), { once: true }));
    };
    list.appendChild(row);
  }
}

// ---- unsent input drafts, one per conversation ("new" = the not-yet-created chat); kept in localStorage so refreshes keep them
const draftKey = (cid) => "fd.draft." + (cid || "new");
const draftFiles = new Map();   // files attached to each chat's unsent draft (until the page is reloaded)
let draftTimer = 0;
function saveDraft() {
  clearTimeout(draftTimer); draftTimer = 0;
  if (state.view !== "chat" || state.editFrom) return;
  const v = $("#input").value, k = draftKey(state.cid);
  try { v.trim() ? localStorage.setItem(k, v) : localStorage.removeItem(k); } catch {}
  state.pending.length ? draftFiles.set(k, state.pending) : draftFiles.delete(k);
}
function loadDraft(cid) {
  let v = ""; try { v = localStorage.getItem(draftKey(cid)) || ""; } catch {}
  $("#input").value = v; state.pending = draftFiles.get(draftKey(cid)) || []; renderPending(); autosize(); syncQueueBtn();
}
$("#input").addEventListener("input", () => { clearTimeout(draftTimer); draftTimer = setTimeout(saveDraft, 400); });
window.addEventListener("pagehide", saveDraft);
document.addEventListener("visibilitychange", () => { if (document.hidden) saveDraft(); });

function newChat() {
  cancelEdit(); saveDraft();
  showView("chat");
  state.cid = null; state.reviewSig = ""; state.streamToken++; state.cur = null; state.queue = []; setRunning(false);
  messagesEl.innerHTML = ""; messagesEl.appendChild(emptyState()); setMetrics(null); applyDefaultModel();
  setTitle(""); history.replaceState(null, "", location.pathname);
  loadDraft(null); refreshList(); $("#input").focus();
}

async function openConv(id) {
  // Nothing of the chat on screen is touched until the new one has arrived: if it cannot be loaded, the open chat (and a
  // reply it is streaming) carries on.
  const tok = (state.openToken = (state.openToken || 0) + 1), stream = state.streamToken;
  let c;
  try { c = await api(`/conversations/${id}`); }
  catch (e) { if (tok === state.openToken) { clientError(`Could not open that chat: ${e.message}`); refreshList().catch(() => {}); } return; }
  if (tok !== state.openToken || stream !== state.streamToken) return;   // another chat or view was opened meanwhile: that one wins
  cancelEdit(); saveDraft();
  state.streamToken++; showView("chat");
  state.reviewSig = reviewSigOf(c.messages); state.cid = id; loadDraft(id); setTitle(c.title); history.replaceState(null, "", `#${id}`);
  setMetrics(null);
  const sel = $("#endpoint-select");   // each chat remembers its own model
  if (c.endpoint_id && sel.value !== c.endpoint_id && [...sel.options].some((o) => o.value === c.endpoint_id)) { sel.value = c.endpoint_id; sel._dd?.sync(); }
  replayPersisted(c.messages);
  pinBottom();
  state.queue = c.queue || [];
  setRunning(c.running);
  if (c.running) streamRun(id, 0); else settleRun();
  refreshList().then(() => { if (state.cid === id) markSeen(); });
}

async function loadMemories() {
  const box = $("#mem-list"); const items = await api("/memories");
  box.innerHTML = items.length ? "" : '<p class="hint">No memories yet.</p>';
  for (const m of items) {
    const row = el("div", "mem-row", `<span>${esc(m.text)}</span><button type="button" class="icon-btn mem-edit" title="Edit">✎</button><button type="button" class="icon-btn mem-del" title="Remove">✕</button>`);
    $(".mem-del", row).onclick = async () => { await api(`/memories/${m.id}`, { method: "DELETE" }); loadMemories(); };
    $(".mem-edit", row).onclick = () => {
      row.classList.add("editing");
      row.innerHTML = `<textarea rows="3"></textarea><div class="mem-actions"><span class="mem-err"></span><button type="button" class="mem-cancel">Cancel</button><button type="button" class="mem-save">Save</button></div>`;
      const ta = $("textarea", row); ta.value = m.text; ta.style.height = Math.min(320, ta.scrollHeight + 4) + "px"; ta.focus();
      const save = async () => {
        const text = ta.value.trim();
        if (text === m.text) return loadMemories();
        try {
          await api(`/memories/${m.id}`, { method: "PATCH", body: { text } });
          loadMemories();
        } catch (e) { $(".mem-err", row).textContent = e.message; }
      };
      $(".mem-save", row).onclick = save; $(".mem-cancel", row).onclick = () => loadMemories();
      ta.onkeydown = (e) => { if (e.key === "Escape") { e.stopPropagation(); loadMemories(); } else if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); save(); } };
    };
    box.appendChild(row);
  }
}

function setRunning(r) {
  state.running = r;
  const b = $("#send-btn"); b.classList.toggle("stop", r); b.textContent = r ? "■" : "➤"; b.title = r ? "Stop" : "Send"; b.disabled = false;
  syncQueueBtn(); renderQueue();
}

// ---- messages sent while the assistant is working: queued (sent when it is done) or steering (sent after its current step)
const hasDraft = () => !!($("#input").value.trim() || state.pending.length);
function syncQueueBtn() { $("#queue-btn").hidden = !(state.running && hasDraft()); }
function renderQueue() {
  const box = $("#queue"); box.innerHTML = "";
  for (const q of state.queue || []) {
    const steer = q.mode === "steer" && state.running;
    const row = el("div", "qitem" + (steer ? " steer" : ""));
    const n = q.attachments?.length || 0;
    row.innerHTML = `<span class="qtag">${steer ? "Steering" : state.running ? "Queued" : "Not sent"}</span><span class="qtext">${esc(q.text || "")}${n ? ` <small>📎 ${n}</small>` : ""}</span>`
      + (steer ? "" : `<button type="button" class="qsteer">${state.running ? "Steer" : "Send now"}</button>`)
      + `<button type="button" class="qrm" title="Remove">✕</button>`;
    row.title = steer ? "Will be sent as soon as the current step finishes" : state.running ? "Will be sent when the assistant is done. Steer sends it after the current step instead." : "The assistant stopped before this was sent";
    const act = async (path, opts) => {
      const cid = state.cid;
      try {
        const r = await api(`/conversations/${cid}/queue/${q.id}${path}`, opts);
        if (cid !== state.cid) return;
        state.queue = r.queue; renderQueue();
        if (r.started) { setRunning(true); streamRun(cid, 0); }
      } catch (e) { clientError(e.message); }
    };
    $(".qrm", row).onclick = () => act("", { method: "DELETE" });
    const s = $(".qsteer", row); if (s) s.onclick = () => act("/steer", { method: "POST", body: { endpoint_id: $("#endpoint-select").value } });
    box.appendChild(row);
  }
}
async function refreshQueue() {
  const cid = state.cid; if (!cid) return;
  try { const r = await api(`/conversations/${cid}/queue`); if (cid === state.cid) { state.queue = r.queue; renderQueue(); } } catch {}
}

// Resolves when the tab is usable again. Several signals, because visibilitychange alone is missed after sleep, bfcache restores and some window switches.
const WAKE = ["visibilitychange", "pageshow", "focus", "online"];
function untilWake(ms) {
  return new Promise((res) => {
    const done = () => { WAKE.forEach((n) => (n === "visibilitychange" ? document : window).removeEventListener(n, done)); clearTimeout(t); res(); };
    WAKE.forEach((n) => (n === "visibilitychange" ? document : window).addEventListener(n, done));
    const t = setTimeout(done, ms);
  });
}
const STALL_MS = 40000;   // the server sends a keepalive every 15 s, so a longer silence means the connection is dead
async function streamRun(cid, from) {
  const token = ++state.streamToken;
  let n = from, finished = false, resync = false, run = "";
  while (token === state.streamToken && !finished && !resync) {
    const ac = new AbortController();
    const onHide = () => { if (document.hidden) ac.abort(); };
    let stall = 0;
    try {
      // Hidden tabs release their connection: browsers allow only ~6 per host, and idle SSE streams starve new page loads.
      while (document.hidden && token === state.streamToken) await untilWake(30000);
      if (token !== state.streamToken) return;
      document.addEventListener("visibilitychange", onHide);
      const alive = () => { clearTimeout(stall); stall = setTimeout(() => ac.abort(), STALL_MS); };
      alive();
      const r = await fetch(`/simple/api/conversations/${cid}/stream?from=${n}${run ? `&run=${run}` : ""}`, { signal: ac.signal, cache: "no-store" });
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      run = run || r.headers.get("X-Run-Id") || "";
      const reader = r.body.getReader(); const dec = new TextDecoder(); let buf = "";
      while (token === state.streamToken && !finished && !resync) {
        const { value, done } = await reader.read(); if (done) break;
        alive();
        buf += dec.decode(value, { stream: true });
        let idx;
        while ((idx = buf.indexOf("\n\n")) >= 0) {
          const chunk = buf.slice(0, idx); buf = buf.slice(idx + 2);
          const line = chunk.split("\n").find((l) => l.startsWith("data:")); if (!line) continue;
          const ev = JSON.parse(line.slice(5));
          if (token !== state.streamToken) return;
          if (ev.type === "resync") { resync = true; break; }
          n++;
          try { handleEvent(ev); } catch (e) { console.error(e); }
          if (ev.type === "done") { finished = true; }
        }
      }
      if (!finished && !resync) await new Promise((r) => setTimeout(r, 300));   // closed early: reconnect, but never in a tight loop
    } catch (e) {
      if (!(e?.name === "AbortError" && document.hidden)) await untilWake(1200);
    } finally {
      clearTimeout(stall); document.removeEventListener("visibilitychange", onHide); ac.abort();
    }
  }
  if (token !== state.streamToken) return;
  if (resync) return openConv(cid);   // the run we followed is gone or was replaced: reload the chat from the server
  setRunning(false);
  await refreshList();
  markSeen();
  if (finished && state.settings?.notify_done) notifyDone(cid);
}
// What the open chat looked like when we last rendered it, to notice changes made while the tab was away.
function markSeen() { const c = state.convs?.find((x) => x.id === state.cid); state.seen = c ? `${c.updated}` : undefined; }
let waking = false;
async function onWake() {
  if (document.hidden || waking) return;
  waking = true;
  try {
    await refreshList();
    const c = state.convs.find((x) => x.id === state.cid);
    if (!c || state.running) return;   // a running chat is handled by its own stream loop
    if (c.running || (state.seen !== undefined && state.seen !== `${c.updated}`)) await openConv(c.id);
  } catch (e) {} finally { waking = false; }
}
document.addEventListener("visibilitychange", onWake);
window.addEventListener("pageshow", (e) => { if (e.persisted) onWake(); });
window.addEventListener("online", onWake);
// Browsers only allow system notifications on HTTPS (or localhost) pages. Everywhere else we fall back to flagging the tab title.
const canNotify = () => window.isSecureContext && "Notification" in window;
let baseTitle = null;
function flagTitle(text) {
  if (!document.hidden) return;
  baseTitle = baseTitle ?? document.title; document.title = "✅ " + text;
  const clear = () => { if (baseTitle !== null) document.title = baseTitle; baseTitle = null; document.removeEventListener("visibilitychange", clear); };
  document.addEventListener("visibilitychange", clear);
}
async function notifyDone(cid) {
  const c = state.convs.find((x) => x.id === cid);
  const title = `Done: ${c?.title || "chat"}`;
  flagTitle(title);
  if (!canNotify() || Notification.permission !== "granted") return;
  const opts = { icon: "/simple/static/icon-192.png", tag: "fd-done-" + cid, data: { cid } };
  try {
    const reg = await navigator.serviceWorker?.getRegistration("/simple/");   // required on Android/Chrome, where `new Notification` is not allowed
    if (reg) { await reg.showNotification(title, opts); return; }
    const n = new Notification(title, opts);
    n.onclick = () => { window.focus(); if (state.cid !== cid) openConv(cid); n.close(); };
  } catch {}
}
function updateNotifyNote() {
  const n = $("#notify-note"); if (!n) return;
  const msg = !("Notification" in window) ? "This browser does not support notifications. The tab title will show ✅ when a chat finishes while you are on another tab."
    : !window.isSecureContext ? "Your browser only allows notifications on HTTPS pages (or localhost). This page is plain HTTP, so system notifications are blocked here; the tab title will show ✅ when a chat finishes while you are on another tab. Open ComfyUI through HTTPS (for example a reverse proxy or Tailscale) to get real notifications."
    : Notification.permission === "denied" ? "Notifications are blocked for this site in your browser settings. Allow them there, then reload."
    : Notification.permission === "default" ? "Your browser will ask for permission when you turn this on." : "";
  n.textContent = msg; n.hidden = !msg;
}
$("#set-notify").onchange = async (e) => { if (e.target.checked && canNotify() && Notification.permission === "default") await Notification.requestPermission(); updateNotifyNote(); };

// ------------------------------------------------------------------ sending
async function stop() { if (state.cid) await api(`/conversations/${state.cid}/cancel`, { method: "POST", body: {} }); }
async function send() {
  const input = $("#input"); const text = input.value.trim();
  if (state.pending.some((p) => p.uploading)) return;
  if (!text && !state.pending.length) return;
  if (!state.settings.endpoints.length) { openSettings(); return; }
  if (state.sending) return;   // a second Enter while the first request is still on its way
  state.sending = true;
  try {
    let created = false;
    if (!state.cid) {
      const c = await api("/conversations", { method: "POST", body: {} });
      state.cid = c.id; created = true; history.replaceState(null, "", `#${c.id}`);
    }
    const cid = state.cid, atts = state.pending.map((p) => p.id), editFrom = state.editFrom || 0;
    const res = await api(`/conversations/${cid}/messages`, { method: "POST", body: { text, attachments: atts, endpoint_id: $("#endpoint-select").value, ...(editFrom ? { edit_from: editFrom } : {}) } });
    // Only now that the server has the message: clear the composer (a failed send keeps the text and attachments).
    if (!editFrom) {   // (an edit leaves the chat's unsent draft alone)
      try { if (created) localStorage.removeItem(draftKey(null)); localStorage.removeItem(draftKey(cid)); } catch {}
      if (created) draftFiles.delete(draftKey(null)); draftFiles.delete(draftKey(cid));
    }
    if (cid !== state.cid) return;
    if (editFrom) {
      const from = messagesEl.querySelector(`.msg.user[data-mid="${editFrom}"]`);
      for (let n = from; n;) { const nx = n.nextElementSibling; n.remove(); n = nx; }
      cancelEdit();   // back to the draft that was in the composer before the edit
    } else { input.value = ""; autosize(); state.pending = []; renderPending(); }
    if (isMobile()) setComposerOpen(false);
    if (res?.queued) { state.queue = res.queue; renderQueue(); syncQueueBtn(); return; }   // the assistant is busy: the message waits
    setRunning(true); streamRun(state.cid, 0); setTimeout(() => { refreshList().then(() => { const c = state.convs.find((x) => x.id === state.cid); if (c) setTitle(c.title); }); }, 400);
  } catch (e) { clientError(e.message); }
  finally { state.sending = false; }
}

function autosize() { const t = $("#input"); t.style.height = "auto"; t.style.height = Math.min(t.scrollHeight, 200) + "px"; }
$("#input").addEventListener("input", () => { autosize(); syncQueueBtn(); });
$("#input").addEventListener("keydown", (e) => { 
  if (e.key === "Escape" && state.editFrom) { cancelEdit(); return; }
  if (e.key !== "Enter" || e.isComposing) return;
  if (isMobile()) return;   // mobile: Enter always inserts a newline (use the send button)
  const enterSends = state.settings?.send_on_enter !== false;
  if (enterSends ? !e.shiftKey : (e.ctrlKey || e.metaKey)) { e.preventDefault(); send(); }
});
// Mobile: focusing the input expands the composer to full screen; only the collapse button closes it (and blurs, so the keyboard hides).
const setComposerOpen = (open) => { document.body.classList.toggle("composer-open", open); if (!open) $("#input").blur(); };
$("#input").addEventListener("focus", () => { if (isMobile()) setComposerOpen(true); });
$("#collapse-btn").onclick = () => setComposerOpen(false);
const vv = window.visualViewport;
if (vv) { const fit = () => document.documentElement.style.setProperty("--vvh", vv.height + "px"); vv.addEventListener("resize", fit); fit(); }
$("#send-btn").onclick = () => (state.running ? stop() : send());
$("#queue-btn").onclick = send;
$("#new-chat").onclick = newChat;
const closeDrawer = () => $("#sidebar").classList.remove("open");
$("#m-menu").onclick = () => $("#sidebar").classList.add("open");
$("#side-backdrop").onclick = closeDrawer;
$("#sidebar").addEventListener("click", (e) => {
  if (!isMobile()) return;
  if (e.target.closest("#toggle-sidebar")) { closeDrawer(); return; }
  if (e.target.closest(".conv, #new-chat, .btn-lib, .side-link")) closeDrawer();
});
$("#toggle-sidebar").onclick = () => { if (isMobile()) return; const c = $("#sidebar").classList.toggle("collapsed"); localStorage.setItem("fd.collapsed", c ? "1" : ""); };
if (localStorage.getItem("fd.collapsed")) $("#sidebar").classList.add("collapsed");
$("#search-btn").onclick = () => {
  $("#sidebar").classList.remove("collapsed"); const i = $("#search-input"); i.hidden = !i.hidden;
  if (i.hidden) { i.value = ""; refreshList(); } else i.focus();
};
$("#search-input").oninput = () => refreshList();
$("#sort-btn").onclick = (e) => { e.stopPropagation(); $("#sort-menu").hidden = !$("#sort-menu").hidden; };
document.addEventListener("click", (e) => { if (!e.target.closest("#sort-menu")) $("#sort-menu").hidden = true; });
$("#sort-menu").onclick = (e) => {
  const b = e.target.closest("[data-sort]"); if (b) { ui.sort = b.dataset.sort; localStorage.setItem("fd.sort", ui.sort); $("#sort-menu").hidden = true; refreshList(); }
};
$("#filter-archived").checked = ui.archived;
$("#filter-archived").onchange = (e) => { ui.archived = e.target.checked; localStorage.setItem("fd.archived", ui.archived ? "1" : "0"); refreshList(); };
$("#filter-running").onchange = (e) => { ui.running = e.target.checked; refreshList(); };

// attachments
async function addFiles(files) {
  for (const f of files) {
    const p = { name: f.name, uploading: true, preview: f.type.startsWith("image/") ? URL.createObjectURL(f) : null };
    const list = state.pending;   // the chat's own list: the user may switch chats while this uploads
    list.push(p); renderPending();
    try {
      const fd = new FormData(); fd.append("file", f, f.name);
      const [r] = await api("/uploads", { method: "POST", body: fd });
      Object.assign(p, r, { uploading: false });
    } catch (e) { if (list.includes(p)) list.splice(list.indexOf(p), 1); clientError("Upload failed: " + e.message); }
    renderPending();
  }
}
function renderPending() {
  const box = $("#attach-preview"); box.innerHTML = "";
  state.pending.forEach((p) => {
    const a = el("div", "att" + (p.uploading ? " uploading" : ""));
    a.innerHTML = (p.preview ? `<img src="${p.preview}">` : p.kind === "video" ? "🎞️" : "📄") + `<span class="name">${esc(p.name)}</span><button class="rm" title="Remove">✕</button>`;
    $(".rm", a).onclick = () => { if (state.pending.includes(p)) state.pending.splice(state.pending.indexOf(p), 1); renderPending(); };
    box.appendChild(a);
  });
  syncQueueBtn();
}
$("#attach-btn").onclick = () => $("#file-input").click();
$("#file-input").onchange = (e) => { addFiles([...e.target.files]); e.target.value = ""; };
document.addEventListener("paste", (e) => { const fs = [...(e.clipboardData?.files || [])]; if (fs.length) { e.preventDefault(); addFiles(fs); } });
["dragenter", "dragover"].forEach((t) => document.addEventListener(t, (e) => { e.preventDefault(); document.body.classList.add("dragging"); }));
["dragleave", "drop"].forEach((t) => document.addEventListener(t, (e) => { e.preventDefault(); document.body.classList.remove("dragging"); }));
document.addEventListener("drop", (e) => addFiles([...e.dataTransfer.files]));


// ------------------------------------------------------------------ custom dropdowns (native popups are unreliable)
let openMenu = null;
function closeMenu() { if (openMenu) { openMenu.remove(); openMenu = null; } }
document.addEventListener("mousedown", (e) => { if (openMenu && !e.target.closest(".dd-menu, .dd-btn, .dd-chev")) closeMenu(); });
window.addEventListener("resize", closeMenu);
function showMenu(anchor, items, current, onPick) {
  closeMenu(); if (!items.length) return;
  const m = el("div", "dd-menu");
  for (const it of items) {
    const b = el("button", "dd-item" + (it.value === current ? " sel" : ""), esc(it.label)); b.type = "button";
    b.onmousedown = (e) => e.preventDefault();
    b.onclick = () => { closeMenu(); onPick(it.value); };
    m.appendChild(b);
  }
  (anchor.closest("dialog") || document.body).appendChild(m);
  const r = anchor.getBoundingClientRect(), mh = Math.min(m.scrollHeight, 280);
  m.style.minWidth = Math.max(r.width, 160) + "px"; m.style.left = r.left + "px"; m.style.maxHeight = "280px";
  const below = innerHeight - r.bottom, up = below < mh + 12 && r.top > below;
  m.style.top = up ? Math.max(8, r.top - mh - 4) + "px" : r.bottom + 4 + "px";
  m.querySelector(".sel")?.scrollIntoView({ block: "nearest" });
  openMenu = m;
}
// <select> -> button that opens our own menu (keeps the select as the source of truth)
function enhanceSelect(sel) {
  if (sel._dd) { sel._dd.sync(); return; }
  const b = el("button", "dd-btn " + (sel.id === "endpoint-select" ? "dd-inline" : "")); b.type = "button";
  const sync = () => { const o = sel.options[sel.selectedIndex]; b.innerHTML = `<span>${esc(o ? o.text : "")}</span><svg viewBox="0 0 24 24" width="12" height="12" fill="none" stroke="currentColor" stroke-width="2"><path d="M6 9l6 6 6-6"/></svg>`; };
  b.onclick = () => showMenu(b, [...sel.options].map((o) => ({ value: o.value, label: o.text })), sel.value, (v) => {
    sel.value = v; sync(); sel.dispatchEvent(new Event("input", { bubbles: true })); sel.dispatchEvent(new Event("change", { bubbles: true }));
  });
  sel.style.display = "none"; sel.after(b); sel._dd = { sync }; sync();
}
// <input list=...> -> text input with our own suggestion menu
function enhanceCombo(inp, getOptions) {
  inp.removeAttribute("list");
  const wrap = el("span", "dd-combo"); inp.before(wrap); wrap.appendChild(inp);
  const chev = el("button", "dd-chev", '<svg viewBox="0 0 24 24" width="12" height="12" fill="none" stroke="currentColor" stroke-width="2"><path d="M6 9l6 6 6-6"/></svg>'); chev.type = "button"; wrap.appendChild(chev);
  const open = (filter) => { const q = filter ? inp.value.toLowerCase() : ""; const opts = getOptions().filter((o) => !q || o.toLowerCase().includes(q));
    showMenu(inp, opts.map((o) => ({ value: o, label: o || "(none)" })), inp.value, (v) => { inp.value = v; inp.dispatchEvent(new Event("input", { bubbles: true })); }); };
  chev.onclick = () => (openMenu ? closeMenu() : open(false));
  inp.addEventListener("focus", () => open(false)); inp.addEventListener("input", () => { if (document.activeElement === inp) open(true); });
}

// ------------------------------------------------------------------ settings
let draft = null, epIndex = 0;
const EFFORTS = ["", "none", "minimal", "low", "medium", "high", "xhigh", "max"];

const applyWide = () => document.body.classList.toggle("wide-chat", !!state.settings?.wide_chat);
async function loadSettings(pick) {
  state.settings = await api("/settings"); applyWide();
  const sel = $("#endpoint-select");
  let want = pick || sel.value;   // the open chat stays on the model it is using
  if (!state.settings.endpoints.some((e) => e.id === want)) want = state.settings.active_endpoint;
  sel.innerHTML = "";
  state.settings.endpoints.forEach((e) => sel.appendChild(new Option(e.name || e.model || "Unnamed", e.id, false, e.id === want)));
  if (!state.settings.endpoints.length) sel.appendChild(new Option("No model configured", ""));
  enhanceSelect(sel);
}
// New chats start on the model marked "default for new chats" (if any); the last-used model is kept otherwise.
function applyDefaultModel() {
  const d = state.settings?.default_endpoint, sel = $("#endpoint-select");
  if (!d || sel.value === d || ![...sel.options].some((o) => o.value === d)) return;
  sel.value = d; sel._dd?.sync(); state.settings.active_endpoint = d; setMetrics(null);
}
$("#endpoint-select").onchange = async (e) => {
  state.settings.active_endpoint = e.target.value; setMetrics(state.lastUsage);
  if (state.cid) api(`/conversations/${state.cid}`, { method: "PATCH", body: { endpoint_id: e.target.value } }).catch(() => {});
  const saved = await api("/settings", { method: "PUT", body: { active_endpoint: e.target.value } });   // also the model new chats start on (unless a default is set)
  if (saved) state.settings = saved;
};

function openSettings() {
  draft = JSON.parse(JSON.stringify(state.settings));
  if (!draft.endpoints.length) draft.endpoints.push(blankEndpoint());
  epIndex = Math.max(0, draft.endpoints.findIndex((e) => e.id === ($("#endpoint-select").value || draft.active_endpoint)));
  $("#set-extra").value = draft.extra_instructions || ""; $("#set-compact").value = draft.compact_threshold ?? 80; $("#set-keep").value = draft.compact_keep ?? 15;
  $("#set-wide").checked = !!draft.wide_chat; $("#set-notify").checked = !!draft.notify_done; $("#set-auto-title").checked = draft.auto_title !== false; $("#set-auto-sugg").checked = draft.auto_suggestions !== false;
  $("#set-history").value = draft.history_context ?? 20; $("#set-sugg-count").value = draft.suggestion_count ?? 5;
  loadMemories(); $("#set-rev-on").checked = draft.auto_review_memories !== false; $("#set-rev-timeout").value = draft.memory_review_timeout || 120; $("#set-rev-idle").value = draft.memory_review_idle || 60; $("#set-rev-ctx").value = draft.memory_review_context || "snippet";
  $("#set-rev-ep").innerHTML = `<option value="">Follows conversation (last model used)</option>` + (draft.endpoints || []).map((e) => `<option value="${esc(e.id)}">${esc(e.name || e.model)}</option>`).join("");
  $("#set-rev-ep").value = draft.memory_reviewer_endpoint || "";
  $("#set-mem-on").checked = draft.memories_enabled !== false; $("#set-hf-allow").checked = draft.allow_hf_downloads !== false; $("#set-del-wf").checked = !!draft.allow_delete_workflows; $("#set-del-model").checked = !!draft.allow_delete_models; $("#set-web-allow").checked = draft.allow_web_search !== false; $("#set-url-allow").checked = draft.allow_url_downloads !== false; $("#set-hf-token").value = draft.hf_token || ""; $("#set-enter").checked = draft.send_on_enter !== false; $("#set-exp-tools").checked = !!draft.expand_tool_calls; $("#set-embed").checked = draft.embed_in_tools !== false; $("#set-exp-think").checked = !!draft.expand_reasoning;
  $("#set-gal").value = draft.gallery_page_size ?? 25;
  updateNotifyNote();
  const secEd = !!draft.security_editable;
  ["set-hf-allow", "set-url-allow", "set-del-model", "set-del-wf", "set-web-allow"].forEach((i) => { $("#" + i).disabled = !secEd; });
  $("#sec-note").innerHTML = secEd ? "Security switches can be changed here because the server was started with <code>DUMMIES_GUI_ALLOW_SECURITY_CHANGES</code>."
    : "These switches can only be changed by whoever runs the ComfyUI server: edit <code>user/for-dummies/settings.json</code> and restart ComfyUI, or start ComfyUI with the <code>DUMMIES_GUI_ALLOW_SECURITY_CHANGES=1</code> environment variable to unlock them on this page."; showSection("models");
  $("#settings-status").textContent = ""; renderEndpoints(); $("#settings-dialog").showModal();
}
function showSection(name) {
  document.querySelectorAll("#set-body > section").forEach((x) => (x.hidden = x.dataset.sec !== name));
  document.querySelectorAll("#set-nav button").forEach((b) => b.classList.toggle("active", b.dataset.sec === name));
}
document.querySelectorAll("#set-nav button").forEach((b) => (b.onclick = () => showSection(b.dataset.sec)));
const blankEndpoint = () => ({ id: Math.random().toString(36).slice(2, 12), name: "My model", api_format: "openai_chat", base_url: "", api_key: "", model: "", reasoning_effort: "", supports_images: true, supports_video: false, context_window: null, max_output_tokens: null });
$("#open-settings").onclick = openSettings;
$("#settings-cancel").onclick = () => $("#settings-dialog").close();

function renderEndpoints() {
  const tabs = $("#ep-tabs"); tabs.innerHTML = "";
  draft.endpoints.forEach((e, i) => { const b = el("button", "ep-tab" + (i === epIndex ? " active" : ""), esc(e.name || "Endpoint") + (draft.default_endpoint === e.id ? " ★" : "")); b.type = "button"; b.onclick = () => { epIndex = i; renderEndpoints(); }; tabs.appendChild(b); });
  const add = el("button", "ep-tab", "＋ Add"); add.type = "button"; add.onclick = () => { draft.endpoints.push(blankEndpoint()); epIndex = draft.endpoints.length - 1; renderEndpoints(); }; tabs.appendChild(add);
  const e = draft.endpoints[epIndex]; const box = $("#ep-editor"); box.innerHTML = "";
  const hints = { openai_chat: "e.g. https://api.openai.com/v1  (…/chat/completions is added)", openai_responses: "e.g. https://api.openai.com/v1  (…/responses is added)", anthropic: "e.g. https://api.anthropic.com  (…/v1/messages is added)" };
  box.innerHTML = `<div class="ep-box">
    <div class="row"><label class="field">Name <input data-k="name" value="${esc(e.name)}"></label>
      <label class="field">API type <select data-k="api_format"><option value="openai_chat">OpenAI Chat Completions</option><option value="openai_responses">OpenAI Responses</option><option value="anthropic">Anthropic Messages</option></select></label></div>
    <label class="field">Base URL <input data-k="base_url" value="${esc(e.base_url)}" placeholder="${hints[e.api_format]}"></label>
    <label class="field">API key (leave empty if none) <input data-k="api_key" type="password" value="${esc(e.api_key)}" autocomplete="off"></label>
    <label class="field">Model <div class="models-pick"><input data-k="model" value="${esc(e.model)}"><button type="button" class="btn-secondary" id="fetch-models">Fetch list</button></div></label>
    <div class="row"><label class="field">Context window (tokens, blank = auto) <input data-k="context_window" type="number" min="1024" step="1024" value="${e.context_window || ""}" placeholder="auto"></label>
      <label class="field">Max output tokens (blank = auto) <input data-k="max_output_tokens" type="number" min="1" step="256" value="${e.max_output_tokens || ""}" placeholder="auto"></label></div>
    <div class="row"><label class="field">Reasoning effort (optional) <input data-k="reasoning_effort" value="${esc(e.reasoning_effort)}"></label>
      <div style="flex:1;padding-top:18px"><label class="field check"><input type="checkbox" data-k="supports_images" ${e.supports_images ? "checked" : ""}> Model can see images</label>
      <label class="field check"><input type="checkbox" data-k="supports_video" ${e.supports_video ? "checked" : ""}> Model accepts native video</label></div></div>
    <label class="field check"><input type="checkbox" data-k="__default" ${draft.default_endpoint === e.id ? "checked" : ""}> <span>Use as the default for new chats<small>Only one model can be the default. Other chats keep the model they were last using.</small></span></label>
    ${draft.endpoints.length > 1 ? '<button type="button" class="btn-danger" id="del-ep">Remove this endpoint</button>' : ""}</div>`;
  $("[data-k=api_format]", box).value = e.api_format;
  enhanceSelect($("[data-k=api_format]", box));
  enhanceCombo($("[data-k=model]", box), () => (e._models || []).map((m) => m.id));
  enhanceCombo($("[data-k=reasoning_effort]", box), () => EFFORTS);
  box.querySelectorAll("[data-k]").forEach((inp) => inp.addEventListener("input", () => {
    if (inp.dataset.k === "__default") { draft.default_endpoint = inp.checked ? e.id : (draft.default_endpoint === e.id ? null : draft.default_endpoint); renderEndpoints(); return; }
    e[inp.dataset.k] = inp.type === "checkbox" ? inp.checked : inp.type === "number" ? (inp.value ? +inp.value : null) : inp.value;
    if (inp.dataset.k === "model") applyModelInfo(e, box);
    if (inp.dataset.k === "api_format") renderEndpoints(); if (inp.dataset.k === "name") $$tab();
  }));
  const applyModelInfo = (e, box) => {
    const hit = (e._models || []).find((m) => m.id === e.model); if (!hit) return;
    if (hit.video != null) { e.supports_video = hit.video; $("[data-k=supports_video]", box).checked = hit.video; }
  };
  const $$tab = () => { tabs.children[epIndex].textContent = (e.name || "Endpoint") + (draft.default_endpoint === e.id ? " ★" : ""); };
  $("#fetch-models", box).onclick = async () => {
    const st = $("#settings-status"); st.textContent = "Fetching models…";
    try {
      const { models } = await api("/endpoint-models", { method: "POST", body: e });
      e._models = models;   // per endpoint: another endpoint's list must not leak into this one
      st.textContent = `${models.length} model${models.length === 1 ? "" : "s"} found.`;
      applyModelInfo(e, box);
    } catch (err) { st.textContent = "Could not list models: " + err.message; }
  };
  const del = $("#del-ep", box); if (del) del.onclick = () => { draft.endpoints.splice(epIndex, 1); epIndex = 0; renderEndpoints(); };
}

$("#settings-save").onclick = async () => {
  draft.extra_instructions = $("#set-extra").value; draft.compact_keep = Math.min(200, Math.max(2, +$("#set-keep").value || 15)); draft.compact_threshold = Math.min(95, Math.max(30, +$("#set-compact").value || 80));
  draft.wide_chat = $("#set-wide").checked; draft.notify_done = $("#set-notify").checked; draft.auto_title = $("#set-auto-title").checked; draft.auto_suggestions = $("#set-auto-sugg").checked;
  draft.history_context = Math.max(0, +$("#set-history").value || 0); draft.suggestion_count = Math.min(6, Math.max(1, +$("#set-sugg-count").value || 5));
  draft.auto_review_memories = $("#set-rev-on").checked; draft.memory_reviewer_endpoint = $("#set-rev-ep").value; draft.memory_review_context = $("#set-rev-ctx").value; draft.memory_review_timeout = Math.max(10, +$("#set-rev-timeout").value || 120); draft.memory_review_idle = Math.max(5, +$("#set-rev-idle").value || 60); draft.memories_enabled = $("#set-mem-on").checked; draft.hf_token = $("#set-hf-token").value.trim(); draft.send_on_enter = $("#set-enter").checked; draft.expand_tool_calls = $("#set-exp-tools").checked; draft.embed_in_tools = $("#set-embed").checked; draft.expand_reasoning = $("#set-exp-think").checked;
  draft.gallery_page_size = Math.min(500, Math.max(5, +$("#set-gal").value || 25));
  if (draft.security_editable) {
    draft.allow_hf_downloads = $("#set-hf-allow").checked; draft.allow_url_downloads = $("#set-url-allow").checked; draft.allow_delete_models = $("#set-del-model").checked;
    draft.allow_delete_workflows = $("#set-del-wf").checked; draft.allow_web_search = $("#set-web-allow").checked;
  }
  // Saving changes no chat's model; only a model added just now becomes the one in use.
  const shown = draft.endpoints[epIndex], added = shown && !state.settings.endpoints.some((x) => x.id === shown.id);
  if (added) draft.active_endpoint = shown.id;
  draft.endpoints.forEach((x) => delete x._models);
  try { await api("/settings", { method: "PUT", body: draft }); await loadSettings(added ? shown.id : undefined); state.limits = {}; $("#settings-dialog").close(); }
  catch (e) { $("#settings-status").textContent = "Save failed: " + e.message; }
};

// ------------------------------------------------------------------ boot
(async () => {
  await loadSettings();
  messagesEl.innerHTML = ""; messagesEl.appendChild(emptyState());
  await refreshList();
  const hash = location.hash.slice(1);
  if (hash && state.convs.some((c) => c.id === hash)) await openConv(hash); else { applyDefaultModel(); loadDraft(null); }
  if (!state.settings.endpoints.length) openSettings();
})();

// ------------------------------------------------------------------ library / gallery
const GAL = { image: "Images", video: "Video", audio: "Audio", mesh: "3D Mesh", other: "Other Files" };
function showView(v) { // "chat" | gallery kind
  const gal = v !== "chat";
  $("#gallery").hidden = !gal; messagesEl.hidden = gal; $("#composer-wrap").hidden = gal;
  document.querySelectorAll("[data-gal]").forEach((b) => b.classList.toggle("active", gal && b.dataset.gal === v));
  state.view = v;
}
const fmtBytes = (n) => (n >= 1e9 ? (n / 1e9).toFixed(1) + " GB" : n >= 1e6 ? (n / 1e6).toFixed(1) + " MB" : Math.max(1, Math.round(n / 1e3)) + " KB");
function galFilters() { try { return { q: "", sort: "new", age: "0", ...JSON.parse(localStorage.getItem("fd.gal") || "{}") }; } catch { return { q: "", sort: "new", age: "0" }; } }
let galTimer = 0;
const galChanged = () => {
  localStorage.setItem("fd.gal", JSON.stringify({ q: $("#gal-q").value.trim(), sort: $("#gal-sort").value, age: $("#gal-age").value }));
  clearTimeout(galTimer); galTimer = setTimeout(() => { if (state.view && state.view !== "chat") openGallery(state.view, 1); }, 300);
};
$("#gal-q").addEventListener("input", galChanged); $("#gal-sort").addEventListener("change", galChanged); $("#gal-age").addEventListener("change", galChanged);
enhanceSelect($("#gal-sort")); enhanceSelect($("#gal-age"));
async function openGallery(kind, page = 1) {
  cancelEdit(); saveDraft();
  state.streamToken++; state.cid = null; setRunning(false); setTitle(GAL[kind]); history.replaceState(null, "", location.pathname);
  showView(kind); refreshList();
  $("#gal-h").textContent = GAL[kind]; const g = $("#gal-grid"); g.innerHTML = '<p class="gal-empty">Loading…</p>';
  const gf = galFilters();
  if ($("#gal-q").value.trim() !== gf.q) $("#gal-q").value = gf.q;   // not while it is being typed in: a trailing space would vanish
  $("#gal-sort").value = gf.sort; $("#gal-age").value = gf.age;
  const res = await api(`/gallery?kind=${kind}&page=${page}&sort=${gf.sort}&age_days=${gf.age}&q=${encodeURIComponent(gf.q)}`);
  if (state.view !== kind) return;
  const items = res.items; g.innerHTML = ""; g.scrollTop = 0;
  const pg = $("#gal-pager"); pg.hidden = res.pages <= 1;
  pg.innerHTML = `<button ${res.page <= 1 ? "disabled" : ""} data-p="${res.page - 1}">‹ Prev</button><span>Page ${res.page} of ${res.pages} · ${res.total} items</span><button ${res.page >= res.pages ? "disabled" : ""} data-p="${res.page + 1}">Next ›</button>`;
  pg.onclick = (ev) => { const b = ev.target.closest("[data-p]"); if (b && !b.disabled) openGallery(kind, +b.dataset.p); };
  if (!items.length) { g.innerHTML = `<p class="gal-empty">${gf.q || +gf.age ? "Nothing matches these filters." : "Nothing here yet."}</p>`; return; }
  for (const m of items) {
    const card = el("div", "gal-card"); card.appendChild(mediaNode(m));
    const cap = el("div", "gal-cap", esc(m.name.split("/").pop())); cap.title = m.name + " · " + new Date(m.mtime * 1000).toLocaleString(); card.appendChild(cap);
    card.appendChild(el("div", "gal-meta", `${fmtBytes(m.size)} · ${new Date(m.mtime * 1000).toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" })}`));
    g.appendChild(card);
  }
}
document.querySelectorAll("[data-gal]").forEach((b) => (b.onclick = () => openGallery(b.dataset.gal)));

// Clicking a "done" notification while the app is open only changes the #hash: follow it.
window.addEventListener("hashchange", () => { const h = location.hash.slice(1); if (h && h !== state.cid && state.convs.some((c) => c.id === h)) openConv(h); });

if (isMobile()) document.activeElement?.blur?.();
