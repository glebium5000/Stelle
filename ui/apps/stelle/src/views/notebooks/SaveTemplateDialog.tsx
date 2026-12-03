import {
  Button,
  Checkbox,
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  Field,
  Input,
  Label,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  toast,
} from "@stelle/ui";
import { keepPreviousData, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useId, useState } from "react";
import { ApiError } from "../../api/client";
import type {
  Column,
  NotebookCell,
  SaveScope,
  SaveTemplateArgs,
  SlotKind,
  SlotPick,
  TemplateGroup,
} from "../../api/types";
import { CHART_TEMPLATES_KEY, saveDraft, saveTemplate } from "../../notebooks/charts";

export const TYPING_PAUSE_MS = 300;

const GROUPS: { value: TemplateGroup; label: string }[] = [
  { value: "general", label: "General" },
  { value: "fraud", label: "Fraud and AML" },
  { value: "product", label: "Product and games" },
  { value: "finance", label: "Finance" },
];

const KINDS: { value: SlotKind; label: string }[] = [
  { value: "temporal", label: "Date or time" },
  { value: "quantitative", label: "Number" },
  { value: "nominal", label: "Category" },
  { value: "ordinal", label: "Ordered" },
  { value: "id", label: "Id" },
];

const SCOPES: { value: SaveScope; label: string }[] = [
  { value: "workspace", label: "This workspace" },
  { value: "user", label: "All my workspaces" },
];

/** What you changed about one column's slot. Anything left out is the server's choice. */
type Edit = { off?: boolean; slot?: string; kind?: SlotKind; optional?: boolean };

/** The value, a moment after it stops changing. */
function usePaused<T>(value: T, ms: number): T {
  const [paused, setPaused] = useState(value);
  useEffect(() => {
    const timer = setTimeout(() => setPaused(value), ms);
    return () => clearTimeout(timer);
  }, [value, ms]);
  return paused;
}

const startingName = (cell: NotebookCell) => {
  const words = (cell.id ?? "").replace(/_/g, " ").trim();
  return words ? `${words.charAt(0).toUpperCase()}${words.slice(1)}` : "My chart";
};

export type SaveTemplateDialogProps = {
  notebook: string;
  /** The chart cell to save. */
  cell: NotebookCell;
  open: boolean;
  onOpenChange: (open: boolean) => void;
};

/**
 * Save a chart cell as a template: name it, pick the columns that become slots and
 * their kinds, and see the file before it is written.
 */
export function SaveTemplateDialog({
  notebook,
  cell,
  open,
  onOpenChange,
}: SaveTemplateDialogProps) {
  const queryClient = useQueryClient();
  const [name, setName] = useState(() => startingName(cell));
  const [group, setGroup] = useState<TemplateGroup>("general");
  const [question, setQuestion] = useState("");
  const [scope, setScope] = useState<SaveScope>("workspace");
  const [replace, setReplace] = useState(false);
  const [edits, setEdits] = useState<Record<string, Edit>>({});
  /** The columns the chart's spec uses, from the last draft that had them. */
  const [columns, setColumns] = useState<Column[]>([]);
  const [resolved, setResolved] = useState<Record<string, SlotPick>>({});
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);
  const nameId = useId();
  const questionId = useId();
  const groupId = useId();
  const scopeId = useId();
  const replaceId = useId();

  const edited = Object.keys(edits).length > 0;
  const slots: SlotPick[] = edited
    ? columns
        .filter((c) => !edits[c.name]?.off)
        .map((c) => {
          const edit = edits[c.name] ?? {};
          return {
            column: c.name,
            slot: edit.slot?.trim() || null,
            kind: edit.kind ?? null,
            required: !edit.optional,
          };
        })
    : [];
  const args: SaveTemplateArgs = {
    notebook,
    cell: cell.key,
    name: name.trim(),
    group,
    question: question.trim() || null,
    slots,
    replace,
    scope,
  };
  const paused = usePaused(args, TYPING_PAUSE_MS);
  const nothingPicked = edited && slots.length === 0;
  const draft = useQuery({
    queryKey: ["chart-template-draft", paused],
    queryFn: () => saveDraft(paused),
    enabled: open && paused.name !== "" && !(edited && paused.slots?.length === 0),
    placeholderData: keepPreviousData,
  });
  const made = draft.data;
  useEffect(() => {
    if (!made || made.columns.length === 0) return;
    setColumns(made.columns);
    setResolved(Object.fromEntries(made.slots.map((pick) => [pick.column, pick])));
  }, [made]);

  const change = (column: string, edit: Edit) =>
    setEdits((all) => ({ ...all, [column]: { ...all[column], ...edit } }));

  const problem = !args.name
    ? "Give the template a name."
    : nothingPicked
      ? "Pick at least one column to become a slot."
      : draft.error instanceof ApiError
        ? draft.error.message
        : (made?.error?.message ?? null);
  const settled = JSON.stringify(paused) === JSON.stringify(args) && !draft.isFetching;

  const save = async () => {
    setBusy(true);
    setFailure(null);
    try {
      const out = await saveTemplate(args);
      toast.success(`${out.replaced ? "Replaced" : "Saved"} ${out.path}`);
      void queryClient.invalidateQueries({ queryKey: CHART_TEMPLATES_KEY });
      onOpenChange(false);
    } catch (error) {
      setFailure(error instanceof ApiError ? error.message : "Something went wrong. Try again.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="top-[6vh] max-h-[88vh] w-[min(62rem,calc(100vw-2rem))]">
        <DialogHeader className="border-line border-b pb-3">
          <DialogTitle>Save as template</DialogTitle>
          <DialogDescription>
            The columns you pick become slots, so the chart can be drawn from any result that has
            columns of the same kinds.
          </DialogDescription>
        </DialogHeader>
        <div className="grid min-h-0 flex-1 grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
          <div className="flex min-h-0 flex-col gap-3 overflow-auto p-4">
            <Field label="Name" htmlFor={nameId} hint="What the gallery calls it.">
              <Input
                id={nameId}
                value={name}
                maxLength={60}
                onChange={(e) => setName(e.target.value)}
              />
            </Field>
            <Field
              label="Question it answers"
              htmlFor={questionId}
              hint="One line, shown under the name. Left empty, the name is used."
            >
              <Input
                id={questionId}
                value={question}
                maxLength={160}
                onChange={(e) => setQuestion(e.target.value)}
              />
            </Field>
            <div className="flex gap-3">
              <Field label="Group" htmlFor={groupId} className="flex-1">
                <Select value={group} onValueChange={(value) => setGroup(value as TemplateGroup)}>
                  <SelectTrigger id={groupId} aria-label="Group">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {GROUPS.map((g) => (
                      <SelectItem key={g.value} value={g.value}>
                        {g.label}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </Field>
              <Field label="Save for" htmlFor={scopeId} className="flex-1">
                <Select value={scope} onValueChange={(value) => setScope(value as SaveScope)}>
                  <SelectTrigger id={scopeId} aria-label="Save for">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {SCOPES.map((s) => (
                      <SelectItem key={s.value} value={s.value}>
                        {s.label}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </Field>
            </div>
            <fieldset>
              <legend className="font-medium text-muted text-xs">Slots</legend>
              {columns.length === 0 ? (
                <p className="mt-1 text-muted text-sm">
                  {draft.isPending && !problem ? "Reading the chart's columns." : ""}
                </p>
              ) : (
                <table className="mt-1 w-full border-separate border-spacing-y-1 text-sm">
                  <thead className="text-left text-faint text-xs">
                    <tr>
                      <th className="font-normal">Column</th>
                      <th className="font-normal">Slot name</th>
                      <th className="font-normal">Kind</th>
                      <th className="font-normal">Needed</th>
                    </tr>
                  </thead>
                  <tbody>
                    {columns.map((column) => {
                      const edit = edits[column.name] ?? {};
                      const pick = resolved[column.name];
                      const on = !edit.off;
                      return (
                        <tr key={column.name} data-testid={`slot-${column.name}`}>
                          <td className="pr-2">
                            <span className="flex items-center gap-1.5">
                              <Checkbox
                                aria-label={`Make ${column.name} a slot`}
                                checked={on}
                                onCheckedChange={(checked) =>
                                  change(column.name, { off: checked !== true })
                                }
                              />
                              <span className="truncate font-mono text-xs">{column.name}</span>
                            </span>
                          </td>
                          <td className="pr-2">
                            <Input
                              aria-label={`Slot name for ${column.name}`}
                              disabled={!on}
                              value={edit.slot ?? pick?.slot ?? ""}
                              spellCheck={false}
                              maxLength={31}
                              className="h-6 font-mono text-xs"
                              onChange={(e) => change(column.name, { slot: e.target.value })}
                            />
                          </td>
                          <td className="pr-2">
                            <Select
                              disabled={!on}
                              value={edit.kind ?? pick?.kind ?? "nominal"}
                              onValueChange={(kind) =>
                                change(column.name, { kind: kind as SlotKind })
                              }
                            >
                              <SelectTrigger
                                aria-label={`Kind of ${column.name}`}
                                className="h-6 w-32 text-xs"
                              >
                                <SelectValue />
                              </SelectTrigger>
                              <SelectContent>
                                {KINDS.map((k) => (
                                  <SelectItem key={k.value} value={k.value}>
                                    {k.label}
                                  </SelectItem>
                                ))}
                              </SelectContent>
                            </Select>
                          </td>
                          <td>
                            <Checkbox
                              aria-label={`${column.name} is needed`}
                              disabled={!on}
                              checked={!edit.optional}
                              onCheckedChange={(checked) =>
                                change(column.name, { optional: checked !== true })
                              }
                            />
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              )}
              <p className="mt-1 max-w-[60ch] text-faint text-xs">
                A column you leave out stays in the chart under its own name. A slot that isn't
                needed can be left empty when the template is used.
              </p>
            </fieldset>
            <span className="flex items-center gap-1.5">
              <Checkbox
                id={replaceId}
                checked={replace}
                onCheckedChange={(checked) => setReplace(checked === true)}
              />
              <Label htmlFor={replaceId}>
                Replace my template of the same name, if there is one
              </Label>
            </span>
          </div>
          <div className="flex min-h-0 flex-col border-line border-l bg-raised">
            <p className="shrink-0 border-line border-b px-3 py-1.5 text-muted text-xs">
              {made?.path ? (
                <>
                  {made.replaces ? "Replaces" : "Writes"}{" "}
                  <span className="font-mono text-fg">{made.path}</span>
                </>
              ) : (
                "The template file"
              )}
            </p>
            <figure aria-label="Template file" className="m-0 min-h-0 flex-1 overflow-auto">
              <pre className="px-3 py-2 font-mono text-xs leading-5">{made?.yaml ?? ""}</pre>
            </figure>
          </div>
        </div>
        <DialogFooter>
          <p
            role={problem || failure ? "alert" : undefined}
            className="mr-auto max-w-[80ch] text-danger text-xs"
          >
            {failure ?? problem ?? ""}
          </p>
          <Button onClick={() => onOpenChange(false)}>Cancel</Button>
          <Button
            variant="primary"
            disabled={busy || problem !== null || !settled || !made}
            onClick={() => void save()}
          >
            Save template
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
