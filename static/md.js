// Tiny, safe markdown renderer (escapes HTML first; supports the subset chat answers use).
const esc = (s) => s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");

const emphasis = (s) => s.replace(/\*\*([^*\n]+)\*\*/g, "<strong>$1</strong>").replace(/(^|[^*])\*([^*\n]+)\*/g, "$1<em>$2</em>")
  .replace(/~~([^~\n]+)~~/g, "<del>$1</del>");

// Finished HTML (code spans, links) is parked behind \u0000N\u0000 placeholders so later passes cannot rewrite it:
// otherwise "**see https://x.y/z**" would put the closing ** inside the link's href.
function inline(s) {
  const held = [];
  const hold = (html) => `\u0000${held.push(html) - 1}\u0000`;
  const link = (url, label) => hold(`<a href="${url}" target="_blank" rel="noopener">${label}</a>`);
  s = s.replace(/`([^`\n]+)`/g, (_, c) => hold(`<code>${esc(c)}</code>`));
  s = esc(s);
  s = s.replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, (_, label, url) => link(url, emphasis(label)));
  s = s.replace(/(^|[\s(])(https?:\/\/[^\s<)\u0000]+?)(?=[*~.,;:!?]*(?:[\s<)\u0000]|$))/g, (_, pre, url) => pre + link(url, url));
  s = emphasis(s);
  let prev;
  do { prev = s; s = s.replace(/\u0000(\d+)\u0000/g, (m, i) => held[+i] ?? ""); } while (s !== prev);   // labels may hold code spans
  return s;
}

export function renderMarkdown(src) {
  const lines = String(src ?? "").replace(/[\r\u0000]/g, "").split("\n");   // NUL is reserved for inline()'s placeholders
  const out = [];
  let i = 0, para = [];
  const flush = () => { if (para.length) { out.push(`<p>${inline(para.join("\n")).replace(/\n/g, "<br>")}</p>`); para = []; } };
  while (i < lines.length) {
    const line = lines[i];
    let m;
    if ((m = line.match(/^```(\w*)/))) {
      flush();
      const buf = [];
      i++;
      while (i < lines.length && !lines[i].startsWith("```")) buf.push(lines[i++]);
      i++;
      out.push(`<pre><code>${esc(buf.join("\n"))}</code></pre>`);
    } else if ((m = line.match(/^(#{1,4})\s+(.*)/))) {
      flush(); out.push(`<h${m[1].length}>${inline(m[2])}</h${m[1].length}>`); i++;
    } else if (/^\s*([-*_])\1{2,}\s*$/.test(line)) {
      flush(); out.push("<hr>"); i++;
    } else if (/^\s*[-*+]\s+/.test(line) || /^\s*\d+[.)]\s+/.test(line)) {
      flush();
      const ordered = /^\s*\d+[.)]/.test(line);
      const items = [];
      while (i < lines.length && (ordered ? /^\s*\d+[.)]\s+/ : /^\s*[-*+]\s+/).test(lines[i])) {
        items.push(`<li>${inline(lines[i].replace(/^\s*(?:[-*+]|\d+[.)])\s+/, ""))}</li>`); i++;
      }
      out.push(`<${ordered ? "ol" : "ul"}>${items.join("")}</${ordered ? "ol" : "ul"}>`);
    } else if (/^>\s?/.test(line)) {
      flush();
      const buf = [];
      while (i < lines.length && /^>\s?/.test(lines[i])) buf.push(lines[i++].replace(/^>\s?/, ""));
      out.push(`<blockquote>${inline(buf.join("\n")).replace(/\n/g, "<br>")}</blockquote>`);
    } else if (/^\|.+\|\s*$/.test(line) && /^\|[\s:|-]+\|\s*$/.test(lines[i + 1] || "")) {
      flush();
      const row = (l) => l.trim().replace(/^\||\|$/g, "").split("|").map((c) => c.trim());
      const head = row(line); i += 2;
      const body = [];
      while (i < lines.length && /^\|.+\|\s*$/.test(lines[i])) body.push(row(lines[i++]));
      out.push(`<table><thead><tr>${head.map((c) => `<th>${inline(c)}</th>`).join("")}</tr></thead><tbody>${
        body.map((r) => `<tr>${r.map((c) => `<td>${inline(c)}</td>`).join("")}</tr>`).join("")}</tbody></table>`);
    } else if (line.trim() === "") {
      flush(); i++;
    } else {
      para.push(line); i++;
    }
  }
  flush();
  return out.join("\n");
}
