// Cross-platform launcher: runs uvicorn with the backend's virtualenv Python.
import { spawn } from "node:child_process";
import { existsSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const backendDir = join(dirname(fileURLToPath(import.meta.url)), "..", "codeintelligence", "apps", "ai-backend");
const python = join(backendDir, "venv", process.platform === "win32" ? "Scripts/python.exe" : "bin/python");

if (!existsSync(python)) {
  console.error(`Backend virtualenv not found at ${python}\nRun: npm run setup:backend`);
  process.exit(1);
}

spawn(python, ["-X", "utf8", "-m", "uvicorn", "main:app", "--reload", "--port", "8001"], {
  cwd: backendDir,
  stdio: "inherit",
}).on("exit", (code) => process.exit(code ?? 0));
