import { Button, Checkbox, cn, Eye, EyeOff, Trash2 } from "@stelle/ui";
import { useState } from "react";
import type { Row } from "../../requests/types";

const cell =
  "h-7 w-full min-w-0 bg-transparent px-2 font-mono text-sm outline-none placeholder:text-faint focus:bg-accent-soft";

/**
 * Name and value rows that can be switched off. Typing in the blank row at the end
 * adds a row. Rows in `masked` hold a credential written out in the file: their value
 * shows as dots until revealed.
 */
export function RowsTable({
  rows,
  onChange,
  label,
  namePlaceholder = "Name",
  valuePlaceholder = "Value",
  masked,
  canDisable = true,
  renderExtra,
}: {
  rows: Row[];
  onChange: (rows: Row[]) => void;
  label: string;
  namePlaceholder?: string;
  valuePlaceholder?: string;
  masked?: (index: number) => boolean;
  canDisable?: boolean;
  /** Something after a row's value, such as a "move to the secret store" button. */
  renderExtra?: (index: number) => React.ReactNode;
}) {
  const [revealed, setRevealed] = useState<ReadonlySet<number>>(new Set());
  const set = (index: number, patch: Partial<Row>) =>
    onChange(rows.map((r, i) => (i === index ? { ...r, ...patch } : r)));
  const remove = (index: number) => onChange(rows.filter((_, i) => i !== index));
  const add = (patch: Partial<Row>) => onChange([...rows, { name: "", value: "", ...patch }]);

  return (
    <table className="w-full table-fixed border-collapse text-sm" aria-label={label}>
      <colgroup>
        {canDisable ? <col className="w-8" /> : null}
        <col className="w-[38%]" />
        <col />
        <col className="w-8" />
      </colgroup>
      <tbody>
        {rows.map((row, index) => {
          const hidden = masked?.(index) === true && !revealed.has(index);
          const off = row.enabled === false;
          return (
            // Rows have no stable id; the index is their identity in the file too.
            // biome-ignore lint/suspicious/noArrayIndexKey: see above
            <tr key={index} className={cn("border-line border-b", off && "text-faint")}>
              {canDisable ? (
                <td className="text-center">
                  <Checkbox
                    aria-label={`Send ${row.name || "this row"}`}
                    checked={!off}
                    onCheckedChange={(v) => set(index, { enabled: v === true ? undefined : false })}
                  />
                </td>
              ) : null}
              <td className="border-line border-r">
                <input
                  aria-label={`${label} ${index + 1} name`}
                  className={cell}
                  value={row.name}
                  placeholder={namePlaceholder}
                  onChange={(e) => set(index, { name: e.target.value })}
                />
              </td>
              <td>
                <div className="flex items-center">
                  <input
                    aria-label={`${label} ${index + 1} value`}
                    className={cell}
                    type={hidden ? "password" : "text"}
                    value={row.value}
                    placeholder={valuePlaceholder}
                    onChange={(e) => set(index, { value: e.target.value })}
                    autoComplete="off"
                  />
                  {masked?.(index) ? (
                    <Button
                      variant="ghost"
                      size="icon-sm"
                      aria-label={hidden ? "Show the value" : "Hide the value"}
                      onClick={() =>
                        setRevealed((prev) => {
                          const next = new Set(prev);
                          if (next.has(index)) next.delete(index);
                          else next.add(index);
                          return next;
                        })
                      }
                    >
                      {hidden ? <Eye aria-hidden /> : <EyeOff aria-hidden />}
                    </Button>
                  ) : null}
                  {renderExtra?.(index)}
                </div>
              </td>
              <td className="text-center">
                <Button
                  variant="ghost"
                  size="icon-sm"
                  aria-label={`Remove ${row.name || "this row"}`}
                  onClick={() => remove(index)}
                >
                  <Trash2 aria-hidden />
                </Button>
              </td>
            </tr>
          );
        })}
        <tr className="border-line border-b">
          {canDisable ? <td /> : null}
          <td className="border-line border-r">
            <input
              aria-label={`New ${label.toLowerCase()} name`}
              className={cell}
              value=""
              placeholder={namePlaceholder}
              onChange={(e) => add({ name: e.target.value })}
            />
          </td>
          <td>
            <input
              aria-label={`New ${label.toLowerCase()} value`}
              className={cell}
              value=""
              placeholder={valuePlaceholder}
              onChange={(e) => add({ value: e.target.value })}
            />
          </td>
          <td />
        </tr>
      </tbody>
    </table>
  );
}
