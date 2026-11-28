import fs from "node:fs";

async function sleep(ms: number): Promise<void> {
  await new Promise((resolve) => {
    setTimeout(resolve, ms);
  });
}

export default async function globalTeardown(): Promise<void> {
  const dataDir = process.env.PLAYWRIGHT_DATA_DIR;
  if (!dataDir || !fs.existsSync(dataDir)) {
    return;
  }

  for (let attempt = 0; attempt < 10; attempt += 1) {
    try {
      fs.rmSync(dataDir, { recursive: true, force: true });
      return;
    } catch (err: unknown) {
      const code = (err as NodeJS.ErrnoException).code;
      if ((code === "EBUSY" || code === "EPERM" || code === "ENOTEMPTY") && attempt < 9) {
        await sleep(300);
        continue;
      }
      throw err;
    }
  }
}
