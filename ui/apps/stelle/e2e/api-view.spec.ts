import { type ChildProcess, spawn } from "node:child_process";
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { createServer, type Server as HttpServer } from "node:http";
import type { AddressInfo } from "node:net";
import { join, resolve } from "node:path";
import { expect, type Page, test } from "@playwright/test";
import { type Server, startServer } from "./server";

/** Set to a folder to keep screenshots of the API view, light and dark, at two widths. */
const SHOTS = process.env.STELLE_SCREENSHOT_DIR;

let server: Server;
let echo: HttpServer;
let echoUrl: string;
let page: Page;
let provider: ChildProcess;
let providerUrl: string;
/** What the echo server last received, to check what Stelle sent. */
let received: { method: string; url: string; headers: Record<string, unknown>; body: string };

test.describe.configure({ mode: "serial" });

/** The fake OAuth 2.0 provider from the Python tests, which signs in without a person. */
function startProvider(): Promise<[ChildProcess, string]> {
  const repo = resolve(import.meta.dirname, "../../../..");
  const child = spawn("uv", ["run", "--project", repo, "python", "-m", "tests.api.oauth_server"], {
    cwd: repo,
    stdio: ["ignore", "pipe", "ignore"],
  });
  return new Promise((done, fail) => {
    child.stdout?.once("data", (chunk: Buffer) => done([child, chunk.toString().trim()]));
    child.once("exit", () => fail(new Error("The fake OAuth provider didn't start.")));
  });
}

function startEcho(): Promise<HttpServer> {
  return new Promise((resolve) => {
    const s = createServer((req, res) => {
      let body = "";
      req.on("data", (c) => {
        body += c;
      });
      req.on("end", () => {
        received = { method: req.method ?? "", url: req.url ?? "", headers: req.headers, body };
        if (req.url?.startsWith("/cookie")) {
          res.setHeader("Set-Cookie", "session=abc123; Path=/; HttpOnly");
        }
        res.setHeader("Content-Type", "application/json");
        res.end(
          JSON.stringify({
            method: req.method,
            path: req.url,
            items: [
              { id: 1, name: "first" },
              { id: 2, name: "second" },
            ],
          }),
        );
      });
    });
    s.listen(0, "127.0.0.1", () => resolve(s));
  });
}

const POSTMAN = {
  info: {
    name: "Shop",
    schema: "https://schema.getpostman.com/json/collection/v2.1.0/collection.json",
  },
  item: [
    {
      name: "List orders",
      request: { method: "GET", url: "{{base}}/orders", header: [] },
    },
    {
      name: "Create order",
      request: {
        method: "POST",
        url: "{{base}}/orders",
        header: [{ key: "Content-Type", value: "application/json" }],
        body: { mode: "raw", raw: '{"sku": "A1"}' },
      },
    },
  ],
};

test.beforeAll(async ({ browser }) => {
  echo = await startEcho();
  echoUrl = `http://127.0.0.1:${(echo.address() as AddressInfo).port}`;
  [provider, providerUrl] = await startProvider();
  // The file backend, so sign-in can store its token.
  server = await startServer(1000, { secrets: "file" });
  // A collection with an environment that points at the echo server.
  const base = join(server.workspace, "collections", "demo");
  mkdirSync(join(base, "environments"), { recursive: true });
  writeFileSync(join(base, "collection.yaml"), "name: demo\n");
  writeFileSync(
    join(base, "environments", "local.yaml"),
    `name: local\nvariables:\n  base: ${echoUrl}\n`,
  );
  writeFileSync(
    join(base, "items.yaml"),
    "name: Items\nmethod: GET\nurl: '{{base}}/items'\nquery:\n  - name: page\n    value: '1'\n",
  );
  mkdirSync(join(server.workspace, "imports"), { recursive: true });
  const oauth = join(server.workspace, "collections", "oauth");
  mkdirSync(oauth, { recursive: true });
  writeFileSync(join(oauth, "collection.yaml"), "name: oauth\n");
  writeFileSync(
    join(oauth, "me.yaml"),
    [
      "name: Me",
      `url: ${providerUrl}/api/me`,
      "auth:",
      "  type: oauth2",
      "  grant: authorization_code",
      `  authorization_url: ${providerUrl}/authorize`,
      `  token_url: ${providerUrl}/token`,
      "  client_id: stelle-test-client",
      "  client_secret: '{{secret:client}}'",
      "",
    ].join("\n"),
  );
  page = await browser.newPage({ deviceScaleFactor: SHOTS ? 2 : 1 });
  await page.goto(server.link());
  for (const [name, value] of [
    ["not_for_echo", "s3cret-value"],
    ["client", "cs-9fK2pQ7vL3xZ8wR4"],
  ]) {
    const saved = await page.request.put(new URL(`/api/secrets/${name}`, page.url()).href, {
      data: { value },
    });
    expect(saved.ok()).toBe(true);
  }
  await page.getByRole("button", { name: "API", exact: true }).click();
});

test.afterAll(async () => {
  provider?.kill();
  await page?.close();
  server?.stop();
  echo?.close();
});

test("opens a saved request, picks an environment and sends it", async () => {
  await page.getByRole("treeitem", { name: /demo/ }).click();
  await page.getByRole("treeitem", { name: /Items/ }).click();
  await expect(page.getByRole("textbox", { name: "URL" })).toHaveValue("{{base}}/items?page=1");
  await page.getByRole("combobox", { name: "Environment" }).click();
  await page.getByRole("option", { name: "local" }).click();
  await page.getByRole("button", { name: "Send" }).click();
  const response = page.getByRole("region", { name: "Response" });
  await expect(response.getByText("200 OK")).toBeVisible();
  expect(received.url).toBe("/items?page=1");
  // The JSONPath filter narrows the tree.
  await response.getByRole("textbox", { name: "JSONPath filter" }).fill("$.items[*].name");
  await expect(response.getByText('"second"')).toBeVisible();
  await expect(response.getByText('"GET"')).toHaveCount(0);
});

test("editing one header changes one line of the file", async () => {
  const file = join(server.workspace, "collections", "demo", "items.yaml");
  writeFileSync(
    file,
    "# Kept as written\nid: req_0123456789ab\nname: Items\nmethod: GET\nurl: '{{base}}/items'\nquery:\n  - name: page\n    value: '1'\nheaders:\n  - name: Accept\n    value: application/json\n",
  );
  const before = readFileSync(file, "utf8").split("\n");
  // A reload reopens the tab from the file as it is now.
  await page.reload();
  await page.getByRole("tab", { name: /Items/ }).click();
  const request = page.getByRole("region", { name: "Request" });
  await request.getByRole("tab", { name: /Headers/ }).click();
  await request.getByRole("textbox", { name: "Headers 1 value" }).fill("text/plain");
  await request.getByRole("textbox", { name: "Headers 1 value" }).press("ControlOrMeta+s");
  await expect(
    page.getByRole("tab", { name: /Items/ }).locator("[title='Unsaved changes']"),
  ).toHaveCount(0);
  const after = readFileSync(file, "utf8").split("\n");
  expect(after.length).toBe(before.length);
  const changed = after.filter((line, i) => line !== before[i]);
  expect(changed).toEqual(["    value: text/plain"]);
});

test("edits, saves with the keyboard and keeps the query in rows", async () => {
  const url = page.getByRole("textbox", { name: "URL" });
  await url.fill("{{base}}/items?page=2&limit=5");
  await page.getByRole("tab", { name: /Params/ }).click();
  await expect(page.getByRole("textbox", { name: "Query parameters 2 value" })).toHaveValue("5");
  await url.press("ControlOrMeta+s");
  await expect(
    page.getByRole("tab", { name: /Items/ }).locator("[title='Unsaved changes']"),
  ).toHaveCount(0);
  await url.press("ControlOrMeta+Enter");
  await expect(page.getByRole("region", { name: "Response" }).getByText("200 OK")).toBeVisible();
  expect(received.url).toBe("/items?page=2&limit=5");
});

test("creates a request in a collection and sends a JSON body", async () => {
  await page.getByRole("treeitem", { name: /demo/ }).click({ button: "right" });
  await page.getByRole("menuitem", { name: "New request" }).click();
  await page.getByRole("textbox", { name: "Name" }).fill("Make item");
  await page.getByRole("button", { name: "Create" }).click();
  await expect(page.getByRole("treeitem", { name: /Make item/ })).toBeVisible();
  await expect(page.getByRole("tab", { name: /Make item/, selected: true })).toBeVisible();
  await page.getByRole("combobox", { name: "Method" }).fill("POST");
  await page.getByRole("textbox", { name: "URL" }).fill("{{base}}/make");
  await page.getByRole("tab", { name: /Body/ }).click();
  await page.getByRole("combobox", { name: "Body type" }).click();
  await page.getByRole("option", { name: "JSON" }).click();
  await page.getByRole("textbox", { name: "JSON body" }).fill('{"a": 1}');
  await page.getByRole("button", { name: "Send" }).click();
  await expect(page.getByRole("region", { name: "Response" }).getByText("200 OK")).toBeVisible();
  expect(received.method).toBe("POST");
  expect(received.body).toBe('{"a": 1}');
});

test("keeps cookies a server sets and lists them by name", async () => {
  await page.getByRole("textbox", { name: "URL" }).fill("{{base}}/cookie");
  await page.getByRole("button", { name: "Send" }).click();
  await page.getByRole("tab", { name: /Cookies/ }).click();
  await expect(page.getByRole("table", { name: "Cookies set" }).getByText("session")).toBeVisible();
  await page.getByRole("button", { name: "Cookies", exact: true }).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByRole("cell", { name: "session", exact: true })).toBeVisible();
  await expect(dialog.getByText("abc123")).toHaveCount(0);
  await page.keyboard.press("Escape");
});

test("copies a saved request as curl", async ({ browserName }) => {
  test.skip(browserName === "firefox", "Firefox won't grant clipboard reads to a test");
  await page.context().grantPermissions(["clipboard-read", "clipboard-write"]);
  await page.getByRole("tab", { name: /Items/ }).click();
  await page.getByRole("button", { name: "Copy as" }).click();
  await page.getByRole("menuitem", { name: "curl (bash)" }).click();
  await expect(page.getByText("Copied as curl (bash)")).toBeVisible();
  const text = await page.evaluate(() => navigator.clipboard.readText());
  expect(text).toContain("curl");
  expect(text).toContain(`${echoUrl}/items`);
});

test("imports a Postman collection after a preview", async () => {
  const file = join(server.workspace, "imports", "shop.postman_collection.json");
  writeFileSync(file, JSON.stringify(POSTMAN));
  await page.getByRole("button", { name: "New", exact: true }).click();
  await page.getByRole("menuitem", { name: "Import" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByRole("radio", { name: "A file on this computer" }).click();
  await dialog.locator("input[type=file]").setInputFiles(file);
  await dialog.getByRole("button", { name: "Preview" }).click();
  await expect(dialog.getByRole("list", { name: "Requests it will create" })).toContainText(
    "list-orders",
  );
  await dialog.getByRole("button", { name: /Import 2/ }).click();
  await expect(page.getByRole("treeitem", { name: /Shop|shop/ })).toBeVisible();
});

test("refuses to send a secret to a host it isn't allowed on", async () => {
  const at = (path: string) => new URL(path, page.url()).href;
  await page.request.put(at("/api/secret-hosts/not_for_echo"), {
    data: { hosts: ["api.example.com"] },
  });
  await page.getByRole("tab", { name: /Make item/ }).click();
  const request = page.getByRole("region", { name: "Request" });
  await request.getByRole("tab", { name: /Headers/ }).click();
  await request.getByRole("textbox", { name: "New headers name" }).fill("X-Token");
  await request
    .getByRole("textbox", { name: /^Headers \d+ value$/ })
    .last()
    .fill("{{secret:not_for_echo}}");
  await page.getByRole("button", { name: "Send" }).click();
  const response = page.getByRole("region", { name: "Response" });
  await expect(response.getByRole("alert")).toContainText("may not be sent to 127.0.0.1");
  await expect(response.getByText("Failed")).toBeVisible();
  expect(JSON.stringify(received)).not.toContain("s3cret-value");
});

test("puts the response beside the request and back", async () => {
  for (const layout of ["below", "beside"]) {
    await page.setViewportSize({ width: 1024, height: 700 });
    const overflow = await page.evaluate(
      () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
    );
    expect(overflow, `page wider than 1024px with the response ${layout}`).toBeLessThanOrEqual(0);
    if (layout === "below") {
      await page.getByRole("button", { name: "Show the response beside the request" }).click();
    }
  }
  await page.getByRole("button", { name: "Show the response below the request" }).click();
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.getByRole("button", { name: "Show the response beside the request" }).click();
  await expect(
    page.getByRole("button", { name: "Show the response below the request" }),
  ).toBeVisible();
  if (SHOTS) {
    for (const width of [1024, 1440]) {
      await page.setViewportSize({ width, height: 800 });
      for (const theme of ["light", "dark"] as const) {
        await page.emulateMedia({ colorScheme: theme });
        await page.screenshot({ path: join(SHOTS, `api-beside-${theme}-${width}.png`) });
      }
    }
    await page.emulateMedia({ colorScheme: "light" });
  }
  await page.getByRole("button", { name: "Show the response below the request" }).click();
  if (SHOTS) {
    await page.getByRole("tab", { name: /Items/ }).click();
    await page.getByRole("button", { name: "Send" }).click();
    await expect(page.getByRole("region", { name: "Response" }).getByText("200 OK")).toBeVisible();
    for (const width of [1024, 1440]) {
      await page.setViewportSize({ width, height: 800 });
      for (const theme of ["light", "dark"] as const) {
        await page.emulateMedia({ colorScheme: theme });
        await page.screenshot({ path: join(SHOTS, `api-${theme}-${width}.png`) });
      }
    }
  }
});

test("signs in with PKCE in the browser and sends with the token", async () => {
  await page.request.put(new URL("/api/secret-hosts/client", page.url()).href, {
    data: { hosts: ["127.0.0.1"] },
  });
  await page.getByRole("treeitem", { name: /oauth/ }).click();
  await page.getByRole("treeitem", { name: /Me/ }).click();
  const request = page.getByRole("region", { name: "Request" });
  await request.getByRole("tab", { name: /Auth/ }).click();
  await expect(request.getByText("no token yet")).toBeVisible();
  const popup = page.waitForEvent("popup");
  await request.getByRole("button", { name: "Sign in" }).click();
  const tab = await popup;
  await tab.waitForLoadState();
  await expect(tab.locator("body")).toContainText("Signed in");
  await tab.close();
  await expect(page.getByText("Signed in. Stelle has the token.")).toBeVisible();
  await expect(request.getByText(/token set/i)).toBeVisible();
  await page.getByRole("button", { name: "Send" }).click();
  await expect(page.getByRole("region", { name: "Response" }).getByText("200 OK")).toBeVisible();
});

test("reopens the open requests after a reload", async () => {
  await page.reload();
  await expect(page.getByRole("tab", { name: /Items/ })).toBeVisible();
  await expect(page.getByRole("tab", { name: /Make item/ })).toBeVisible();
});
