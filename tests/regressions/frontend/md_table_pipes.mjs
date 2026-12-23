// A "|" inside a code span or escaped as "\|" is content, not a column separator. The renderer splits on every "|", so the
// row gets an extra cell and the code span / text is torn apart.
import { renderMarkdown as r, check, finish } from "./_mdcheck.mjs";
const cells = (h) => [...h.matchAll(/<tbody>([\s\S]*?)<\/tbody>/g)].flatMap((m) => [...m[1].matchAll(/<td>([\s\S]*?)<\/td>/g)].map((x) => x[1]));
let s = "| Option | Meaning |\n|---|---|\n| `a|b` | either one |", h = r(s);
check("code span with a pipe stays one cell -> " + JSON.stringify(cells(h)), cells(h).length === 2 && cells(h)[0] === "<code>a|b</code>", s, h);
s = "| A | B |\n|---|---|\n| x \\| y | z |"; h = r(s);
check("escaped pipe stays inside its cell -> " + JSON.stringify(cells(h)), cells(h).length === 2 && cells(h)[0] === "x | y", s, h);
finish();
