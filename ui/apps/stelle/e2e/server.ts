import { type ChildProcess, execFileSync, spawn } from "node:child_process";
import { copyFileSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";

/** The repository root, where `uv run` finds the stelle package. */
const REPO = resolve(import.meta.dirname, "../../../..");

function stelle(args: string[]): string {
  return execFileSync("uv", ["run", "--project", REPO, "stelle", ...args], {
    cwd: REPO,
    encoding: "utf8",
    stdio: ["ignore", "pipe", "pipe"],
  });
}

export type Server = {
  workspace: string;
  process: ChildProcess;
  /** A fresh one-time sign-in link, from `stelle open`. */
  link: () => string;
  stop: () => void;
};

/**
 * A new workspace with the transactions fixture in data/ and the demo notebook in
 * notebooks/, served on a free port.
 */
export async function startServer(rows: number): Promise<Server> {
  const workspace = mkdtempSync(join(tmpdir(), "stelle-e2e-"));
  stelle(["init", workspace]);
  copyFileSync(
    join(REPO, "examples", "demo", "notebooks", "demo.md"),
    join(workspace, "notebooks", "demo.md"),
  );
  // CI runners have no keychain.
  const settings = join(workspace, "stelle.toml");
  writeFileSync(
    settings,
    readFileSync(settings, "utf8").replace('backend = "keyring"', 'backend = "env"'),
  );
  execFileSync(
    "uv",
    [
      "run",
      "--project",
      REPO,
      "python",
      "scripts/make_fixtures.py",
      "transactions",
      "--rows",
      String(rows),
      "--out",
      join(workspace, "data", "transactions.parquet"),
    ],
    { cwd: REPO, stdio: "ignore" },
  );
  const child = spawn(
    "uv",
    [
      "run",
      "--project",
      REPO,
      "stelle",
      "serve",
      "--no-browser",
      "--port",
      "7380",
      "-w",
      workspace,
    ],
    { cwd: REPO, stdio: "ignore" },
  );
  const deadline = Date.now() + 60_000;
  for (;;) {
    try {
      readFileSync(join(workspace, ".stelle", "cli.json"));
      break;
    } catch {
      if (Date.now() > deadline || child.exitCode !== null) {
        throw new Error("stelle serve didn't start. Run it by hand to see why.");
      }
      await new Promise((r) => setTimeout(r, 200));
    }
  }
  return {
    workspace,
    process: child,
    link: () => {
      const out = stelle(["open", "--no-browser", "-w", workspace]);
      const match = /http:\/\/\S+/.exec(out);
      if (!match) throw new Error(`stelle open printed no link: ${out}`);
      return match[0];
    },
    stop: () => {
      try {
        stelle(["stop", "-w", workspace]);
      } finally {
        child.kill();
        rmSync(workspace, { recursive: true, force: true });
      }
    },
  };
}
