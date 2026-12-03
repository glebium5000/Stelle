import { cn } from "@stelle/ui";
import { useQuery } from "@tanstack/react-query";
import type { Approval, SaveTemplateArgs } from "../../api/types";
import { type ProposalArgs, proposalDiff, readNotebook } from "../../notebooks/api";
import { applyDiff, saveDraft, type TemplateChoice } from "../../notebooks/charts";

export const PROPOSALS = new Set(["data_propose_cell", "data_propose_python_cell"]);
const TEMPLATE_APPLY = "data_apply_chart_template";
const TEMPLATE_SAVE = "data_save_chart_template";
const PYTHON_RUN = "data_run_python_cell";
const RUNS = new Set(["data_run_notebook_cell", PYTHON_RUN]);

/** Whether the approval is about a notebook cell, so it gets a preview instead of raw arguments. */
export function hasCellPreview(approval: Approval): boolean {
  if (PROPOSALS.has(approval.action)) return true;
  if (approval.action === TEMPLATE_APPLY || approval.action === TEMPLATE_SAVE) return true;
  // A run of the whole notebook, which only the UI can ask for, has no one cell to show.
  return RUNS.has(approval.action) && typeof approval.args.cell === "string";
}

const LINE: Record<string, string> = {
  "+": "bg-success-soft text-fg",
  "-": "bg-danger-soft text-fg",
  "@": "text-accent",
};

/** A unified diff, added lines green and removed lines red. */
export function DiffBlock({ diff, label }: { diff: string; label: string }) {
  const lines = diff.split("\n");
  return (
    <figure aria-label={label} className="m-0">
      <pre className="max-h-96 overflow-auto rounded-sm border border-line bg-surface py-1 font-mono text-xs leading-5">
        {lines.map((line, index) => {
          const header = line.startsWith("+++") || line.startsWith("---");
          return (
            <span
              // biome-ignore lint/suspicious/noArrayIndexKey: lines of a diff repeat; their position doesn't
              key={index}
              data-line={
                header
                  ? "file"
                  : line[0] === "+"
                    ? "added"
                    : line[0] === "-"
                      ? "removed"
                      : undefined
              }
              className={cn(
                "block min-h-5 whitespace-pre-wrap break-all px-2",
                header ? "text-faint" : LINE[line[0] ?? ""],
              )}
            >
              {line}
            </span>
          );
        })}
      </pre>
    </figure>
  );
}

function proposalArgs(approval: Approval): ProposalArgs {
  const args = approval.args as Record<string, string | null | undefined>;
  return {
    notebook: String(args.notebook ?? ""),
    cell: args.cell ?? null,
    language:
      approval.action === "data_propose_python_cell"
        ? "python"
        : ((args.language as ProposalArgs["language"]) ?? "sql"),
    source: String(args.source ?? ""),
    after: args.after ?? null,
    data: args.data ?? null,
  };
}

/** What a waiting proposal would change in the notebook's file, worked out now. */
function PendingProposal({ approval }: { approval: Approval }) {
  const diff = useQuery({
    queryKey: ["proposal-diff", approval.id],
    queryFn: () => proposalDiff(proposalArgs(approval)),
    refetchInterval: 5000,
  });
  if (diff.isPending) return <p className="text-muted text-xs">Working out the change.</p>;
  if (diff.error) {
    return (
      <p role="alert" className="text-danger text-xs">
        {diff.error.message}
      </p>
    );
  }
  const out = diff.data;
  if (out.error) {
    return (
      <p role="alert" className="text-danger text-xs">
        This can't be applied as things stand: {out.error.message}
      </p>
    );
  }
  if (out.change === "unchanged" && !out.creates_notebook) {
    return (
      <p className="text-muted text-xs">The notebook already has this. Nothing would change.</p>
    );
  }
  return (
    <div className="flex flex-col gap-1">
      <p className="text-muted text-xs">
        {out.creates_notebook
          ? `Approving creates ${out.path} with this in it:`
          : `Approving makes this change to ${out.path}:`}
      </p>
      <DiffBlock diff={out.diff} label={`Change proposed by ${approval.id}`} />
    </div>
  );
}

/** The code a waiting run would execute, read from the notebook as it is now. */
function PendingRun({ approval }: { approval: Approval }) {
  const notebook = String(approval.args.notebook ?? "");
  const wanted = String(approval.args.cell ?? "").toLowerCase();
  const view = useQuery({
    queryKey: ["approval-notebook", approval.id],
    queryFn: () => readNotebook(notebook),
    refetchInterval: 5000,
  });
  if (view.isPending) return <p className="text-muted text-xs">Reading the cell.</p>;
  const cell = view.data?.cells.find((c) => c.id?.toLowerCase() === wanted);
  if (view.error || !cell) {
    return (
      <p role="alert" className="text-danger text-xs">
        {view.error?.message ?? `There's no cell ${wanted} in ${notebook} any more.`}
      </p>
    );
  }
  const python = cell.kind === "python";
  return (
    <div className="flex flex-col gap-1">
      {python && approval.action === PYTHON_RUN ? (
        <p className="max-w-[80ch] text-warning text-xs">
          Approving runs this code as you, with your files and your network. It runs the cell as it
          stands when you approve.
        </p>
      ) : python ? (
        <p className="max-w-[80ch] text-warning text-xs">
          This is a Python cell, and this request can only run SQL cells. Approving runs nothing:
          the client has to ask with data_run_python_cell.
        </p>
      ) : (
        <p className="max-w-[80ch] text-muted text-xs">
          Approving runs this cell as it stands then, and the SQL cells that read it. The SQL can
          only read.
        </p>
      )}
      <figure aria-label={`Code ${approval.id} would run`} className="m-0">
        <pre className="max-h-96 overflow-auto rounded-sm border border-line bg-surface px-2 py-1.5 font-mono text-xs leading-5">
          {cell.source}
        </pre>
      </figure>
    </div>
  );
}

/** The cells a waiting chart template would add to the notebook's file, worked out now. */
function PendingTemplate({ approval }: { approval: Approval }) {
  const diff = useQuery({
    queryKey: ["template-apply-diff", approval.id],
    queryFn: () => applyDiff(approval.args as TemplateChoice),
    refetchInterval: 5000,
  });
  if (diff.isPending) return <p className="text-muted text-xs">Working out the cells.</p>;
  const problem = diff.error?.message ?? diff.data?.error?.message;
  if (problem || !diff.data) {
    return (
      <p role="alert" className="text-danger text-xs">
        {diff.error ? problem : `This can't be applied as things stand: ${problem}`}
      </p>
    );
  }
  const cells = diff.data.cells;
  return (
    <div className="flex flex-col gap-1">
      <p className="text-muted text-xs">
        Approving adds {cells.length === 1 ? "this cell" : `these ${cells.length} cells`} to{" "}
        {diff.data.path}: <span className="font-mono">{cells.map((c) => c.id).join(", ")}</span>
      </p>
      <DiffBlock diff={diff.data.diff} label={`Cells ${approval.id} would add`} />
    </div>
  );
}

function TemplateFile({ text, label }: { text: string; label: string }) {
  return (
    <figure aria-label={label} className="m-0">
      <pre className="max-h-96 overflow-auto rounded-sm border border-line bg-surface px-2 py-1.5 font-mono text-xs leading-5">
        {text}
      </pre>
    </figure>
  );
}

/** The template file a waiting save would write, worked out now. */
function PendingSave({ approval }: { approval: Approval }) {
  const draft = useQuery({
    queryKey: ["template-save-draft", approval.id],
    // An MCP client's save only ever goes to the workspace.
    queryFn: () => saveDraft({ ...(approval.args as SaveTemplateArgs), scope: "workspace" }),
    refetchInterval: 5000,
  });
  if (draft.isPending) return <p className="text-muted text-xs">Working out the template.</p>;
  const out = draft.data;
  if (draft.error || !out) {
    return (
      <p role="alert" className="text-danger text-xs">
        {draft.error?.message}
      </p>
    );
  }
  return (
    <div className="flex flex-col gap-1">
      {out.error ? (
        <p role="alert" className="text-danger text-xs">
          This can't be saved as things stand: {out.error.message}
        </p>
      ) : (
        <p className="text-muted text-xs">
          {out.replaces
            ? `Approving replaces your template ${out.path} with this:`
            : `Approving writes this template to ${out.path}:`}
        </p>
      )}
      {out.yaml ? (
        <TemplateFile text={out.yaml} label={`Template ${approval.id} would save`} />
      ) : null}
    </div>
  );
}

/** For a notebook request: the diff it proposes, the code it would run, or the template. */
export function CellPreview({ approval }: { approval: Approval }) {
  const applied = approval.result?.diff;
  const saved = approval.result?.yaml;
  if (approval.status === "pending") {
    if (approval.action === TEMPLATE_APPLY) return <PendingTemplate approval={approval} />;
    if (approval.action === TEMPLATE_SAVE) return <PendingSave approval={approval} />;
    return RUNS.has(approval.action) ? (
      <PendingRun approval={approval} />
    ) : (
      <PendingProposal approval={approval} />
    );
  }
  if (typeof applied === "string" && applied) {
    return <DiffBlock diff={applied} label={`Change made by ${approval.id}`} />;
  }
  if (approval.action === TEMPLATE_SAVE && typeof saved === "string" && saved) {
    return <TemplateFile text={saved} label={`Template saved by ${approval.id}`} />;
  }
  return null;
}
