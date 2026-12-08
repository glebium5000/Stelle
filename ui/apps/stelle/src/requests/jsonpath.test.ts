import { expect, test } from "vitest";
import { JsonPathError, query } from "./jsonpath";

const doc = {
  data: [
    { id: 1, status: "paid", total: 120, customer: { name: "Ana" } },
    { id: 2, status: "open", total: 40, customer: { name: "Ben" } },
    { id: 3, status: "paid", total: 99.5 },
  ],
  "page info": { next: null, size: 3 },
};

test.each([
  ["$", [doc]],
  ["$.data[0].id", [1]],
  ["$.data[-1].id", [3]],
  ["$.data[*].id", [1, 2, 3]],
  ["$.data[0:2].id", [1, 2]],
  ["$['page info'].size", [3]],
  ["$..name", ["Ana", "Ben"]],
  ["$.data[?(@.status == 'paid')].id", [1, 3]],
  ["$.data[?(@.total > 50)].id", [1, 3]],
  ["$.data[?(@.customer.name != 'Ana')].id", [2]],
  ["$.data[?(@.customer)].id", [1, 2]],
  ["$.data[9].id", []],
  ["$.nothing", []],
])("%s", (path, expected) => {
  expect(query(doc, path)).toEqual(expected);
});

test.each(["data", "$.", "$[1", "$.data[?(@.a ~ 1)]", "$[foo]", "$.data[?(@.s == paid)]"])(
  "%s is refused with a reason",
  (path) => {
    expect(() => query(doc, path)).toThrow(JsonPathError);
  },
);
