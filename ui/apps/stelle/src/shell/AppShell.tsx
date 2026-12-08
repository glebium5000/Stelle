import {
  Badge,
  CheckSquare,
  cn,
  Monitor,
  Moon,
  NotebookText,
  ScrollText,
  Send,
  Sun,
  Table2,
  type ThemeChoice,
  Toaster,
  Tooltip,
  TooltipProvider,
  toast,
  useTheme,
} from "@stelle/ui";
import { useQuery } from "@tanstack/react-query";
import { type ReactNode, useEffect, useMemo, useRef } from "react";
import { getJson } from "../api/client";
import type { Health } from "../api/types";
import { ApiScreen } from "../views/api/ApiScreen";
import { ApprovalsView } from "../views/approvals/ApprovalsView";
import { newlyPending, useApprovals } from "../views/approvals/useApprovals";
import { AuditView } from "../views/audit/AuditView";
import { DataScreen } from "../views/data/DataScreen";
import { NotebooksScreen } from "../views/notebooks/NotebooksScreen";
import { CommandPalette } from "./CommandPalette";
import { type AppCommand, useCommandRegistry, useCommands, useShortcutListener } from "./commands";
import { type Route, useRoute } from "./route";

const THEME_NEXT: Record<ThemeChoice, ThemeChoice> = {
  system: "light",
  light: "dark",
  dark: "system",
};
const THEME_LABEL: Record<ThemeChoice, string> = {
  system: "Theme follows the system",
  light: "Light theme",
  dark: "Dark theme",
};

/**
 * The pending count for the rail, and a toast for each request that arrives while the
 * app is open. Requests already waiting when it opens only show in the count.
 */
function usePendingApprovals(onReview: () => void): number {
  const approvals = useApprovals();
  const seen = useRef<Set<string> | null>(null);
  const onReviewRef = useRef(onReview);
  onReviewRef.current = onReview;
  const data = approvals.data;
  useEffect(() => {
    if (!data) return;
    if (seen.current === null) {
      seen.current = new Set(data.map((a) => a.id));
      return;
    }
    for (const approval of newlyPending(seen.current, data)) {
      toast(`${approval.actor} asks to: ${approval.summary}`, {
        id: approval.id,
        description: `${approval.action}, ${approval.action_class}`,
        action: { label: "Review", onClick: () => onReviewRef.current() },
      });
    }
    for (const approval of data) seen.current.add(approval.id);
  }, [data]);
  return data?.filter((a) => a.status === "pending").length ?? 0;
}

function RailButton({
  label,
  active,
  onClick,
  children,
  badge,
}: {
  label: string;
  active: boolean;
  onClick: () => void;
  children: ReactNode;
  badge?: number;
}) {
  return (
    <Tooltip content={label} side="right">
      <button
        type="button"
        aria-label={badge ? `${label}, ${badge} waiting` : label}
        aria-current={active ? "page" : undefined}
        onClick={onClick}
        className={cn(
          "relative flex size-9 items-center justify-center rounded-sm text-muted hover:bg-sunken hover:text-fg [&_svg]:size-4.5",
          active && "bg-accent-soft text-accent hover:bg-accent-soft hover:text-accent",
        )}
      >
        {children}
        {badge ? (
          <Badge tone="accent" className="absolute -top-0.5 -right-0.5 h-4 min-w-4 px-1">
            {badge > 99 ? "99+" : badge}
          </Badge>
        ) : null}
      </button>
    </Tooltip>
  );
}

export function AppShell() {
  const [route, go, rest] = useRoute();
  const { choice, theme, setChoice } = useTheme();
  const health = useQuery({
    queryKey: ["health"],
    queryFn: ({ signal }) => getJson<Health>("/api/health", signal),
    staleTime: Number.POSITIVE_INFINITY,
  });
  const count = usePendingApprovals(() => go("approvals"));
  const setPaletteOpen = useCommandRegistry((s) => s.setPaletteOpen);
  useShortcutListener();

  const commands = useMemo<AppCommand[]>(
    () => [
      {
        id: "palette.open",
        label: "Show commands",
        group: "General",
        shortcut: { mod: true, code: "KeyK" },
        run: () => setPaletteOpen(!useCommandRegistry.getState().paletteOpen),
      },
      { id: "go.data", label: "Go to Data", group: "General", run: () => go("data") },
      {
        id: "go.notebooks",
        label: "Go to Notebooks",
        group: "General",
        run: () => go("notebooks"),
      },
      { id: "go.api", label: "Go to API", group: "General", run: () => go("api") },
      {
        id: "go.approvals",
        label: "Go to Approvals",
        group: "General",
        run: () => go("approvals"),
      },
      { id: "go.audit", label: "Go to Audit log", group: "General", run: () => go("audit") },
      {
        id: "theme.system",
        label: "Theme: follow the system",
        group: "General",
        run: () => setChoice("system"),
      },
      { id: "theme.light", label: "Theme: light", group: "General", run: () => setChoice("light") },
      { id: "theme.dark", label: "Theme: dark", group: "General", run: () => setChoice("dark") },
    ],
    [setPaletteOpen, setChoice, go],
  );
  useCommands(commands);

  const screens: Record<Route, ReactNode> = {
    data: <DataScreen />,
    notebooks: (
      <NotebooksScreen open={rest} onOpen={(name) => go("notebooks", name)} theme={theme} />
    ),
    api: <ApiScreen />,
    approvals: <ApprovalsView />,
    audit: <AuditView />,
  };

  return (
    <TooltipProvider>
      <div className="flex h-full min-w-[1024px] bg-canvas text-fg">
        <nav
          aria-label="Tools"
          className="flex w-12 shrink-0 flex-col items-center gap-1 border-line border-r bg-raised py-2"
        >
          <RailButton label="Data" active={route === "data"} onClick={() => go("data")}>
            <Table2 aria-hidden />
          </RailButton>
          <RailButton
            label="Notebooks"
            active={route === "notebooks"}
            onClick={() => go("notebooks", route === "notebooks" ? rest : null)}
          >
            <NotebookText aria-hidden />
          </RailButton>
          <RailButton label="API" active={route === "api"} onClick={() => go("api")}>
            <Send aria-hidden />
          </RailButton>
          <div className="mt-auto flex flex-col items-center gap-1">
            <RailButton
              label="Approvals"
              active={route === "approvals"}
              onClick={() => go("approvals")}
              badge={count}
            >
              <CheckSquare aria-hidden />
            </RailButton>
            <RailButton label="Audit log" active={route === "audit"} onClick={() => go("audit")}>
              <ScrollText aria-hidden />
            </RailButton>
            <RailButton
              label={`${THEME_LABEL[choice]}. Click to change.`}
              active={false}
              onClick={() => setChoice(THEME_NEXT[choice])}
            >
              {choice === "system" ? (
                <Monitor aria-hidden />
              ) : choice === "light" ? (
                <Sun aria-hidden />
              ) : (
                <Moon aria-hidden />
              )}
            </RailButton>
          </div>
        </nav>
        <main
          className="flex min-w-0 flex-1 flex-col"
          aria-label={health.data?.workspace ?? "Stelle"}
        >
          {screens[route]}
        </main>
      </div>
      <CommandPalette />
      <Toaster theme={theme} />
    </TooltipProvider>
  );
}
