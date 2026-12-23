// Tiny, safe markdown renderer (escapes HTML first; supports the subset chat answers use).
const esc = (s) => s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");

// An opening * must touch the text after it and must not follow a letter or digit; a closing * must touch the text before
// it. So "2 * 3 * 4", "*.png and *.jpg" and "2**10" keep their asterisks.
const emphasis = (s) => s
  .replace(/(^|[^A-Za-z0-9*])\*\*\*(?=[^\s*])([^*\n]*?[^\s*])\*\*\*/g, "$1<strong><em>$2</em></strong>")
  .replace(/(^|[^A-Za-z0-9*])\*\*(?=[^\s*])((?:[^*\n]|\*(?!\*))*?[^\s*])\*\*/g, "$1<strong>$2</strong>")
  .replace(/(^|[^A-Za-z0-9*])\*(?=[^\s*])([^*\n]*?[^\s*])\*(?!\*)/g, "$1<em>$2</em>")
  .replace(/~~([^~\n]+)~~/g, "<del>$1</del>");

// A bare URL ends before trailing punctuation and before a ")" that closes a bracket opened outside the URL;
// a ")" that balances a "(" inside it (Wikipedia, MSDN) belongs to the URL.
function splitUrl(raw) {
  let url = raw.split(/&lt;|&gt;|&quot;/)[0];
  for (;;) {
    const cut = url.replace(/[*~.,;:!?]+$/, "");
    const open = cut.split("(").length, close = cut.split(")").length;
    const next = cut.endsWith(")") && close > open ? cut.slice(0, -1) : cut;
    if (next === url) break;
    url = next;
  }
  return [url, raw.slice(url.length)];
}

// Finished HTML (code spans, links) is parked behind \u0000N\u0000 placeholders so later passes cannot rewrite it:
// otherwise "**see https://x.y/z**" would put the closing ** inside the link's href.
function inline(s) {
  const held = [];
  const hold = (html) => `\u0000${held.push(html) - 1}\u0000`;
  const link = (url, label) => hold(`<a href="${url}" target="_blank" rel="noopener">${label}</a>`);
  s = s.replace(/(`{1,3})(?!`)([^\n]*?[^`\n])\1(?!`)/g, (_, _t, c) => hold(`<code>${esc(c.trim() || c)}</code>`));
  s = s.replace(/\\([\\`*_~|[\](){}#+.!>-])/g, (_, c) => hold(esc(c)));   // \* is a literal asterisk
  s = esc(s);
  s = s.replace(/\[([^\]]+)\]\((https?:\/\/(?:[^\s()]|\([^\s()]*\))+)\)/g, (_, label, url) => link(url, emphasis(label)));
  s = s.replace(/(^|[\s(])(https?:\/\/[^\s<\u0000]+)/g, (_, pre, raw) => {
    const [url, rest] = splitUrl(raw);
    return url.length > raw.indexOf("//") + 2 ? pre + link(url, url) + rest : pre + raw;
  });
  s = emphasis(s);
  let prev;
  do { prev = s; s = s.replace(/\u0000(\d+)\u0000/g, (m, i) => held[+i] ?? ""); } while (s !== prev);   // labels may hold code spans
  return s;
}

const ITEM = /^( *)([-*+]|\d+[.)])\s+(.*)$/;
const indentOf = (l) => l.length - l.trimStart().length;

// Cells of a table row: a "|" inside a code span or written as "\|" is content, not a column separator.
function cells(line) {
  const out = [];
  let cur = "", code = false;
  const l = line.trim().replace(/^\|/, "");
  for (let k = 0; k < l.length; k++) {
    const c = l[k];
    if (c === "\\" && l[k + 1] === "|" && !code) { cur += "\\|"; k++; }
    else if (c === "`") { code = !code; cur += c; }
    else if (c === "|" && !(code && l.indexOf("`", k) !== -1)) { out.push(cur.trim()); cur = ""; code = false; }
    else cur += c;
  }
  if (cur.trim()) out.push(cur.trim());
  return out;
}

function blocks(lines) {
  const out = [];
  let i = 0, para = [];
  const flush = () => { if (para.length) { out.push(`<p>${inline(para.join("\n")).replace(/\n/g, "<br>")}</p>`); para = []; } };
  while (i < lines.length) {
    const line = lines[i];
    let m;
    if ((m = line.match(/^( *)(`{3,}|~{3,})[^`]*$/))) {   // not "```code```" on one line: that is a code span
      flush();
      const buf = [], pad = m[1].length, fence = m[2];
      i++;
      while (i < lines.length && !lines[i].trimStart().startsWith(fence)) { const l = lines[i++]; buf.push(l.slice(Math.min(pad, indentOf(l)))); }
      i++;
      out.push(`<pre><code>${esc(buf.join("\n"))}</code></pre>`);
    } else if ((m = line.match(/^(#{1,4})\s+(.*)/))) {
      flush(); out.push(`<h${m[1].length}>${inline(m[2])}</h${m[1].length}>`); i++;
    } else if (/^\s*([-*_])\1{2,}\s*$/.test(line)) {
      flush(); out.push("<hr>"); i++;
    } else if ((m = line.match(ITEM))) {
      flush();
      const base = m[1].length, ordered = /\d/.test(m[2]);
      const same = (l) => { const x = l.match(ITEM); return x && x[1].length === base && /\d/.test(x[2]) === ordered ? x : null; };
      const items = [];
      let x;
      while (i < lines.length && (x = same(lines[i]))) {
        const body = [x[3]], width = base + x[2].length + 1;
        i++;
        while (i < lines.length) {
          const l = lines[i];
          if (l.trim() === "") {   // a blank line stays in the item only when indented text follows it
            let j = i;
            while (j < lines.length && lines[j].trim() === "") j++;
            if (j < lines.length && indentOf(lines[j]) > base) { body.push(""); i++; continue; }
            if (j < lines.length && same(lines[j])) i = j;   // loose list: the next item continues this list
            break;
          }
          if (indentOf(l) <= base) break;
          body.push(l.slice(Math.min(width, indentOf(l)))); i++;
        }
        items.push(`<li>${body.length === 1 ? inline(body[0]) : blocks(body).replace(/^<p>([\s\S]*?)<\/p>\n?/, "$1")}</li>`);
      }
      // the list keeps the number it was written with: steps split by a code block go on as 2, 3 instead of restarting at 1
      const start = ordered ? parseInt(m[2], 10) : 1;
      out.push(ordered ? `<ol${start !== 1 ? ` start="${start}"` : ""}>${items.join("")}</ol>` : `<ul>${items.join("")}</ul>`);
    } else if (/^>\s?/.test(line)) {
      flush();
      const buf = [];
      while (i < lines.length && /^>\s?/.test(lines[i])) buf.push(lines[i++].replace(/^>\s?/, ""));
      out.push(`<blockquote>${inline(buf.join("\n")).replace(/\n/g, "<br>")}</blockquote>`);
    } else if (/^\|.+\|\s*$/.test(line) && /^\|[\s:|-]+\|\s*$/.test(lines[i + 1] || "")) {
      flush();
      const head = cells(line); i += 2;
      const body = [];
      while (i < lines.length && /^\|.+\|\s*$/.test(lines[i])) body.push(cells(lines[i++]));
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

export function renderMarkdown(src) {
  // NUL is reserved for inline()'s placeholders; leading tabs count as four spaces of indentation
  return blocks(String(src ?? "").replace(/[\r\u0000]/g, "").split("\n").map((l) => l.replace(/^[ \t]+/, (w) => w.replace(/\t/g, "    "))));
}
