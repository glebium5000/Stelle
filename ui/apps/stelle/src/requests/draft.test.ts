import { expect, test } from "vitest";
import {
  emptyRequest,
  maskedFields,
  normalise,
  sameRequest,
  switchAuth,
  switchBody,
} from "./draft";
import type { RequestDef } from "./types";

test("normalise fills what a file leaves out", () => {
  const def = normalise({ method: "POST", url: "/x" } as RequestDef);
  expect(def.headers).toEqual([]);
  expect(def.body).toEqual({ type: "none" });
  expect(def.auth).toEqual({ type: "inherit" });
});

test("sameRequest treats enabled: true and a missing enabled as the same", () => {
  const a = { ...emptyRequest(), headers: [{ name: "A", value: "1", enabled: true }] };
  const b = { ...emptyRequest(), headers: [{ name: "A", value: "1" }] };
  expect(sameRequest(a, b)).toBe(true);
  expect(sameRequest(a, { ...b, headers: [{ name: "A", value: "2" }] })).toBe(false);
  expect(sameRequest({ ...a, name: "" }, { ...b, name: null })).toBe(true);
});

test("switching body keeps text and rows", () => {
  expect(switchBody({ type: "json", content: '{"a":1}' }, "text")).toEqual({
    type: "text",
    content: '{"a":1}',
    content_type: "text/plain",
  });
  expect(switchBody({ type: "form", fields: [{ name: "a", value: "1" }] }, "multipart")).toEqual({
    type: "multipart",
    parts: [{ name: "a", value: "1" }],
  });
});

test("switching auth keeps a username or token", () => {
  expect(switchAuth({ type: "basic", username: "ana", password: "p" }, "digest")).toEqual({
    type: "digest",
    username: "ana",
    password: "p",
  });
  expect(switchAuth({ type: "bearer", token: "{{secret:t}}" }, "api_key")).toMatchObject({
    value: "{{secret:t}}",
  });
});

test("a masked row stays masked only while it holds the file's value", () => {
  const saved = { ...emptyRequest(), headers: [{ name: "X-Api-Key", value: "sk_live_1" }] };
  const written = [
    { field: "headers[0]", label: "the header X-Api-Key" },
    { field: "auth.token", label: "" },
  ];
  expect([...maskedFields(written, saved, saved)].sort()).toEqual(["auth.token", "headers[0]"]);
  const edited = { ...saved, headers: [{ name: "X-Api-Key", value: "{{secret:key}}" }] };
  expect([...maskedFields(written, edited, saved)]).toEqual(["auth.token"]);
});
