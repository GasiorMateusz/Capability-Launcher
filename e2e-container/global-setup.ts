import { execFileSync } from "node:child_process";
import path from "node:path";

const PROJECT_NAME = "caplauncher-container-e2e";
const REPO_ROOT = path.resolve(__dirname, "..");

async function waitForHealth(baseUrl: string, timeoutMs: number): Promise<void> {
  const deadline = Date.now() + timeoutMs;
  let lastError: unknown = null;

  while (Date.now() < deadline) {
    try {
      const response = await fetch(`${baseUrl}/api/health`);
      if (response.ok) {
        const body = (await response.json()) as { status?: string };
        if (body.status === "ok") {
          return;
        }
      }
      lastError = new Error(`Unexpected health status ${String(response.status)}`);
    } catch (error) {
      lastError = error;
    }
    await new Promise((resolve) => setTimeout(resolve, 500));
  }

  throw new Error(
    `Container did not become healthy at ${baseUrl}/api/health within ${String(timeoutMs)}ms: ${String(lastError)}`,
  );
}

export default async function globalSetup(): Promise<void> {
  if (process.env.CONTAINER_URL) {
    await waitForHealth(process.env.CONTAINER_URL, 30_000);
    return;
  }

  const port = process.env.CONTAINER_E2E_PORT ?? "18081";
  const env = {
    ...process.env,
    HOST_PORT: port,
    SEED_TEST_EXAMPLES: "false",
  };

  try {
    execFileSync(
      "docker",
      ["compose", "-p", PROJECT_NAME, "up", "--build", "-d", "--wait"],
      {
        cwd: REPO_ROOT,
        env,
        stdio: "inherit",
      },
    );
    await waitForHealth(`http://127.0.0.1:${port}`, 30_000);
  } catch (error) {
    try {
      const logs = execFileSync(
        "docker",
        ["compose", "-p", PROJECT_NAME, "logs", "--tail=100"],
        { cwd: REPO_ROOT, env, encoding: "utf-8" },
      );
      console.error("=== Container startup logs ===\n" + logs);
    } catch {
      // Ignore log retrieval errors when Compose failed before creating containers.
    }
    try {
      execFileSync("docker", ["compose", "-p", PROJECT_NAME, "down", "-v"], {
        cwd: REPO_ROOT,
        env,
        stdio: "ignore",
      });
    } catch {
      // Ignore cleanup errors.
    }
    throw error;
  }
}
