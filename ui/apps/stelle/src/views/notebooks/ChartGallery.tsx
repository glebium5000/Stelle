import {
  ArrowLeft,
  Badge,
  Button,
  cn,
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  formatCount,
  Input,
  Label,
  Search,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  Switch,
  Tabs,
  TabsContent,
  TabsList,
  TabsTrigger,
  type Theme,
  VegaChart,
} from "@stelle/ui";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { type RefObject, useEffect, useId, useMemo, useRef, useState } from "react";
import { ApiError } from "../../api/client";
import type {
  NotebookCell,
  OptionValue,
  OptionValues,
  RenderedTemplate,
  SlotGuess,
  SlotMapping,
  TemplateMatch,
  TemplateOption,
  TemplateSlot,
} from "../../api/types";
import {
  CHART_TEMPLATES_KEY,
  listTemplatesFor,
  previewTemplate,
  renderTemplate,
} from "../../notebooks/charts";

/** A thumbnail is drawn from this many rows at most: enough to recognise the chart. */
export const THUMB_ROWS = 400;
const THUMB = { width: 340, height: 150 } as const;
const NONE = "__none__";

const TABS = [
  { value: "all", label: "All" },
  { value: "fraud", label: "Fraud and AML" },
  { value: "product", label: "Product and games" },
  { value: "finance", label: "Finance" },
  { value: "general", label: "General" },
  { value: "yours", label: "Yours" },
] as const;
type Tab = (typeof TABS)[number]["value"];

const KIND_WORDS: Record<TemplateSlot["kind"], string> = {
  temporal: "date or time",
  quantitative: "number",
  nominal: "category",
  ordinal: "ordered",
  id: "id",
};

const ORIGIN_WORDS = { workspace: "Yours, this workspace", user: "Yours" } as const;

const message = (error: unknown) =>
  error instanceof ApiError ? error.message : "Something went wrong. Try again.";

export const slotTitle = (slot: { name: string; label: string | null }) =>
  slot.label ?? `${slot.name.charAt(0).toUpperCase()}${slot.name.slice(1).replace(/_/g, " ")}`;

const inTab = (match: TemplateMatch, tab: Tab) =>
  tab === "all" ||
  (tab === "yours" ? match.template.origin !== "builtin" : match.template.group === tab);

function found(match: TemplateMatch, words: string[]): boolean {
  const t = match.template;
  const text = `${t.name} ${t.question} ${t.group_label} ${t.id}`.toLowerCase();
  return words.every((word) => text.includes(word));
}

const guessed = (match: TemplateMatch): SlotMapping =>
  Object.fromEntries(match.guesses.map((g) => [g.slot, g.column]));

/** True once the element has come near the visible part of its scroll box. */
function useSeen(ref: RefObject<HTMLElement | null>): boolean {
  const [seen, setSeen] = useState(typeof IntersectionObserver === "undefined");
  useEffect(() => {
    const element = ref.current;
    if (seen || !element) return;
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((entry) => entry.isIntersecting)) setSeen(true);
      },
      { rootMargin: "160px" },
    );
    observer.observe(element);
    return () => observer.disconnect();
  }, [ref, seen]);
  return seen;
}

type Target = {
  notebook: string;
  /** The key of the cell being charted. */
  cell: string;
  /** Changes when the cell's result does, so previews are drawn again. */
  stamp: string;
};

/** The template drawn on the cell's first rows, once the tile has scrolled into view. */
function Thumb({ target, match, theme }: { target: Target; match: TemplateMatch; theme: Theme }) {
  const box = useRef<HTMLDivElement>(null);
  const seen = useSeen(box);
  const id = match.template.id;
  const preview = useQuery({
    queryKey: ["chart-preview", target.notebook, target.cell, target.stamp, id, "guess"],
    queryFn: () =>
      previewTemplate({
        notebook: target.notebook,
        cell: target.cell,
        template: id,
        mapping: guessed(match),
        max_rows: THUMB_ROWS,
      }),
    enabled: seen,
    staleTime: Number.POSITIVE_INFINITY,
    gcTime: 60_000,
  });
  const problem = preview.error ? message(preview.error) : (preview.data?.error?.message ?? null);
  return (
    <div
      ref={box}
      data-testid={`thumb-${id}`}
      style={{ height: THUMB.height }}
      className="pointer-events-none flex items-center justify-center overflow-hidden"
    >
      {problem ? (
        <p className="max-w-[40ch] text-center text-muted text-xs">No preview: {problem}</p>
      ) : preview.data ? (
        <VegaChart
          spec={preview.data.spec}
          rows={preview.data.rows}
          theme={theme}
          thumbnail={THUMB}
          label={`Preview of ${match.template.name}`}
        />
      ) : (
        <p className="text-faint text-xs">{seen ? "Drawing the preview." : ""}</p>
      )}
    </div>
  );
}

function Tile({
  target,
  match,
  theme,
  onPick,
}: {
  target: Target;
  match: TemplateMatch;
  theme: Theme;
  onPick: () => void;
}) {
  const t = match.template;
  const about = useId();
  const filled = match.guesses.filter((g) => g.column !== null);
  const reasons = match.blocked
    ? [match.blocked]
    : match.guesses.filter((g) => match.missing.includes(g.slot)).map((g) => `${g.reason}.`);
  return (
    <li
      data-testid={`template-${t.id}`}
      data-fits={match.fits}
      className="group relative flex min-w-0 flex-col gap-1 bg-surface p-3"
    >
      {match.fits ? <Thumb target={target} match={match} theme={theme} /> : null}
      <div className="flex items-center gap-2">
        {match.fits ? (
          <button
            type="button"
            aria-describedby={about}
            onClick={onPick}
            className={cn(
              "text-left font-medium text-sm outline-none after:absolute after:inset-0 group-hover:text-accent",
              "focus-visible:after:outline-2 focus-visible:after:outline-accent focus-visible:after:-outline-offset-2",
            )}
          >
            {t.name}
          </button>
        ) : (
          <span className="font-medium text-muted text-sm">{t.name}</span>
        )}
        {t.origin !== "builtin" ? <Badge tone="neutral">{ORIGIN_WORDS[t.origin]}</Badge> : null}
      </div>
      <p id={about} className="max-w-[60ch] text-muted text-xs">
        {t.question}
      </p>
      {match.fits ? (
        <p className="truncate text-faint text-xs">
          {filled.map((g, index) => (
            <span key={g.slot}>
              {index > 0 ? " · " : ""}
              {g.slot.replace(/_/g, " ")} <span className="font-mono text-muted">{g.column}</span>
            </span>
          ))}
        </p>
      ) : (
        <ul className="flex flex-col gap-0.5 text-warning text-xs">
          {reasons.map((reason) => (
            <li key={reason}>{reason}</li>
          ))}
        </ul>
      )}
    </li>
  );
}

function SlotPicker({
  slot,
  guess,
  value,
  onChange,
}: {
  slot: TemplateSlot;
  guess: SlotGuess | undefined;
  value: string | null;
  onChange: (column: string | null) => void;
}) {
  const id = useId();
  const title = slotTitle(slot);
  const columns = guess?.candidates ?? [];
  const isGuess = guess !== undefined && guess.column !== null && guess.column === value;
  const mark = "`, ";
  const why =
    isGuess && guess.reason.includes(mark)
      ? guess.reason.slice(guess.reason.indexOf(mark) + mark.length)
      : null;
  return (
    <div className="flex flex-col gap-1">
      <div className="flex items-baseline justify-between gap-2">
        <Label htmlFor={id}>{title}</Label>
        <span className="text-faint text-xs">
          {slot.with_time ? "timestamp" : KIND_WORDS[slot.kind]}
          {slot.required ? "" : ", optional"}
        </span>
      </div>
      <Select value={value ?? NONE} onValueChange={(next) => onChange(next === NONE ? null : next)}>
        <SelectTrigger id={id} aria-label={`Column for ${title}`} className="font-mono text-xs">
          <SelectValue />
        </SelectTrigger>
        <SelectContent>
          {slot.required ? null : <SelectItem value={NONE}>None</SelectItem>}
          {columns.map((column) => (
            <SelectItem key={column} value={column} className="font-mono text-xs">
              {column}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
      {why ? <p className="text-faint text-xs">Picked for you: {why}.</p> : null}
    </div>
  );
}

function NumberOption({
  option,
  value,
  onChange,
}: {
  option: TemplateOption;
  value: OptionValue;
  onChange: (value: number) => void;
}) {
  const id = useId();
  const [draft, setDraft] = useState(String(value));
  const [error, setError] = useState<string | null>(null);
  useEffect(() => setDraft(String(value)), [value]);
  const low = option.min ?? 0;
  const high = option.max ?? 0;
  const range = `${low} to ${high}`;
  const commit = () => {
    const next = Number(draft);
    const whole = option.type !== "integer" || Number.isInteger(next);
    if (draft.trim() === "" || !Number.isFinite(next) || next < low || next > high || !whole) {
      setError(option.type === "integer" ? `A whole number, ${range}.` : `A number, ${range}.`);
      return;
    }
    setError(null);
    if (next !== value) onChange(next);
  };
  return (
    <div className="flex flex-col gap-1">
      <Label htmlFor={id}>{slotTitle(option)}</Label>
      <Input
        id={id}
        type="number"
        inputMode="decimal"
        min={low}
        max={high}
        step={option.type === "integer" ? 1 : "any"}
        value={draft}
        aria-invalid={error !== null}
        className="tabular w-28"
        onChange={(e) => setDraft(e.target.value)}
        onBlur={commit}
        onKeyDown={(e) => {
          if (e.key === "Enter") commit();
        }}
      />
      {error ? (
        <p role="alert" className="text-danger text-xs">
          {error}
        </p>
      ) : (
        <p className="text-faint text-xs">{range}</p>
      )}
    </div>
  );
}

function ChoiceOption({
  option,
  value,
  onChange,
}: {
  option: TemplateOption;
  value: OptionValue;
  onChange: (value: string) => void;
}) {
  const id = useId();
  return (
    <div className="flex flex-col gap-1">
      <Label htmlFor={id}>{slotTitle(option)}</Label>
      <Select value={String(value)} onValueChange={onChange}>
        <SelectTrigger id={id} aria-label={slotTitle(option)} className="w-40">
          <SelectValue />
        </SelectTrigger>
        <SelectContent>
          {option.choices.map((choice) => (
            <SelectItem key={choice} value={choice}>
              {choice.replace(/_/g, " ")}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
    </div>
  );
}

/** One template, picked: its chart on the left, its columns and settings on the right. */
function Picked({
  target,
  cellName,
  match,
  theme,
  onBack,
  onApply,
}: {
  target: Target;
  cellName: string;
  match: TemplateMatch;
  theme: Theme;
  onBack: () => void;
  onApply: (rendered: RenderedTemplate) => Promise<void>;
}) {
  const t = match.template;
  const [mapping, setMapping] = useState<SlotMapping>(() => guessed(match));
  const [options, setOptions] = useState<OptionValues>(() =>
    Object.fromEntries(t.options.map((o) => [o.name, o.default])),
  );
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);
  const choice = { notebook: target.notebook, cell: target.cell, template: t.id, mapping, options };
  const preview = useQuery({
    queryKey: ["chart-preview", target.notebook, target.cell, target.stamp, t.id, mapping, options],
    queryFn: () => previewTemplate(choice),
    placeholderData: keepPreviousData,
    staleTime: Number.POSITIVE_INFINITY,
    gcTime: 60_000,
  });
  const drawn = preview.data;
  const problem = preview.error ? message(preview.error) : (drawn?.error?.message ?? null);

  const apply = async () => {
    setBusy(true);
    setFailure(null);
    try {
      await onApply(await renderTemplate(choice));
    } catch (error) {
      setFailure(message(error));
      setBusy(false);
    }
  };

  return (
    <>
      <div className="flex h-8 shrink-0 items-center gap-2 border-line border-b px-2">
        <Button size="sm" variant="ghost" onClick={onBack}>
          <ArrowLeft /> All charts
        </Button>
        <h3 className="font-medium text-sm">{t.name}</h3>
        <span className="truncate text-muted text-xs">{t.question}</span>
      </div>
      <div className="grid min-h-0 flex-1 grid-cols-[minmax(0,1fr)_19rem]">
        <div className="min-h-0 overflow-auto p-4" data-testid="template-preview">
          {problem ? (
            <p role="alert" className="max-w-[72ch] text-danger text-sm">
              {problem}
            </p>
          ) : drawn ? (
            <>
              <VegaChart
                spec={drawn.spec}
                rows={drawn.rows}
                theme={theme}
                label={`${t.name} of ${cellName}`}
              />
              {drawn.sampled_rows < drawn.total_rows ? (
                <p className="mt-2 text-muted text-xs">
                  This preview is drawn from the first {formatCount(drawn.sampled_rows)} of{" "}
                  {formatCount(drawn.total_rows)} rows.
                  {t.has_prep ? " In the notebook the chart is made from all of them." : ""}
                </p>
              ) : null}
            </>
          ) : (
            <p className="text-muted text-sm">Drawing the preview.</p>
          )}
        </div>
        <div className="flex min-h-0 flex-col gap-4 overflow-auto border-line border-l bg-raised p-3">
          <fieldset className="flex flex-col gap-2.5">
            <legend className="mb-2 font-semibold text-sm">Columns</legend>
            {t.slots.map((slot) => (
              <SlotPicker
                key={slot.name}
                slot={slot}
                guess={match.guesses.find((g) => g.slot === slot.name)}
                value={mapping[slot.name] ?? null}
                onChange={(column) => setMapping({ ...mapping, [slot.name]: column })}
              />
            ))}
          </fieldset>
          {t.options.length > 0 ? (
            <fieldset className="flex flex-col gap-2.5">
              <legend className="mb-2 font-semibold text-sm">Settings</legend>
              {t.options.map((option) =>
                option.type === "choice" ? (
                  <ChoiceOption
                    key={option.name}
                    option={option}
                    value={options[option.name] ?? option.default}
                    onChange={(value) => setOptions({ ...options, [option.name]: value })}
                  />
                ) : (
                  <NumberOption
                    key={option.name}
                    option={option}
                    value={options[option.name] ?? option.default}
                    onChange={(value) => setOptions({ ...options, [option.name]: value })}
                  />
                ),
              )}
            </fieldset>
          ) : null}
          {t.notes ? <p className="max-w-[60ch] text-muted text-xs">{t.notes.trim()}</p> : null}
        </div>
      </div>
      <DialogFooter>
        <p
          role={failure ? "alert" : undefined}
          className={cn("mr-auto max-w-[80ch] text-xs", failure ? "text-danger" : "text-muted")}
        >
          {failure ??
            (t.has_prep
              ? `Adds two cells under ${cellName}: a SQL cell that does the sums, and the chart.`
              : `Adds the chart under ${cellName}.`)}
        </p>
        <Button variant="primary" disabled={busy || problem !== null} onClick={() => void apply()}>
          Add to notebook
        </Button>
      </DialogFooter>
    </>
  );
}

export type ChartGalleryProps = {
  notebook: string;
  /** The SQL or Python cell whose result is charted. */
  cell: NotebookCell;
  theme: Theme;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** Put the cells in the notebook. Rejects with the reason when it can't. */
  onApply: (rendered: RenderedTemplate) => Promise<void>;
};

/**
 * The chart gallery for one cell's result: the templates that fit its columns, each
 * drawn on its first rows. Picking one shows its columns and settings before it is added.
 */
export function ChartGallery({
  notebook,
  cell,
  theme,
  open,
  onOpenChange,
  onApply,
}: ChartGalleryProps) {
  const [tab, setTab] = useState<Tab>("all");
  const [search, setSearch] = useState("");
  const [showAll, setShowAll] = useState(false);
  const [picked, setPicked] = useState<string | null>(null);
  const showAllId = useId();
  const cellName = cell.id ?? "the cell";
  const stamp = `${cell.output?.key ?? ""}:${cell.output?.finished_at ?? ""}`;
  const target: Target = { notebook, cell: cell.key, stamp };

  const listing = useQuery({
    queryKey: [...CHART_TEMPLATES_KEY, notebook, cell.key, stamp],
    queryFn: () => listTemplatesFor(notebook, cell.key),
    enabled: open,
  });
  const matches = useMemo(() => listing.data?.matches ?? [], [listing.data]);
  const words = search.toLowerCase().split(/\s+/).filter(Boolean);
  const offered = matches.filter((m) => (showAll || m.fits) && found(m, words));
  const shown = offered.filter((m) => inTab(m, tab));
  const fitting = matches.filter((m) => m.fits).length;
  const columns = listing.data?.columns ?? [];
  const problems = listing.data?.problems ?? [];
  const chosen = picked ? (matches.find((m) => m.template.id === picked && m.fits) ?? null) : null;

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        aria-describedby={undefined}
        className="top-[5vh] h-[90vh] max-h-[52rem] w-[min(74rem,calc(100vw-2rem))]"
      >
        <DialogHeader className="border-line border-b pb-3">
          <DialogTitle>
            Charts of <span className="font-mono">{cellName}</span>
          </DialogTitle>
          <DialogDescription>
            {listing.isPending
              ? "Matching templates to its columns."
              : listing.error
                ? "The templates couldn't be matched."
                : `${fitting} of ${matches.length} templates fit its ${columns.length} ${
                    columns.length === 1 ? "column" : "columns"
                  }: ${columns.map((c) => c.name).join(", ")}.`}
          </DialogDescription>
        </DialogHeader>
        {listing.error ? (
          <div role="alert" className="p-4">
            <p className="max-w-[72ch] text-danger text-sm">{message(listing.error)}</p>
          </div>
        ) : chosen ? (
          <Picked
            key={chosen.template.id}
            target={target}
            cellName={cellName}
            match={chosen}
            theme={theme}
            onBack={() => setPicked(null)}
            onApply={onApply}
          />
        ) : (
          <Tabs
            value={tab}
            onValueChange={(value) => setTab(value as Tab)}
            className="flex min-h-0 flex-1 flex-col"
          >
            <div className="flex shrink-0 items-end border-line border-b">
              <TabsList className="flex-1 border-b-0">
                {TABS.map((item) => (
                  <TabsTrigger key={item.value} value={item.value}>
                    {item.label}
                    <span className="tabular text-faint text-xs">
                      {offered.filter((m) => inTab(m, item.value)).length}
                    </span>
                  </TabsTrigger>
                ))}
              </TabsList>
              <div className="flex h-8 items-center gap-3 px-3">
                <span className="flex items-center gap-1.5">
                  <Switch id={showAllId} checked={showAll} onCheckedChange={setShowAll} />
                  <Label htmlFor={showAllId}>Show all</Label>
                </span>
                <span className="relative">
                  <Search
                    aria-hidden
                    className="-translate-y-1/2 pointer-events-none absolute top-1/2 left-2 size-3.5 text-faint"
                  />
                  <Input
                    type="search"
                    aria-label="Search charts"
                    placeholder="Search charts"
                    value={search}
                    onChange={(e) => setSearch(e.target.value)}
                    className="h-6 w-52 pl-7 text-xs"
                  />
                </span>
              </div>
            </div>
            <TabsContent value={tab} className="min-h-0 flex-1 overflow-auto bg-canvas">
              {listing.isPending ? (
                <p className="p-4 text-muted text-sm">Matching templates.</p>
              ) : shown.length === 0 ? (
                <p className="max-w-[72ch] p-4 text-muted text-sm">
                  {words.length > 0
                    ? `No chart here matches “${search.trim()}”.`
                    : tab === "yours"
                      ? "You haven't saved a template yet. Open a chart cell's menu and pick Save as template."
                      : showAll
                        ? "There are no templates in this group."
                        : "No template in this group fits these columns. Turn on Show all to see what each one needs."}
                </p>
              ) : (
                <ul
                  aria-label="Chart templates"
                  className="grid grid-cols-3 gap-px border-line border-b bg-line"
                >
                  {shown.map((match) => (
                    <Tile
                      key={match.template.id}
                      target={target}
                      match={match}
                      theme={theme}
                      onPick={() => setPicked(match.template.id)}
                    />
                  ))}
                  {/* Empty cells, so the last row has no bare background showing through. */}
                  {Array.from({ length: (3 - (shown.length % 3)) % 3 }, (_, index) => (
                    // biome-ignore lint/suspicious/noArrayIndexKey: fillers have nothing else to tell them apart
                    <li key={`filler-${index}`} aria-hidden className="bg-surface" />
                  ))}
                </ul>
              )}
              {problems.length > 0 ? (
                <div className="border-line border-b bg-warning-soft px-4 py-2">
                  <p className="font-medium text-sm">
                    {problems.length === 1
                      ? "One template file was skipped."
                      : `${problems.length} template files were skipped.`}
                  </p>
                  <ul className="mt-1 flex flex-col gap-1 text-xs">
                    {problems.map((problem) => (
                      <li key={problem.path} className="max-w-[100ch]">
                        <span className="font-mono">{problem.path}</span>
                        <span className="text-muted">: {problem.message}</span>
                      </li>
                    ))}
                  </ul>
                </div>
              ) : null}
            </TabsContent>
          </Tabs>
        )}
      </DialogContent>
    </Dialog>
  );
}
