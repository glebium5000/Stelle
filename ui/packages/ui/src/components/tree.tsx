import { ChevronRight } from "lucide-react";
import { type KeyboardEvent, type ReactNode, useMemo, useRef, useState } from "react";
import { cn } from "../lib/cn";

export type TreeNode = {
  id: string;
  label: ReactNode;
  /** Plain text for type-ahead and the native tooltip. */
  text: string;
  icon?: ReactNode;
  /** Right-aligned detail, such as a type or a row count. */
  meta?: ReactNode;
  children?: TreeNode[];
  /** True when the node can expand but its children aren't loaded yet. */
  hasChildren?: boolean;
  tone?: "normal" | "muted" | "danger";
};

type Flat = { node: TreeNode; depth: number; parent: string | null; expandable: boolean };

function flatten(nodes: TreeNode[], expanded: ReadonlySet<string>): Flat[] {
  const out: Flat[] = [];
  const walk = (list: TreeNode[], depth: number, parent: string | null) => {
    for (const node of list) {
      const expandable = Boolean(node.hasChildren || node.children?.length);
      out.push({ node, depth, parent, expandable });
      if (expandable && expanded.has(node.id) && node.children) {
        walk(node.children, depth + 1, node.id);
      }
    }
  };
  walk(nodes, 0, null);
  return out;
}

/**
 * A keyboard-driven tree (WAI-ARIA tree pattern). Up and Down move, Right opens or
 * steps in, Left closes or steps out, Home and End jump, Enter activates.
 */
export function Tree({
  nodes,
  expanded,
  onExpandedChange,
  onActivate,
  label,
  className,
  renderActions,
}: {
  nodes: TreeNode[];
  expanded: ReadonlySet<string>;
  onExpandedChange: (id: string, open: boolean) => void;
  onActivate?: (node: TreeNode) => void;
  label: string;
  className?: string;
  renderActions?: (node: TreeNode) => ReactNode;
}) {
  const flat = useMemo(() => flatten(nodes, expanded), [nodes, expanded]);
  const [focused, setFocused] = useState<string | null>(null);
  const refs = useRef(new Map<string, HTMLDivElement>());
  const current = flat.find((f) => f.node.id === focused) ? focused : (flat[0]?.node.id ?? null);

  const focus = (id: string | undefined) => {
    if (!id) return;
    setFocused(id);
    refs.current.get(id)?.focus();
  };

  const onKeyDown = (event: KeyboardEvent<HTMLDivElement>, index: number) => {
    const item = flat[index];
    if (!item) return;
    const { node, expandable, parent } = item;
    const isOpen = expanded.has(node.id);
    switch (event.key) {
      case "ArrowDown":
        focus(flat[index + 1]?.node.id);
        break;
      case "ArrowUp":
        focus(flat[index - 1]?.node.id);
        break;
      case "Home":
        focus(flat[0]?.node.id);
        break;
      case "End":
        focus(flat[flat.length - 1]?.node.id);
        break;
      case "ArrowRight":
        if (expandable && !isOpen) onExpandedChange(node.id, true);
        else if (expandable) focus(flat[index + 1]?.node.id);
        break;
      case "ArrowLeft":
        if (expandable && isOpen) onExpandedChange(node.id, false);
        else if (parent) focus(parent);
        break;
      case "Enter":
        if (onActivate) onActivate(node);
        else if (expandable) onExpandedChange(node.id, !isOpen);
        break;
      default:
        return;
    }
    event.preventDefault();
  };

  return (
    <div role="tree" aria-label={label} className={cn("flex flex-col py-1", className)}>
      {flat.map((item, index) => {
        const { node, depth, expandable } = item;
        const isOpen = expanded.has(node.id);
        return (
          <div
            key={node.id}
            ref={(el) => {
              if (el) refs.current.set(node.id, el);
              else refs.current.delete(node.id);
            }}
            role="treeitem"
            aria-level={depth + 1}
            aria-expanded={expandable ? isOpen : undefined}
            aria-selected={node.id === current}
            tabIndex={node.id === current ? 0 : -1}
            title={node.text}
            onFocus={() => setFocused(node.id)}
            onKeyDown={(e) => onKeyDown(e, index)}
            onClick={() => {
              setFocused(node.id);
              if (expandable) onExpandedChange(node.id, !isOpen);
            }}
            onDoubleClick={() => onActivate?.(node)}
            className={cn(
              "group flex h-6 cursor-default select-none items-center gap-1 pr-2 text-sm outline-none",
              "hover:bg-sunken focus-visible:bg-accent-soft focus-visible:outline-none",
              node.tone === "muted" && "text-muted",
              node.tone === "danger" && "text-danger",
            )}
            style={{ paddingLeft: `${0.375 + depth * 0.875}rem` }}
          >
            <span className="inline-flex size-3.5 shrink-0 items-center justify-center text-faint">
              {expandable ? (
                <ChevronRight
                  className={cn("size-3 transition-transform", isOpen && "rotate-90")}
                  aria-hidden
                />
              ) : null}
            </span>
            {node.icon ? (
              <span className="inline-flex shrink-0 text-faint [&_svg]:size-3.5">{node.icon}</span>
            ) : null}
            <span className="min-w-0 flex-1 truncate">{node.label}</span>
            {node.meta ? (
              <span className="tabular shrink-0 text-faint text-xs">{node.meta}</span>
            ) : null}
            {renderActions ? (
              <span className="hidden shrink-0 group-focus-within:flex group-hover:flex">
                {renderActions(node)}
              </span>
            ) : null}
          </div>
        );
      })}
    </div>
  );
}
