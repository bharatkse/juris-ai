// Turn the raw README captures into palette PNGs under 300 KB.
// Usage: node tests/readme/optimise.mjs <raw dir> <out dir>
import { mkdir, readdir, stat } from "node:fs/promises";
import { join } from "node:path";

import sharp from "sharp";

const LIMIT = 300 * 1024;
const [from, to] = process.argv.slice(2);
if (!from || !to) {
  console.error("usage: optimise.mjs <raw dir> <out dir>");
  process.exit(2);
}

await mkdir(to, { recursive: true });
const files = (await readdir(from)).filter((f) => f.endsWith(".png")).sort();
if (!files.length) {
  console.error(`no PNGs in ${from}`);
  process.exit(1);
}

let failed = false;
for (const file of files) {
  const out = join(to, file);
  await sharp(join(from, file))
    .png({ palette: true, quality: 90, effort: 10, compressionLevel: 9 })
    .toFile(out);
  const { size } = await stat(out);
  const kb = (size / 1024).toFixed(0);
  if (size >= LIMIT) failed = true;
  console.log(`${size >= LIMIT ? "TOO BIG" : "ok"}  ${file}  ${kb} KB`);
}
if (failed) {
  console.error("one or more screenshots are 300 KB or more");
  process.exit(1);
}
