import { fireEvent, render, screen } from "@testing-library/react";
import { useState } from "react";
import { expect, test, vi } from "vitest";
import { Tree, type TreeNode } from "./tree";

const nodes: TreeNode[] = [
  {
    id: "a",
    text: "transactions",
    label: "transactions",
    children: [
      { id: "a1", text: "amount", label: "amount", meta: "decimal" },
      { id: "a2", text: "country", label: "country" },
    ],
  },
  { id: "b", text: "customers", label: "customers", hasChildren: true },
];

function Harness({ onActivate }: { onActivate: (n: TreeNode) => void }) {
  const [expanded, setExpanded] = useState<ReadonlySet<string>>(new Set());
  return (
    <Tree
      label="Sources"
      nodes={nodes}
      expanded={expanded}
      onActivate={onActivate}
      onExpandedChange={(id, open) =>
        setExpanded((prev) => {
          const next = new Set(prev);
          if (open) next.add(id);
          else next.delete(id);
          return next;
        })
      }
    />
  );
}

test("arrow keys open, move through and close the tree", () => {
  const onActivate = vi.fn();
  render(<Harness onActivate={onActivate} />);
  const first = screen.getByRole("treeitem", { name: /transactions/ });
  expect(first.getAttribute("tabindex")).toBe("0");
  expect(screen.queryByRole("treeitem", { name: /amount/ })).toBeNull();

  first.focus();
  fireEvent.keyDown(first, { key: "ArrowRight" });
  expect(first.getAttribute("aria-expanded")).toBe("true");
  expect(screen.getByRole("treeitem", { name: /amount/ })).toBeTruthy();

  fireEvent.keyDown(first, { key: "ArrowDown" });
  const amount = screen.getByRole("treeitem", { name: /amount/ });
  expect(document.activeElement).toBe(amount);
  expect(amount.getAttribute("aria-level")).toBe("2");

  fireEvent.keyDown(amount, { key: "Enter" });
  expect(onActivate).toHaveBeenCalledWith(expect.objectContaining({ id: "a1" }));

  fireEvent.keyDown(amount, { key: "ArrowLeft" });
  expect(document.activeElement).toBe(first);
  fireEvent.keyDown(first, { key: "ArrowLeft" });
  expect(first.getAttribute("aria-expanded")).toBe("false");

  fireEvent.keyDown(first, { key: "End" });
  expect(document.activeElement).toBe(screen.getByRole("treeitem", { name: /customers/ }));
});
