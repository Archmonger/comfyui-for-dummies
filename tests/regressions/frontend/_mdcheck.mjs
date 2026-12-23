export { renderMarkdown } from "./_md_load.mjs";
let fails = 0;
export function check(name, ok, src, html) { console.log((ok ? "PASS " : "FAIL ") + name); if (!ok) { fails++; console.log("       markdown: " + JSON.stringify(src) + "\n       html:     " + html); } }
export function finish() { console.log(fails ? `FAILED (${fails})` : "ALL OK"); process.exit(fails ? 1 : 0); }
// numbers a browser would show for each <li> of the rendered ordered lists, in document order
export function shownNumbers(html) {
  const out = [];
  for (const m of html.matchAll(/<ol(?:\s+start="(\d+)")?[^>]*>([\s\S]*?)<\/ol>/g)) { let n = +(m[1] || 1); for (const _ of m[2].matchAll(/<li[ >]/g)) out.push(n++); }
  return out;
}
export const text = (html) => html.replace(/<[^>]+>/g, "").replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/&quot;/g, '"').replace(/&amp;/g, "&");
