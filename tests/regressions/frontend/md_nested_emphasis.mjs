// Italic inside bold (very common in model output) is not rendered: the ** markers are shown literally.
import { renderMarkdown as r, check, finish, text } from "./_mdcheck.mjs";
let s = "**bold with *italic* inside**", h = r(s);
check("no literal ** left in the output", !text(h).includes("**"), s, h);
check("outer text is bold and inner text italic", /<strong>bold with <em>italic<\/em> inside<\/strong>/.test(h), s, h);
finish();
