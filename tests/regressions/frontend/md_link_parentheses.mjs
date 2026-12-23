// URLs that contain balanced parentheses (Wikipedia, MSDN, ...) are cut at the first ")": the link points to the wrong
// page and a stray ")" is left in the text. Both the [label](url) form and bare URLs are affected.
import { renderMarkdown as r, check, finish } from "./_mdcheck.mjs";
const U = "https://en.wikipedia.org/wiki/Stable_Diffusion_(model)";
const href = (h) => (h.match(/href="([^"]*)"/) || [])[1];
let s = `See [Stable Diffusion](${U}) for more`, h = r(s);
check("[label](url-with-parens) links to the full URL -> " + href(h), href(h) === U, s, h);
s = `See ${U} for more`; h = r(s);
check("bare URL with parens links to the full URL -> " + href(h), href(h) === U, s, h);
s = `(see ${U})`; h = r(s);
check("...while a URL wrapped in parentheses still excludes the closing one -> " + href(h), href(h) === U, s, h);
finish();
