import {
  Button,
  Checkbox,
  CodeEditor,
  Field,
  Input,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  Trash2,
  toast,
} from "@stelle/ui";
import { BODY_LABELS, switchBody } from "../../requests/draft";
import type { Body, BodyType, Part } from "../../requests/types";
import { RowsTable } from "./RowsTable";

/** Pretty-print JSON. `{{variables}}` outside strings aren't JSON, so those stay as they are. */
export function formatJson(text: string): string | null {
  try {
    return JSON.stringify(JSON.parse(text), null, 2);
  } catch {
    return null;
  }
}

function MultipartTable({
  parts,
  onChange,
  masked,
}: {
  parts: Part[];
  onChange: (parts: Part[]) => void;
  masked: (index: number) => boolean;
}) {
  const set = (index: number, patch: Partial<Part>) =>
    onChange(parts.map((p, i) => (i === index ? { ...p, ...patch } : p)));
  const cell =
    "h-7 w-full min-w-0 bg-transparent px-2 font-mono text-sm outline-none placeholder:text-faint focus:bg-accent-soft";
  return (
    <div className="flex flex-col gap-2">
      <table className="w-full table-fixed border-collapse text-sm" aria-label="Multipart parts">
        <colgroup>
          <col className="w-8" />
          <col className="w-[28%]" />
          <col className="w-20" />
          <col />
          <col className="w-[18%]" />
          <col className="w-8" />
        </colgroup>
        <tbody>
          {parts.map((part, index) => {
            const isFile = part.file !== null && part.file !== undefined;
            return (
              // biome-ignore lint/suspicious/noArrayIndexKey: parts have no id; the index is their place in the file
              <tr key={index} className="border-line border-b">
                <td className="text-center">
                  <Checkbox
                    aria-label={`Send ${part.name || "this part"}`}
                    checked={part.enabled !== false}
                    onCheckedChange={(v) => set(index, { enabled: v === true ? undefined : false })}
                  />
                </td>
                <td className="border-line border-r">
                  <input
                    aria-label={`Part ${index + 1} name`}
                    className={cell}
                    value={part.name}
                    placeholder="Name"
                    onChange={(e) => set(index, { name: e.target.value })}
                  />
                </td>
                <td className="border-line border-r">
                  <select
                    aria-label={`Part ${index + 1} kind`}
                    className="h-7 w-full bg-transparent px-1 text-sm outline-none"
                    value={isFile ? "file" : "text"}
                    onChange={(e) =>
                      set(
                        index,
                        e.target.value === "file"
                          ? { file: "", value: "" }
                          : { file: null, filename: null },
                      )
                    }
                  >
                    <option value="text">Text</option>
                    <option value="file">File</option>
                  </select>
                </td>
                <td className="border-line border-r">
                  <input
                    aria-label={isFile ? `Part ${index + 1} file path` : `Part ${index + 1} value`}
                    className={cell}
                    type={!isFile && masked(index) ? "password" : "text"}
                    value={isFile ? (part.file ?? "") : (part.value ?? "")}
                    placeholder={isFile ? "Path in the workspace" : "Value"}
                    onChange={(e) =>
                      set(index, isFile ? { file: e.target.value } : { value: e.target.value })
                    }
                  />
                </td>
                <td className="border-line border-r">
                  <input
                    aria-label={`Part ${index + 1} content type`}
                    className={cell}
                    value={part.content_type ?? ""}
                    placeholder="Content type"
                    onChange={(e) => set(index, { content_type: e.target.value || null })}
                  />
                </td>
                <td className="text-center">
                  <Button
                    variant="ghost"
                    size="icon-sm"
                    aria-label={`Remove ${part.name || "this part"}`}
                    onClick={() => onChange(parts.filter((_, i) => i !== index))}
                  >
                    <Trash2 aria-hidden />
                  </Button>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
      <div className="flex gap-2">
        <Button size="sm" onClick={() => onChange([...parts, { name: "", value: "" }])}>
          Add a text part
        </Button>
        <Button size="sm" onClick={() => onChange([...parts, { name: "", file: "" }])}>
          Add a file
        </Button>
      </div>
    </div>
  );
}

export function BodyEditor({
  body,
  onChange,
  masked,
}: {
  body: Body;
  onChange: (body: Body) => void;
  masked: ReadonlySet<string>;
}) {
  const format = () => {
    if (body.type !== "json") return;
    const pretty = formatJson(body.content);
    if (pretty === null) toast.error("This isn't valid JSON, so it can't be formatted.");
    else onChange({ ...body, content: pretty });
  };

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="flex h-8 shrink-0 items-center gap-2 border-line border-b px-2">
        <Select value={body.type} onValueChange={(v) => onChange(switchBody(body, v as BodyType))}>
          <SelectTrigger aria-label="Body type" className="h-6 w-44">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {(Object.keys(BODY_LABELS) as BodyType[]).map((t) => (
              <SelectItem key={t} value={t}>
                {BODY_LABELS[t]}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        {body.type === "json" ? (
          <Button size="sm" variant="ghost" className="ml-auto" onClick={format}>
            Format
          </Button>
        ) : null}
      </div>
      <div className="min-h-0 flex-1 overflow-auto">
        {body.type === "none" ? (
          <p className="p-3 text-muted text-sm">This request has no body.</p>
        ) : null}
        {body.type === "json" ? (
          <CodeEditor
            key="json"
            label="JSON body"
            language="json"
            value={body.content}
            syncValue
            className="h-full"
            onChange={(content) => onChange({ ...body, content })}
          />
        ) : null}
        {body.type === "text" ? (
          <div className="flex h-full flex-col">
            <div className="shrink-0 border-line border-b p-2">
              <Field label="Content type" htmlFor="body-content-type">
                <Input
                  id="body-content-type"
                  className="w-72 font-mono"
                  value={body.content_type}
                  onChange={(e) => onChange({ ...body, content_type: e.target.value })}
                />
              </Field>
            </div>
            <CodeEditor
              key="text"
              label="Text body"
              language="text"
              value={body.content}
              syncValue
              className="min-h-0 flex-1"
              onChange={(content) => onChange({ ...body, content })}
            />
          </div>
        ) : null}
        {body.type === "form" ? (
          <RowsTable
            label="Form fields"
            rows={body.fields}
            masked={(i) => masked.has(`body.fields[${i}]`)}
            onChange={(fields) => onChange({ ...body, fields })}
          />
        ) : null}
        {body.type === "multipart" ? (
          <div className="p-2">
            <MultipartTable
              parts={body.parts}
              masked={(i) => masked.has(`body.parts[${i}]`)}
              onChange={(parts) => onChange({ ...body, parts })}
            />
          </div>
        ) : null}
        {body.type === "binary" ? (
          <div className="flex max-w-xl flex-col gap-3 p-3">
            <Field
              label="File"
              htmlFor="body-file"
              hint="A path inside the workspace, or in a folder listed in [api] allowed_folders."
            >
              <Input
                id="body-file"
                className="font-mono"
                value={body.file}
                onChange={(e) => onChange({ ...body, file: e.target.value })}
              />
            </Field>
            <Field label="Content type" htmlFor="body-binary-type">
              <Input
                id="body-binary-type"
                className="font-mono"
                value={body.content_type}
                onChange={(e) => onChange({ ...body, content_type: e.target.value })}
              />
            </Field>
          </div>
        ) : null}
        {body.type === "graphql" ? (
          <div className="grid h-full grid-cols-[3fr_2fr]">
            <div className="flex min-h-0 flex-col border-line border-r">
              <span className="shrink-0 px-2 py-1 text-faint text-xs">Query</span>
              <CodeEditor
                key="gql-query"
                label="GraphQL query"
                language="text"
                value={body.query}
                syncValue
                className="min-h-0 flex-1"
                onChange={(query) => onChange({ ...body, query })}
              />
            </div>
            <div className="flex min-h-0 flex-col">
              <span className="shrink-0 px-2 py-1 text-faint text-xs">Variables (JSON)</span>
              <CodeEditor
                key="gql-vars"
                label="GraphQL variables"
                language="json"
                value={body.variables}
                syncValue
                className="min-h-0 flex-1"
                onChange={(variables) => onChange({ ...body, variables })}
              />
            </div>
          </div>
        ) : null}
      </div>
    </div>
  );
}
