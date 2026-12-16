// Cross-platform: creates the backend virtualenv and installs requirements.
import { spawnSync } from "node:child_process";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const backendDir = join(dirname(fileURLToPath(import.meta.url)), "..", "codeintelligence", "apps", "ai-backend");
const isWin = process.platform === "win32";
const run = (cmd, args) => {
  const r = spawnSync(cmd, args, { cwd: backendDir, stdio: "inherit" });
  if (r.status !== 0) process.exit(r.status ?? 1);
};

run(isWin ? "py" : "python3", isWin ? ["-3.11", "-m", "venv", "venv"] : ["-m", "venv", "venv"]);
run(join(backendDir, "venv", isWin ? "Scripts/python.exe" : "bin/python"), ["-m", "pip", "install", "-r", "requirements-dev.txt"]);
