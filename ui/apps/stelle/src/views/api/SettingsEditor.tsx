import {
  Field,
  Input,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  TriangleExclamationPoint,
} from "@stelle/ui";
import type { Settings } from "../../requests/types";

type Choice = "inherit" | "yes" | "no";

const toChoice = (v: boolean | null | undefined): Choice =>
  v === true ? "yes" : v === false ? "no" : "inherit";
const fromChoice = (c: string): boolean | null => (c === "yes" ? true : c === "no" ? false : null);

function YesNo({
  id,
  label,
  value,
  onChange,
  yes,
  no,
}: {
  id: string;
  label: string;
  value: boolean | null | undefined;
  onChange: (v: boolean | null) => void;
  yes: string;
  no: string;
}) {
  return (
    <Field label={label} htmlFor={id}>
      <Select value={toChoice(value)} onValueChange={(v) => onChange(fromChoice(v))}>
        <SelectTrigger id={id} className="w-64">
          <SelectValue />
        </SelectTrigger>
        <SelectContent>
          <SelectItem value="inherit">From the folder or collection</SelectItem>
          <SelectItem value="yes">{yes}</SelectItem>
          <SelectItem value="no">{no}</SelectItem>
        </SelectContent>
      </Select>
    </Field>
  );
}

function numberOrNull(text: string): number | null {
  const n = Number(text);
  return text.trim() === "" || !Number.isFinite(n) ? null : n;
}

/** Settings the request sets for itself. Left unset, the folder or collection decides. */
export function SettingsEditor({
  settings,
  onChange,
}: {
  settings: Settings;
  onChange: (settings: Settings) => void;
}) {
  const set = (patch: Settings) => {
    const next: Settings = { ...settings, ...patch };
    for (const key of Object.keys(next) as (keyof Settings)[]) {
      if (next[key] === null || next[key] === undefined) delete next[key];
    }
    onChange(next);
  };
  return (
    <div className="flex max-w-xl flex-col gap-3 p-3">
      <Field
        label="Timeout in seconds"
        htmlFor="set-timeout"
        hint="Empty means 30, or what the folder sets."
      >
        <Input
          id="set-timeout"
          className="tabular w-32"
          inputMode="decimal"
          value={settings.timeout_seconds ?? ""}
          onChange={(e) => set({ timeout_seconds: numberOrNull(e.target.value) })}
        />
      </Field>
      <YesNo
        id="set-redirects"
        label="Redirects"
        value={settings.follow_redirects}
        onChange={(v) => set({ follow_redirects: v })}
        yes="Follow them"
        no="Stop at the first one"
      />
      <Field label="Most redirects to follow" htmlFor="set-max-redirects" hint="Empty means 10.">
        <Input
          id="set-max-redirects"
          className="tabular w-32"
          inputMode="numeric"
          value={settings.max_redirects ?? ""}
          onChange={(e) => set({ max_redirects: numberOrNull(e.target.value) })}
        />
      </Field>
      <YesNo
        id="set-tls"
        label="TLS certificates"
        value={settings.verify_tls}
        onChange={(v) => set({ verify_tls: v })}
        yes="Check them"
        no="Don't check them"
      />
      {settings.verify_tls === false ? (
        <p className="flex items-start gap-1.5 text-warning text-xs" role="note">
          <TriangleExclamationPoint className="mt-px size-3.5 shrink-0" aria-hidden />
          Anyone between you and the server can read and change this request, secrets included. Use
          it only for a local server with a certificate you made.
        </p>
      ) : null}
      <YesNo
        id="set-http2"
        label="HTTP/2"
        value={settings.http2}
        onChange={(v) => set({ http2: v })}
        yes="Ask for HTTP/2"
        no="Use HTTP/1.1"
      />
    </div>
  );
}
