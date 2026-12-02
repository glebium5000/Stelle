import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import type { NotebookInfo } from "../../api/types";
import { renderWithClient } from "../../test-utils";
import { NotebookList } from "./NotebookList";

const info = (name: string, change: Partial<NotebookInfo> = {}): NotebookInfo => ({
  name,
  path: `notebooks/${name}.md`,
  modified_at: "2026-12-02T10:00:00Z",
  size_bytes: 120,
  cells: 3,
  unsaved: false,
  ...change,
});

let notebooks: NotebookInfo[] = [];
let requests: { method: string; url: string; body: unknown }[] = [];

beforeEach(() => {
  notebooks = [info("demo"), info("scratch", { unsaved: true })];
  requests = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init: RequestInit = {}) => {
      const method = init.method ?? "GET";
      const body = init.body ? (JSON.parse(String(init.body)) as Record<string, string>) : null;
      requests.push({ method, url, body });
      if (url === "/api/actions/data_list_notebooks") {
        return Response.json({ status: "ok", action: "x", output: { notebooks } });
      }
      if (url === "/api/data/notebooks" && method === "POST") {
        const name = body?.name ?? "";
        if (notebooks.some((n) => n.name === name)) {
          return Response.json(
            { code: "notebook_exists", message: `There's already a notebook called '${name}'.` },
            { status: 409 },
          );
        }
        notebooks = [...notebooks, info(name)];
        return Response.json(info(name));
      }
      const rename = /^\/api\/data\/notebooks\/([^/]+)\/rename$/.exec(url);
      if (rename) {
        const old = decodeURIComponent(rename[1] ?? "");
        const next = body?.new_name ?? "";
        notebooks = notebooks.map((n) => (n.name === old ? info(next) : n));
        return Response.json(info(next));
      }
      const remove = /^\/api\/data\/notebooks\/([^/]+)$/.exec(url);
      if (remove && method === "DELETE") {
        const name = decodeURIComponent(remove[1] ?? "");
        notebooks = notebooks.filter((n) => n.name !== name);
        return Response.json({ deleted: name });
      }
      return Response.json({ code: "not_found", message: "Nothing here." }, { status: 404 });
    }),
  );
});
afterEach(() => vi.unstubAllGlobals());

test("lists notebooks, marks the open one and the ones with unsaved changes", async () => {
  const onOpen = vi.fn();
  renderWithClient(<NotebookList open="demo" onOpen={onOpen} />);
  const list = await screen.findByRole("list", { name: "Notebooks" });
  const items = within(list).getAllByRole("listitem");
  expect(items.map((i) => i.querySelector("button")?.textContent)).toEqual(["demo", "scratch"]);
  expect(within(list).getByRole("button", { name: "demo" }).getAttribute("aria-current")).toBe(
    "page",
  );
  expect(
    within(items[1] as HTMLElement).getByRole("img", { name: "unsaved changes" }),
  ).toBeTruthy();
  fireEvent.click(within(list).getByRole("button", { name: /^scratch/ }));
  expect(onOpen).toHaveBeenCalledWith("scratch");
});

test("an empty workspace says how to start", async () => {
  notebooks = [];
  renderWithClient(<NotebookList open={null} onOpen={() => {}} />);
  expect(await screen.findByText(/No notebooks yet/)).toBeTruthy();
});

test("creating a notebook opens it, and a taken name shows the server's message", async () => {
  const onOpen = vi.fn();
  renderWithClient(<NotebookList open={null} onOpen={onOpen} />);
  await screen.findByRole("list", { name: "Notebooks" });
  fireEvent.click(screen.getByRole("button", { name: "New notebook" }));
  const field = screen.getByRole("textbox", { name: "Name of the new notebook" });
  fireEvent.change(field, { target: { value: "demo" } });
  fireEvent.click(screen.getByRole("button", { name: "Create" }));
  expect((await screen.findByRole("alert")).textContent).toContain("already a notebook");
  expect(onOpen).not.toHaveBeenCalled();

  fireEvent.change(field, { target: { value: " Q3 report " } });
  fireEvent.click(screen.getByRole("button", { name: "Create" }));
  await waitFor(() => expect(onOpen).toHaveBeenCalledWith("Q3 report"));
  expect(await screen.findByRole("button", { name: "Q3 report" })).toBeTruthy();
});

test("renaming the open notebook follows it to its new name", async () => {
  const onOpen = vi.fn();
  renderWithClient(<NotebookList open="demo" onOpen={onOpen} />);
  await screen.findByRole("list", { name: "Notebooks" });
  fireEvent.click(screen.getByRole("button", { name: "Rename demo" }));
  const field = screen.getByRole("textbox", { name: "New name for demo" });
  fireEvent.change(field, { target: { value: "payments" } });
  fireEvent.click(screen.getByRole("button", { name: "Rename" }));
  await waitFor(() => expect(onOpen).toHaveBeenCalledWith("payments"));
  expect(requests.find((r) => r.url.endsWith("/rename"))).toMatchObject({
    url: "/api/data/notebooks/demo/rename",
    body: { new_name: "payments" },
  });
});

test("deleting asks first, and keeping it deletes nothing", async () => {
  const onOpen = vi.fn();
  renderWithClient(<NotebookList open="scratch" onOpen={onOpen} />);
  await screen.findByRole("list", { name: "Notebooks" });
  fireEvent.click(screen.getByRole("button", { name: "Delete scratch" }));
  const dialog = await screen.findByRole("dialog");
  expect(dialog.textContent).toContain("Delete scratch?");
  expect(dialog.textContent).toContain("notebooks/scratch.md");
  expect(dialog.textContent).toContain("Its unsaved edits go too.");
  fireEvent.click(within(dialog).getByRole("button", { name: "Keep it" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(requests.some((r) => r.method === "DELETE")).toBe(false);

  fireEvent.click(screen.getByRole("button", { name: "Delete scratch" }));
  fireEvent.click(
    within(await screen.findByRole("dialog")).getByRole("button", { name: "Delete notebook" }),
  );
  await waitFor(() => expect(onOpen).toHaveBeenCalledWith(null));
  expect(requests.find((r) => r.method === "DELETE")?.url).toBe("/api/data/notebooks/scratch");
  await waitFor(() => expect(screen.queryByRole("button", { name: /^scratch/ })).toBeNull());
});
