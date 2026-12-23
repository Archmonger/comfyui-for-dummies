// Ordered lists lose their numbers: every blank line or code block between items starts a new <ol>, and no `start` is
// ever emitted, so the browser numbers "1. 2. 3." steps as "1. 1. 1.". A list that starts at another number shows 1 too.
import { renderMarkdown as r, check, finish, shownNumbers } from "./_mdcheck.mjs";
let s, h;
s = "1. First\n\n2. Second\n\n3. Third"; h = r(s);
check("loose list (blank line between items) is numbered 1,2,3 -> got " + shownNumbers(h), shownNumbers(h).join() === "1,2,3", s, h);
s = "1. Install it:\n```\npip install x\n```\n2. Restart ComfyUI\n3. Run the workflow"; h = r(s);
check("steps with a code block in between are numbered 1,2,3 -> got " + shownNumbers(h), shownNumbers(h).join() === "1,2,3", s, h);
s = "3. three\n4. four"; h = r(s);
check("a list starting at 3 is numbered 3,4 -> got " + shownNumbers(h), shownNumbers(h).join() === "3,4", s, h);
finish();
