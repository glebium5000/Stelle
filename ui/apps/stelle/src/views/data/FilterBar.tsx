import {
  Button,
  Field,
  Input,
  isNumericType,
  ListFilter,
  Popover,
  PopoverContent,
  PopoverTrigger,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  X,
} from "@stelle/ui";
import { type FormEvent, useState } from "react";
import type { Column } from "../../api/types";
import { FILTER_OPS, type Filter, type FilterOp } from "../../data/sql";

export function filterLabel(f: Filter): string {
  const op = FILTER_OPS.find((o) => o.op === f.op);
  return op?.needsValue ? `${f.column} ${op.label} ${f.value}` : `${f.column} ${op?.label ?? f.op}`;
}

export function AddFilter({
  columns,
  onAdd,
  disabled,
}: {
  columns: Column[];
  onAdd: (filter: Filter) => void;
  disabled?: boolean;
}) {
  const [open, setOpen] = useState(false);
  const [column, setColumn] = useState("");
  const [op, setOp] = useState<FilterOp>("=");
  const [value, setValue] = useState("");
  const needsValue = FILTER_OPS.find((o) => o.op === op)?.needsValue ?? true;
  const chosen = columns.find((c) => c.name === column);

  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (!chosen) return;
    onAdd({ column: chosen.name, op, value, numeric: isNumericType(chosen.type) });
    setValue("");
    setOpen(false);
  };

  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <Button size="sm" variant="ghost" disabled={disabled}>
          <ListFilter /> Filter
        </Button>
      </PopoverTrigger>
      <PopoverContent align="end">
        <form onSubmit={submit} className="flex flex-col gap-2.5">
          <Field label="Column" htmlFor="filter-column">
            <Select value={column} onValueChange={setColumn}>
              <SelectTrigger id="filter-column">
                <SelectValue placeholder="Pick a column" />
              </SelectTrigger>
              <SelectContent>
                {[...new Set(columns.map((c) => c.name))].map((name) => (
                  <SelectItem key={name} value={name}>
                    {name}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </Field>
          <Field label="Condition" htmlFor="filter-op">
            <Select value={op} onValueChange={(v) => setOp(v as FilterOp)}>
              <SelectTrigger id="filter-op">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {FILTER_OPS.map((o) => (
                  <SelectItem key={o.op} value={o.op}>
                    {o.label}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </Field>
          {needsValue ? (
            <Field label="Value" htmlFor="filter-value">
              <Input id="filter-value" value={value} onChange={(e) => setValue(e.target.value)} />
            </Field>
          ) : null}
          <Button type="submit" variant="primary" size="sm" disabled={!chosen} className="self-end">
            Apply filter
          </Button>
        </form>
      </PopoverContent>
    </Popover>
  );
}

export function FilterChips({
  filters,
  onRemove,
}: {
  filters: Filter[];
  onRemove: (index: number) => void;
}) {
  if (filters.length === 0) return null;
  return (
    <div className="flex shrink-0 flex-wrap items-center gap-1 border-line border-b bg-raised px-2 py-1">
      {filters.map((f, i) => (
        <span
          // biome-ignore lint/suspicious/noArrayIndexKey: filters are only appended or removed
          key={i}
          className="inline-flex h-5 items-center gap-1 rounded-xs bg-accent-soft pr-0.5 pl-1.5 text-fg text-xs"
        >
          {filterLabel(f)}
          <button
            type="button"
            aria-label={`Remove filter ${filterLabel(f)}`}
            onClick={() => onRemove(i)}
            className="inline-flex size-4 items-center justify-center rounded-xs text-muted hover:bg-accent/15 hover:text-fg"
          >
            <X className="size-3" />
          </button>
        </span>
      ))}
    </div>
  );
}
