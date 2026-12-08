import {
  Button,
  Eye,
  EyeOff,
  Field,
  Input,
  KeyRound,
  LoaderCircle,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  toast,
} from "@stelle/ui";
import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { ApiError, getJson, sendJson } from "../../api/client";
import { AUTH_LABELS, switchAuth } from "../../requests/draft";
import { keys, useTokenStatus } from "../../requests/queries";
import type { Auth, AuthType, LoginStarted, LoginStatus } from "../../requests/types";

type Props = {
  auth: Auth;
  onChange: (auth: Auth) => void;
  /** Fields holding a credential written out in the file, like `auth.token`. */
  masked: ReadonlySet<string>;
  onMoveSecret: (field: string) => void;
  /** The saved request's path, for sign-in and token status. */
  path: string | null;
  environment: string | null;
  dirty: boolean;
};

function SecretInput({
  id,
  value,
  onChange,
  field,
  masked,
  onMoveSecret,
  placeholder,
}: {
  id: string;
  value: string;
  onChange: (value: string) => void;
  field: string;
  masked: ReadonlySet<string>;
  onMoveSecret: (field: string) => void;
  placeholder?: string;
}) {
  const literal = masked.has(field);
  const [shown, setShown] = useState(false);
  return (
    <div className="flex items-center gap-1">
      <Input
        id={id}
        className="font-mono"
        type={literal && !shown ? "password" : "text"}
        value={value}
        placeholder={placeholder ?? "{{secret:name}}"}
        autoComplete="off"
        onChange={(e) => onChange(e.target.value)}
      />
      {literal ? (
        <>
          <Button
            variant="ghost"
            size="icon"
            aria-label={shown ? "Hide the value" : "Show the value"}
            onClick={() => setShown((s) => !s)}
          >
            {shown ? <EyeOff aria-hidden /> : <Eye aria-hidden />}
          </Button>
          <Button size="sm" onClick={() => onMoveSecret(field)}>
            <KeyRound aria-hidden />
            Move to secret store
          </Button>
        </>
      ) : null}
    </div>
  );
}

const sleep = (ms: number) => new Promise((resolve) => window.setTimeout(resolve, ms));

function OAuthStatus({
  path,
  environment,
  grant,
  dirty,
}: {
  path: string | null;
  environment: string | null;
  grant: "client_credentials" | "authorization_code";
  dirty: boolean;
}) {
  const client = useQueryClient();
  const status = useTokenStatus(path, environment, true);
  const [signingIn, setSigningIn] = useState(false);

  const signIn = async () => {
    if (!path) return;
    setSigningIn(true);
    try {
      const started = await sendJson<LoginStarted>("POST", "/api/oauth/logins", {
        request: path,
        environment,
      });
      window.open(started.authorization_url, "_blank", "noopener");
      const deadline = Date.now() + started.expires_in * 1000;
      while (Date.now() < deadline) {
        await sleep(1000);
        const now = await getJson<LoginStatus>(`/api/oauth/logins/${started.login_id}`);
        if (now.status === "done") {
          toast.success("Signed in. Stelle has the token.");
          break;
        }
        if (now.status !== "waiting") {
          toast.error(now.error ?? "Sign-in didn't finish.");
          break;
        }
      }
    } catch (e) {
      toast.error(e instanceof ApiError ? e.message : String(e));
    } finally {
      setSigningIn(false);
      void client.invalidateQueries({ queryKey: keys.token(path ?? "", environment) });
    }
  };

  const getToken = async () => {
    if (!path) return;
    setSigningIn(true);
    try {
      await sendJson("POST", "/api/oauth/tokens", { request: path, environment });
      toast.success("Stelle has a new token.");
    } catch (e) {
      toast.error(e instanceof ApiError ? e.message : String(e));
    } finally {
      setSigningIn(false);
      void client.invalidateQueries({ queryKey: keys.token(path, environment) });
    }
  };

  if (!path) {
    return <p className="text-muted text-xs">Save the request to get or check its token.</p>;
  }
  return (
    <div className="flex items-center gap-2 rounded-xs border border-line bg-raised px-2 py-1.5 text-sm">
      <span
        className={status.data?.token_set && !status.data.expired ? "text-success" : "text-muted"}
      >
        {status.isPending ? "Checking the token" : (status.data?.summary ?? status.error?.message)}
      </span>
      {grant === "authorization_code" ? (
        <Button
          size="sm"
          className="ml-auto"
          onClick={signIn}
          disabled={signingIn || dirty}
          title={dirty ? "Save first: sign-in uses the saved settings." : undefined}
        >
          {signingIn ? <LoaderCircle className="animate-spin" aria-hidden /> : null}
          {signingIn ? "Waiting for the browser" : "Sign in"}
        </Button>
      ) : (
        <Button
          size="sm"
          className="ml-auto"
          onClick={getToken}
          disabled={signingIn || dirty}
          title={dirty ? "Save first: the token uses the saved settings." : undefined}
        >
          {signingIn ? <LoaderCircle className="animate-spin" aria-hidden /> : null}
          Get token
        </Button>
      )}
    </div>
  );
}

export function AuthEditor({
  auth,
  onChange,
  masked,
  onMoveSecret,
  path,
  environment,
  dirty,
}: Props) {
  const set = (patch: Record<string, unknown>) => onChange({ ...auth, ...patch } as Auth);
  const secret = (field: string, value: string, label: string, placeholder?: string) => (
    <Field label={label} htmlFor={`auth-${field}`}>
      <SecretInput
        id={`auth-${field}`}
        value={value}
        field={`auth.${field}`}
        masked={masked}
        onMoveSecret={onMoveSecret}
        placeholder={placeholder}
        onChange={(v) => set({ [field]: v })}
      />
    </Field>
  );
  const text = (field: string, value: string, label: string, placeholder?: string) => (
    <Field label={label} htmlFor={`auth-${field}`}>
      <Input
        id={`auth-${field}`}
        className="font-mono"
        value={value}
        placeholder={placeholder}
        onChange={(e) => set({ [field]: e.target.value })}
      />
    </Field>
  );

  return (
    <div className="flex max-w-xl flex-col gap-3 p-3">
      <Field label="Type" htmlFor="auth-type">
        <Select value={auth.type} onValueChange={(v) => onChange(switchAuth(auth, v as AuthType))}>
          <SelectTrigger id="auth-type" className="w-60">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {(Object.keys(AUTH_LABELS) as AuthType[]).map((t) => (
              <SelectItem key={t} value={t}>
                {AUTH_LABELS[t]}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </Field>

      {auth.type === "inherit" ? (
        <p className="text-muted text-sm">Uses the auth set on its folder or collection.</p>
      ) : null}
      {auth.type === "none" ? <p className="text-muted text-sm">Sends no credentials.</p> : null}
      {auth.type === "bearer" ? secret("token", auth.token, "Token") : null}
      {auth.type === "basic" || auth.type === "digest" ? (
        <>
          {text("username", auth.username, "Username")}
          {secret("password", auth.password, "Password")}
        </>
      ) : null}
      {auth.type === "api_key" ? (
        <>
          {text("key", auth.key, "Name", "X-API-Key")}
          {secret("value", auth.value, "Value")}
          <Field label="Send it in" htmlFor="auth-add-to">
            <Select value={auth.add_to} onValueChange={(v) => set({ add_to: v })}>
              <SelectTrigger id="auth-add-to" className="w-60">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="header">A header</SelectItem>
                <SelectItem value="query">The query string</SelectItem>
              </SelectContent>
            </Select>
          </Field>
        </>
      ) : null}
      {auth.type === "oauth2" ? (
        <>
          <Field label="Grant" htmlFor="auth-grant">
            <Select value={auth.grant} onValueChange={(v) => set({ grant: v })}>
              <SelectTrigger id="auth-grant" className="w-60">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="client_credentials">Client credentials</SelectItem>
                <SelectItem value="authorization_code">Authorisation code with PKCE</SelectItem>
              </SelectContent>
            </Select>
          </Field>
          {text("token_url", auth.token_url, "Token URL", "https://id.example.com/oauth/token")}
          {auth.grant === "authorization_code"
            ? text(
                "authorization_url",
                auth.authorization_url,
                "Authorisation URL",
                "https://id.example.com/authorize",
              )
            : null}
          {text("client_id", auth.client_id, "Client id")}
          {secret("client_secret", auth.client_secret, "Client secret")}
          <Field label="Scopes" htmlFor="auth-scopes" hint="Separate them with spaces.">
            <Input
              id="auth-scopes"
              className="font-mono"
              value={auth.scopes.join(" ")}
              onChange={(e) => set({ scopes: e.target.value.split(/\s+/).filter(Boolean) })}
            />
          </Field>
          {text("audience", auth.audience, "Audience")}
          <Field label="Client authentication" htmlFor="auth-client-auth">
            <Select value={auth.client_auth} onValueChange={(v) => set({ client_auth: v })}>
              <SelectTrigger id="auth-client-auth" className="w-60">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="basic">Basic auth header</SelectItem>
                <SelectItem value="body">In the request body</SelectItem>
              </SelectContent>
            </Select>
          </Field>
          <OAuthStatus path={path} environment={environment} grant={auth.grant} dirty={dirty} />
        </>
      ) : null}
      {auth.type === "aws_sigv4" ? (
        <>
          {secret("access_key", auth.access_key, "Access key")}
          {secret("secret_key", auth.secret_key, "Secret key")}
          {secret("session_token", auth.session_token, "Session token", "Optional")}
          {text("region", auth.region, "Region", "eu-west-2")}
          {text("service", auth.service, "Service", "s3")}
        </>
      ) : null}
    </div>
  );
}
