import { render } from "@testing-library/react";
import { expect, test } from "vitest";
import { Markdown, renderMarkdown } from "./markdown";

test("renders headings, lists, code and tables", () => {
  const { container } = render(
    <Markdown
      source={
        "# Revenue\n\nMonthly *totals* with `sum()`.\n\n- one\n- two\n\n| a | b |\n| - | - |\n| 1 | 2 |\n"
      }
    />,
  );
  expect(container.querySelector("h1")?.textContent).toBe("Revenue");
  expect(container.querySelector("em")?.textContent).toBe("totals");
  expect(container.querySelector("code")?.textContent).toBe("sum()");
  expect(container.querySelectorAll("li")).toHaveLength(2);
  expect(container.querySelectorAll("td")).toHaveLength(2);
});

test("raw HTML is shown as text, never run", () => {
  const html = renderMarkdown(
    'Hello <script>alert(1)</script> <img src=x onerror="alert(2)"> <b onclick="x()">bold</b>',
  );
  expect(html).not.toContain("<script");
  expect(html).not.toContain("<img");
  expect(html).not.toContain("<b ");
  expect(html).toContain("&lt;script&gt;");
});

test("unsafe links lose their address", () => {
  const html = renderMarkdown("[click](javascript:alert(1)) and [data](data:text/html,<b>x</b>)");
  expect(html).not.toContain("javascript:");
  expect(html).not.toContain("data:text/html");
});

test("links open in a new tab without handing over the page", () => {
  const { container } = render(<Markdown source="See [the docs](https://example.com/docs)." />);
  const link = container.querySelector("a");
  expect(link?.getAttribute("href")).toBe("https://example.com/docs");
  expect(link?.getAttribute("target")).toBe("_blank");
  expect(link?.getAttribute("rel")).toBe("noopener noreferrer");
});

test("images become their alt text, so nothing is fetched", () => {
  const { container } = render(
    <Markdown source="![Revenue chart](https://example.com/track.png) and ![](x.png)" />,
  );
  expect(container.querySelector("img")).toBeNull();
  const stand = Array.from(container.querySelectorAll(".st-image")).map((n) => n.textContent);
  expect(stand).toEqual(["Revenue chart", "image"]);
});
