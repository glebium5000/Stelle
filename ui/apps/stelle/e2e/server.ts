import { type ChildProcess, execFileSync, spawn } from "node:child_process";
import {
  copyFileSync,
  mkdirSync,
  mkdtempSync,
  readdirSync,
  readFileSync,
  rmSync,
  writeFileSync,
} from "node:fs";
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

/** The chart template fixtures, one CSV per template, named after it. */
const CHART_FIXTURES = join(REPO, "tests", "data", "charts", "fixtures");

export function chartFixtures(): string[] {
  return readdirSync(CHART_FIXTURES)
    .filter((name) => name.endsWith(".csv"))
    .map((name) => name.slice(0, -".csv".length))
    .sort();
}

/**
 * A notebook with one SQL cell per chart fixture, `<template>_rows`, reading the table
 * `<template>_sample`. The tables are named so no chart cell shares a name with one.
 */
function chartNotebook(title: string): string {
  const cells = chartFixtures().map(
    (name) => `\`\`\`sql {#${name}_rows}\nselect * from ${name}_sample\n\`\`\`\n`,
  );
  return `# ${title}\n\n${cells.join("\n")}`;
}

/**
 * A new workspace with the transactions fixture in data/ and the demo notebook in
 * notebooks/, served on a free port. With `charts`, it also has the chart fixtures in
 * data/charts/ and two notebooks that read them, `charts` and `every`.
 */
export async function startServer(
  rows: number,
  { charts = false, secrets = "env" }: { charts?: boolean; secrets?: "env" | "file" } = {},
): Promise<Server> {
  const workspace = mkdtempSync(join(tmpdir(), "stelle-e2e-"));
  // Templates saved "for all my workspaces" go here, not into the real config folder.
  const config = mkdtempSync(join(tmpdir(), "stelle-e2e-config-"));
  stelle(["init", workspace]);
  if (charts) {
    mkdirSync(join(workspace, "data", "charts"), { recursive: true });
    for (const name of chartFixtures()) {
      copyFileSync(
        join(CHART_FIXTURES, `${name}.csv`),
        join(workspace, "data", "charts", `${name}.csv`),
      );
    }
    writeFileSync(join(workspace, "notebooks", "charts.md"), chartNotebook("Charts"));
    writeFileSync(join(workspace, "notebooks", "every.md"), chartNotebook("Every template"));
  }
  copyFileSync(
    join(REPO, "examples", "demo", "notebooks", "demo.md"),
    join(workspace, "notebooks", "demo.md"),
  );
  // CI runners have no keychain. The file backend can store new secrets, such as tokens.
  const settings = join(workspace, "stelle.toml");
  writeFileSync(
    settings,
    readFileSync(settings, "utf8").replace('backend = "keyring"', `backend = "${secrets}"`),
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
    {
      cwd: REPO,
      stdio: "ignore",
      env: {
        ...process.env,
        STELLE_CONFIG_DIR: config,
        STELLE_SECRETS_PASSPHRASE: "e2e-only-passphrase",
      },
    },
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
        rmSync(config, { recursive: true, force: true });
      }
    },
  };
}
