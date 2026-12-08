import { describe, expect, test } from "vitest";
import { composeUrl, fromBar, parseQuery, variablesIn } from "./url";

describe("parseQuery", () => {
  test("splits pairs and keeps order and repeats", () => {
    expect(parseQuery("a=1&b=2&a=3")).toEqual([
      { name: "a", value: "1" },
      { name: "b", value: "2" },
      { name: "a", value: "3" },
    ]);
  });

  test("a name without a value, and an = inside the value", () => {
    expect(parseQuery("flag&q=a=b")).toEqual([
      { name: "flag", value: "" },
      { name: "q", value: "a=b" },
    ]);
  });

  test("decodes escapes and keeps broken ones", () => {
    expect(parseQuery("q=a%20b&bad=%zz")).toEqual([
      { name: "q", value: "a b" },
      { name: "bad", value: "%zz" },
    ]);
  });

  test("keeps variables as written", () => {
    expect(parseQuery("key={{api_key}}")).toEqual([{ name: "key", value: "{{api_key}}" }]);
  });
});

describe("composeUrl", () => {
  test("adds the enabled rows", () => {
    expect(
      composeUrl("/orders", [
        { name: "page", value: "2" },
        { name: "debug", value: "1", enabled: false },
        { name: "all", value: "" },
      ]),
    ).toBe("/orders?page=2&all");
  });

  test("joins onto a URL that has a query, and keeps the fragment last", () => {
    expect(composeUrl("https://x.test/a?z=1#top", [{ name: "b", value: "2" }])).toBe(
      "https://x.test/a?z=1&b=2#top",
    );
  });

  test("no rows leaves the URL alone", () => {
    expect(composeUrl("{{base}}/a?x=1", [])).toBe("{{base}}/a?x=1");
  });
});

describe("fromBar", () => {
  test("moves the query string into rows and keeps disabled rows", () => {
    const disabled = { name: "debug", value: "1", enabled: false };
    expect(fromBar("/orders?page=3&sort=desc", [{ name: "page", value: "2" }, disabled])).toEqual({
      url: "/orders",
      query: [{ name: "page", value: "3" }, { name: "sort", value: "desc" }, disabled],
    });
  });

  test("round-trips with composeUrl", () => {
    const query = [
      { name: "a", value: "1" },
      { name: "b", value: "{{x}}" },
    ];
    const text = composeUrl("https://api.test/v1#frag", query);
    expect(fromBar(text, [])).toEqual({ url: "https://api.test/v1#frag", query });
  });

  test("a URL without a query empties the enabled rows", () => {
    expect(fromBar("/a", [{ name: "p", value: "1" }])).toEqual({ url: "/a", query: [] });
  });
});

test("variablesIn finds names and secrets once each", () => {
  expect(variablesIn("{{base}}/x/{{ id }}?k={{secret:key}}&again={{base}}")).toEqual([
    "base",
    "id",
    "secret:key",
  ]);
});
