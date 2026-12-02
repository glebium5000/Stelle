import {
  Input,
  Label,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@stelle/ui";
import { useEffect, useId, useState } from "react";
import type { Column } from "../../api/types";
import {
  AGGREGATE_LABELS,
  AGGREGATES,
  type Aggregate,
  CHART_KINDS,
  type ChartKind,
  type ChartForm as Form,
  KIND_LABELS,
} from "../../notebooks/chart-spec";

const NONE = "__none__";

function Pick({
  label,
  value,
  options,
  disabled,
  onChange,
}: {
  label: string;
  value: string;
  options: { value: string; label: string }[];
  disabled?: boolean;
  onChange: (value: string) => void;
}) {
  const id = useId();
  return (
    <div className="flex min-w-0 flex-col gap-0.5">
      <Label htmlFor={id}>{label}</Label>
      <Select value={value} onValueChange={onChange} disabled={disabled}>
        <SelectTrigger id={id} aria-label={label} className="h-6 w-36 text-xs">
          <SelectValue />
        </SelectTrigger>
        <SelectContent>
          {options.map((o) => (
            <SelectItem key={o.value} value={o.value}>
              {o.label}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
    </div>
  );
}

/** The fields each kind of chart uses. The rest are switched off, not hidden, so the row doesn't jump. */
const USES: Record<ChartKind, { y: boolean; aggregate: boolean }> = {
  line: { y: true, aggregate: true },
  bar: { y: true, aggregate: true },
  scatter: { y: true, aggregate: true },
  histogram: { y: false, aggregate: false },
  heatmap: { y: true, aggregate: true },
  boxplot: { y: true, aggregate: false },
};

/**
 * The small form that writes a chart's spec: kind, x, y, colour, aggregation and title.
 * Every change calls `onChange` with the whole form.
 */
export function ChartForm({
  form,
  columns,
  onChange,
}: {
  form: Form;
  columns: Column[];
  onChange: (form: Form) => void;
}) {
  const titleId = useId();
  const [title, setTitle] = useState(form.title);
  useEffect(() => setTitle(form.title), [form.title]);
  const fields = [
    { value: NONE, label: "None" },
    ...columns.map((c) => ({ value: c.name, label: c.name })),
  ];
  const pick = (value: string | null) => value ?? NONE;
  const picked = (value: string) => (value === NONE ? null : value);
  const uses = USES[form.kind];
  const noColumns = columns.length === 0;

  return (
    <fieldset className="flex flex-wrap items-end gap-x-3 gap-y-1.5" aria-label="Chart form">
      <Pick
        label="Chart"
        value={form.kind}
        options={CHART_KINDS.map((k) => ({ value: k, label: KIND_LABELS[k] }))}
        onChange={(kind) => onChange({ ...form, kind: kind as ChartKind })}
      />
      <Pick
        label="X"
        value={pick(form.x)}
        options={fields}
        disabled={noColumns}
        onChange={(x) => onChange({ ...form, x: picked(x) })}
      />
      <Pick
        label="Y"
        value={pick(form.y)}
        options={fields}
        disabled={noColumns || !uses.y}
        onChange={(y) => onChange({ ...form, y: picked(y) })}
      />
      <Pick
        label="Colour"
        value={pick(form.colour)}
        options={fields}
        disabled={noColumns}
        onChange={(colour) => onChange({ ...form, colour: picked(colour) })}
      />
      <Pick
        label="Aggregation"
        value={form.aggregate}
        options={AGGREGATES.map((a) => ({ value: a, label: AGGREGATE_LABELS[a] }))}
        disabled={!uses.aggregate}
        onChange={(aggregate) => onChange({ ...form, aggregate: aggregate as Aggregate })}
      />
      <div className="flex min-w-40 flex-1 flex-col gap-0.5">
        <Label htmlFor={titleId}>Title</Label>
        <Input
          id={titleId}
          value={title}
          className="h-6 text-xs"
          onChange={(e) => setTitle(e.target.value)}
          onBlur={() => title !== form.title && onChange({ ...form, title })}
          onKeyDown={(e) => {
            if (e.key === "Enter") e.currentTarget.blur();
          }}
        />
      </div>
    </fieldset>
  );
}
