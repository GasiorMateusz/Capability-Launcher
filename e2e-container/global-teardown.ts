import { execFileSync } from "node:child_process";
import path from "node:path";

const PROJECT_NAME = "caplauncher-container-e2e";
const REPO_ROOT = path.resolve(__dirname, "..");

export default function globalTeardown(): void {
  if (process.env.CONTAINER_URL) {
    return;
  }

  execFileSync("docker", ["compose", "-p", PROJECT_NAME, "down", "-v"], {
    cwd: REPO_ROOT,
    stdio: "inherit",
  });
}
