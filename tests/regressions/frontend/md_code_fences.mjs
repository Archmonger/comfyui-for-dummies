// Fenced code blocks: (a) a fence indented inside a list item (how models write "step + command") is not recognised, the
// code is shown as a paragraph with literal ``` lines; (b) a one-line ```code``` span is taken as an opening fence, its own
// content vanishes and everything after it (to the next fence or the end of the message) becomes a code block.
import { renderMarkdown as r, check, finish, text } from "./_mdcheck.mjs";
let s = "- Install the node:\n  ```bash\n  pip install x\n  ```\n- Restart ComfyUI", h = r(s);
check("(a) indented fence renders a code block", /<pre><code>\s*pip install x\s*<\/code><\/pre>/.test(h), s, h);
check("(a) no literal ``` in the output", !text(h).includes("```"), s, h);
s = "```pip install x```\nThen restart ComfyUI.\n\nDone!"; h = r(s);
check("(b) the code 'pip install x' is still shown", text(h).includes("pip install x"), s, h);
check("(b) the following prose is not swallowed into a code block", !/<pre><code>[^<]*Then restart ComfyUI/.test(h), s, h);
finish();
