// package.py validates the tracked paths and supplies them in release order.
import { readFileSync, writeFileSync } from "node:fs";
import { createZipArchiveSync, ZipEntry } from "node:zlib";

if (Bun.version !== "1.5.0") {
  throw new Error("Use Bun 1.5.0 for reproducible release archives");
}

const { name, files } = await Bun.stdin.json();
// Bun.Archive uses filesystem or wall-clock times. ZipEntry lets us set
// the same local DOS timestamp on every host, even after a fresh checkout.
const modified = new Date(2026, 9, 8);

function* entries() {
  for (const file of files) {
    const data = readFileSync(file);
    yield ZipEntry.createSync(`${name}/${file}`, data, {
      modified,
      mode: 0o644,
    });
  }
}

// Keep stdout binary and write each chunk before reading the next asset.
for (const chunk of createZipArchiveSync(entries())) {
  writeFileSync(1, chunk);
}
