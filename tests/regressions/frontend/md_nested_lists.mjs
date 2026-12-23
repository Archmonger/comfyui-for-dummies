// Indented sub-items are flattened into the parent list: the hierarchy the model wrote is lost.
import { renderMarkdown as r, check, finish } from "./_mdcheck.mjs";
const s = "- Models\n  - flux\n  - qwen\n- Workflows", h = r(s);
check("sub-items are nested inside their parent item", /<li>Models\s*<ul>\s*<li>flux<\/li>\s*<li>qwen<\/li>\s*<\/ul>\s*<\/li>/.test(h), s, h);
finish();
