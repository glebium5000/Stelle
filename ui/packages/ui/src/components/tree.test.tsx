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

const flatNodes: TreeNode[] = [
  { id: "x", text: "first", label: "first" },
  { id: "y", text: "second", label: "second" },
  {
    id: "f",
    text: "folder",
    label: "folder",
    children: [{ id: "f1", text: "inner", label: "inner" }],
  },
];

test("a click opens a leaf when activateOnClick is set, and the selected row is marked", () => {
  const onActivate = vi.fn();
  render(
    <Tree
      label="Requests"
      nodes={flatNodes}
      expanded={new Set()}
      onExpandedChange={() => {}}
      onActivate={onActivate}
      activateOnClick
      selected="y"
    />,
  );
  fireEvent.click(screen.getByRole("treeitem", { name: "first" }));
  expect(onActivate).toHaveBeenCalledWith(expect.objectContaining({ id: "x" }));
  expect(screen.getByRole("treeitem", { name: "second" }).className).toContain("bg-accent-soft");
});

test("Alt+Down and Alt+Up move a node past its neighbour", () => {
  const onMove = vi.fn();
  render(
    <Tree
      label="Requests"
      nodes={flatNodes}
      expanded={new Set()}
      onExpandedChange={() => {}}
      onMove={onMove}
    />,
  );
  const first = screen.getByRole("treeitem", { name: "first" });
  fireEvent.keyDown(first, { key: "ArrowDown", altKey: true });
  expect(onMove).toHaveBeenLastCalledWith(
    expect.objectContaining({ id: "x" }),
    expect.objectContaining({ id: "y" }),
    "after",
  );
  fireEvent.keyDown(screen.getByRole("treeitem", { name: "second" }), {
    key: "ArrowUp",
    altKey: true,
  });
  expect(onMove).toHaveBeenLastCalledWith(
    expect.objectContaining({ id: "y" }),
    expect.objectContaining({ id: "x" }),
    "before",
  );
});

test("dropping on a node that holds others puts the node inside", () => {
  const onMove = vi.fn();
  render(
    <Tree
      label="Requests"
      nodes={flatNodes}
      expanded={new Set()}
      onExpandedChange={() => {}}
      onMove={onMove}
      canHold={(n) => n.id === "f"}
    />,
  );
  const source = screen.getByRole("treeitem", { name: "first" });
  const folder = screen.getByRole("treeitem", { name: "folder" });
  expect(source.getAttribute("draggable")).toBe("true");
  const data = { setData: vi.fn(), effectAllowed: "", dropEffect: "" };
  fireEvent.dragStart(source, { dataTransfer: data });
  folder.getBoundingClientRect = () => ({ top: 0, height: 24 }) as DOMRect;
  fireEvent.dragOver(folder, { dataTransfer: data, clientY: 12 });
  fireEvent.drop(folder, { dataTransfer: data, clientY: 12 });
  expect(onMove).toHaveBeenCalledWith(
    expect.objectContaining({ id: "x" }),
    expect.objectContaining({ id: "f" }),
    "inside",
  );
});
