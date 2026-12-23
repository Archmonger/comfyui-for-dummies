// Loads the REAL static/md.js (an ES module with no imports/globals) straight from the repo.
import { pathToFileURL } from "node:url";
export const { renderMarkdown } = await import(pathToFileURL(new URL("../../../static/md.js", import.meta.url).pathname).href);
