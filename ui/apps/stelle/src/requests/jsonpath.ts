/**
 * A small JSONPath for filtering a JSON response in the response pane:
 *
 *   $            the whole document
 *   .name        a key            ['name with spaces']  the same, quoted
 *   [0] [-1]     an item, from the end with a minus
 *   [1:3]        a slice
 *   [*] .*       every item or value
 *   ..name       a key at any depth
 *   [?(@.k == v)]  items whose key compares: == != < <= > >=, or [?(@.k)] that have it
 *
 * Enough for "show me the ids" and "orders over 100". A path it can't read throws, with
 * where it stopped.
 */

export class JsonPathError extends Error {}

type Json = unknown;

type Step =
  | { kind: "key"; key: string }
  | { kind: "index"; index: number }
  | { kind: "slice"; start: number | null; end: number | null }
  | { kind: "all" }
  | { kind: "deep"; key: string | null }
  | { kind: "filter"; path: string[]; op: string | null; value: Json };

const NAME = /^[A-Za-z_$][\w$-]*/;

function parseValue(text: string): Json {
  const t = text.trim();
  if (/^'.*'$/.test(t)) return t.slice(1, -1);
  try {
    return JSON.parse(t);
  } catch {
    throw new JsonPathError(`Can't read ${t} as a value. Quote text, like 'paid'.`);
  }
}

function parseFilter(body: string): Step {
  const m = /^@((?:\.[A-Za-z_$][\w$-]*)*)\s*(?:(==|!=|<=|>=|<|>)\s*(.+))?$/.exec(body.trim());
  if (!m) throw new JsonPathError(`Can't read the filter ?(${body}). Use ?(@.key == value).`);
  const path = (m[1] ?? "").split(".").filter(Boolean);
  return {
    kind: "filter",
    path,
    op: m[2] ?? null,
    value: m[3] === undefined ? null : parseValue(m[3]),
  };
}

export function parse(path: string): Step[] {
  let text = path.trim();
  if (!text.startsWith("$")) throw new JsonPathError("A path starts with $.");
  text = text.slice(1);
  const steps: Step[] = [];
  while (text) {
    if (text.startsWith("..")) {
      text = text.slice(2);
      if (text.startsWith("*")) {
        steps.push({ kind: "deep", key: null });
        text = text.slice(1);
        continue;
      }
      const m = NAME.exec(text);
      if (!m) throw new JsonPathError(`Expected a key after .. at "${text}".`);
      steps.push({ kind: "deep", key: m[0] });
      text = text.slice(m[0].length);
    } else if (text.startsWith(".")) {
      text = text.slice(1);
      if (text.startsWith("*")) {
        steps.push({ kind: "all" });
        text = text.slice(1);
        continue;
      }
      const m = NAME.exec(text);
      if (!m) throw new JsonPathError(`Expected a key after . at "${text}".`);
      steps.push({ kind: "key", key: m[0] });
      text = text.slice(m[0].length);
    } else if (text.startsWith("[")) {
      const close = text.startsWith("[?(") ? text.indexOf(")]") + 1 : text.indexOf("]");
      if (close <= 0) throw new JsonPathError(`A [ isn't closed at "${text}".`);
      const inner = text.slice(1, close).trim();
      text = text.slice(close + 1);
      if (inner === "*") steps.push({ kind: "all" });
      else if (/^'.*'$|^".*"$/.test(inner)) steps.push({ kind: "key", key: inner.slice(1, -1) });
      else if (/^-?\d+$/.test(inner)) steps.push({ kind: "index", index: Number(inner) });
      else if (/^-?\d*:-?\d*$/.test(inner)) {
        const [a = "", b = ""] = inner.split(":");
        steps.push({ kind: "slice", start: a ? Number(a) : null, end: b ? Number(b) : null });
      } else if (inner.startsWith("?(") && inner.endsWith(")"))
        steps.push(parseFilter(inner.slice(2, -1)));
      else throw new JsonPathError(`Can't read [${inner}].`);
    } else {
      throw new JsonPathError(`Unexpected "${text}". Steps start with . or [.`);
    }
  }
  return steps;
}

function isObject(v: Json): v is Record<string, Json> {
  return typeof v === "object" && v !== null && !Array.isArray(v);
}

function children(v: Json): Json[] {
  if (Array.isArray(v)) return v;
  if (isObject(v)) return Object.values(v);
  return [];
}

function descendants(v: Json, out: Json[]): void {
  out.push(v);
  for (const child of children(v)) descendants(child, out);
}

function compare(a: Json, op: string, b: Json): boolean {
  switch (op) {
    case "==":
      return a === b;
    case "!=":
      return a !== b;
    case "<":
      return typeof a === typeof b && (a as number) < (b as number);
    case "<=":
      return typeof a === typeof b && (a as number) <= (b as number);
    case ">":
      return typeof a === typeof b && (a as number) > (b as number);
    case ">=":
      return typeof a === typeof b && (a as number) >= (b as number);
    default:
      return false;
  }
}

function apply(step: Step, values: Json[]): Json[] {
  const out: Json[] = [];
  for (const v of values) {
    switch (step.kind) {
      case "key":
        if (isObject(v) && step.key in v) out.push(v[step.key]);
        break;
      case "index":
        if (Array.isArray(v)) {
          const i = step.index < 0 ? v.length + step.index : step.index;
          if (i >= 0 && i < v.length) out.push(v[i]);
        }
        break;
      case "slice":
        if (Array.isArray(v)) out.push(...v.slice(step.start ?? undefined, step.end ?? undefined));
        break;
      case "all":
        out.push(...children(v));
        break;
      case "deep": {
        const all: Json[] = [];
        descendants(v, all);
        for (const node of all) {
          if (step.key === null) out.push(...children(node));
          else if (isObject(node) && step.key in node) out.push(node[step.key]);
        }
        break;
      }
      case "filter":
        for (const item of children(v)) {
          let target: Json = item;
          let found = true;
          for (const key of step.path) {
            if (isObject(target) && key in target) target = target[key];
            else {
              found = false;
              break;
            }
          }
          if (found && (step.op === null || compare(target, step.op, step.value))) out.push(item);
        }
        break;
    }
  }
  return out;
}

/** Every value the path selects, in document order. */
export function query(document: Json, path: string): Json[] {
  let values: Json[] = [document];
  for (const step of parse(path)) values = apply(step, values);
  return values;
}
