import { describe, expect, it } from "vitest";
import { useRequests } from "../../requests/store";
import { secretsIn } from "./EnvironmentDialog";
import { draftFromSent } from "./HistoryPanel";
import { hexDump } from "./ResponsePane";

describe("secretsIn", () => {
  it("finds whole and embedded references once each", () => {
    expect(secretsIn("secret:token")).toEqual(["token"]);
    expect(secretsIn("Bearer {{secret:token}} {{ secret:other }} {{secret:token}}")).toEqual([
      "token",
      "other",
    ]);
    expect(secretsIn("plain value")).toEqual([]);
  });
});

describe("hexDump", () => {
  it("shows offset, hex and printable text", () => {
    const line = hexDump(new Uint8Array([0x48, 0x69, 0x00]));
    expect(line).toBe(`00000000  48 69 00${" ".repeat(39)}  Hi.`);
  });

  it("says how much it left out", () => {
    expect(hexDump(new Uint8Array(40), 16)).toContain("more");
  });
});

describe("draftFromSent", () => {
  it("drops redacted headers and splits the query", () => {
    const draft = draftFromSent({
      method: "POST",
      url: "https://api.example.com/items?page=2",
      headers: [
        { name: "Authorization", value: "[redacted]" },
        { name: "Content-Type", value: "application/json" },
        { name: "Accept", value: "*/*" },
      ],
      body: '{"a":1}',
    });
    expect(draft.url).toBe("https://api.example.com/items");
    expect(draft.query).toEqual([{ name: "page", value: "2" }]);
    expect(draft.headers).toEqual([{ name: "Accept", value: "*/*" }]);
    expect(draft.body).toEqual({ type: "json", content: '{"a":1}' });
  });
});

describe("the request store", () => {
  it("clears a tab's problem once the draft changes", () => {
    const store = useRequests.getState();
    const key = store.openNew("demo");
    store.setTab(key, { problem: "The request has no URL." });
    store.update(key, (d) => ({ ...d, url: "https://example.com" }));
    expect(useRequests.getState().tabs.find((t) => t.key === key)?.problem).toBeNull();
  });
});
