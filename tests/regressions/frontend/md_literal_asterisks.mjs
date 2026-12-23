// A lone "*" between spaces or in front of a file extension is not emphasis in Markdown (an opening * must be followed by
// a non-space character and a closing * preceded by one). The renderer eats such asterisks and italicises what is between.
import { renderMarkdown as r, check, finish, text } from "./_mdcheck.mjs";
for (const s of ["Supported files: *.png and *.jpg", "The image is 2 * 3 * 4 = 24 tiles", "2**10 = 1024 and 3**2 = 9", "Use \\*literal\\* stars"]) {
  const h = r(s), want = s.replace(/\\\*/g, "*");
  check(`${JSON.stringify(s)} keeps its asterisks and gains no emphasis`, text(h) === want && !/<(em|strong)>/.test(h), s, h);
}
finish();
