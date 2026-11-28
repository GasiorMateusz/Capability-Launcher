import fs from "node:fs";

export default function globalTeardown(): void {
  const dataDir = process.env.PLAYWRIGHT_DATA_DIR;
  if (dataDir && fs.existsSync(dataDir)) {
    fs.rmSync(dataDir, { recursive: true, force: true });
  }
}
