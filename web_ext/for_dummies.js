// ComfyUI editor extension: bright "For Dummies" button + first-visit chooser modal.
import { app } from "../../scripts/app.js";

const CHAT_URL = "/simple/";
const KEY = "ComfyUI.ForDummies.choice"; // "dummies" | "legacy" (remembered choice); absent = ask

const params = new URLSearchParams(location.search);
const forcedLegacy = params.get("legacy") === "1";

function css() {
  const s = document.createElement("style");
  s.textContent = `
  #fd-btn { background: transparent; }
  #fd-btn .sidebar-icon-wrapper { background: #a9d4f7; color: #10324f; border-radius: 8px; width: 32px; height: 32px; display: flex; align-items: center; justify-content: center; transition: background .12s; }
  #fd-btn:hover .sidebar-icon-wrapper { background: #c2e2fb; }
  #fd-btn svg { width: 18px; height: 18px; fill: currentColor; }
  #fd-btn .fd-lbl { font-size: 11px; line-height: 1; }
  #fd-overlay { position: fixed; inset: 0; z-index: 100000; background: #000a; display: flex; align-items: center; justify-content: center; }
  #fd-modal { background: #262626; color: #eee; border: 1px solid #444; border-radius: 16px; padding: 26px 28px; width: min(460px, 92vw); font: 15px/1.5 system-ui, sans-serif; }
  #fd-modal h2 { margin: 0 0 8px; font-size: 20px; }
  #fd-modal p { margin: 0 0 18px; color: #bbb; }
  #fd-modal .fd-actions { display: flex; gap: 10px; }
  #fd-modal button { flex: 1; padding: 10px 14px; border-radius: 10px; border: 1px solid #555; background: #333; color: #eee; font: 600 14px system-ui; cursor: pointer; }
  #fd-modal button.fd-yes { background: #1f7fd4; color: #fff; border-color: #1f7fd4; }
  #fd-modal label { display: flex; align-items: center; gap: 8px; margin-top: 16px; font-size: 13px; color: #aaa; cursor: pointer; }`;
  document.head.appendChild(s);
}

function goChat() { location.href = CHAT_URL; }

const ICON = '<svg viewBox="0 0 24 24"><path d="M12 2l2.1 6.4L20.5 10l-6.4 1.6L12 18l-2.1-6.4L3.5 10l6.4-1.6z"/><path d="M19 15l.9 2.6 2.6.9-2.6.9L19 22l-.9-2.6-2.6-.9 2.6-.9z"/></svg>';

function addButton() {
  const place = () => {
    if (document.getElementById("fd-btn")) return true;
    const help = document.querySelector('[data-testid="help-center-button"]');
    if (!help) return false;
    const b = help.cloneNode(false); // same classes/sizing as the Help button
    b.id = "fd-btn"; b.removeAttribute("data-testid"); b.removeAttribute("aria-label");
    b.className = help.className.replace("comfy-help-center-btn", "");
    b.title = "Open the simple chat interface — just describe what you want";
    b.innerHTML = '<div class="side-bar-button-content flex flex-col items-center gap-2"><div class="sidebar-icon-wrapper relative">' + ICON +
      '</div><span class="fd-lbl side-bar-button-label text-center">Dummies</span></div>';
    b.onclick = goChat;
    help.parentElement.insertBefore(b, help);
    return true;
  };
  if (place()) return;
  const mo = new MutationObserver(() => { if (place()) mo.disconnect(); });
  mo.observe(document.body, { childList: true, subtree: true });
}

function showModal() {
  const o = document.createElement("div");
  o.id = "fd-overlay";
  o.innerHTML = `<div id="fd-modal" role="dialog" aria-modal="true">
    <h2>Try the simple version?</h2>
    <p>ComfyUI For Dummies is a chat where you just describe what you want and an AI builds and runs the workflow for you. Want to go there instead of this node editor?</p>
    <div class="fd-actions"><button class="fd-yes">Yes, take me there</button><button class="fd-no">No, stay here</button></div>
    <label><input type="checkbox" id="fd-remember"> Remember my choice</label></div>`;
  const done = (choice) => {
    if (o.querySelector("#fd-remember").checked) localStorage.setItem(KEY, choice);
    o.remove();
    if (choice === "dummies") goChat();
  };
  o.querySelector(".fd-yes").onclick = () => done("dummies");
  o.querySelector(".fd-no").onclick = () => done("legacy");
  document.body.appendChild(o);
}

app.registerExtension({
  name: "ComfyUI.ForDummies",
  async setup() {
    css();
    addButton();
    try { // Let users change the remembered choice from ComfyUI's settings panel.
      app.ui.settings.addSetting({
        id: "ForDummies.OpenOnStart", name: "For Dummies: when opening the editor", type: "combo",
        options: [{ text: "Ask me", value: "ask" }, { text: "Go to the chat", value: "dummies" }, { text: "Stay in the editor", value: "legacy" }],
        defaultValue: localStorage.getItem(KEY) || "ask",
        onChange: (v) => (v === "ask" ? localStorage.removeItem(KEY) : localStorage.setItem(KEY, v)),
      });
    } catch (_) { /* older/newer frontends: the stored value still works */ }
    if (forcedLegacy) return;
    const choice = localStorage.getItem(KEY);
    if (choice === "dummies") goChat();
    else if (!choice) showModal();
  },
});
