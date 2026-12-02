import { Button, Tabs, TabsContent, TabsList, TabsTrigger, Tooltip, X } from "@stelle/ui";
import type { SchemaTable } from "../../api/types";
import { type InspectorTab, useInspector } from "../../data/inspector";
import { ExplainPanel, type SpanHandlers } from "./ExplainPanel";
import { ProfilePanel } from "./ProfilePanel";

/** The panel beside the editor and results, with a table's profile and the explain breakdown. */
export function InspectorPanel({
  tables,
  explainCurrent,
  onExplain,
  handlers,
}: {
  tables: SchemaTable[];
  explainCurrent: boolean;
  onExplain: () => void;
  handlers: SpanHandlers;
}) {
  const tab = useInspector((s) => s.tab);
  const explain = useInspector((s) => s.explain);
  const { setTab, close } = useInspector.getState();
  return (
    <Tabs
      value={tab}
      onValueChange={(v) => setTab(v as InspectorTab)}
      className="flex h-full min-h-0 flex-col bg-raised"
    >
      <div className="flex shrink-0 items-center border-line border-b">
        <TabsList className="flex-1 border-b-0">
          <TabsTrigger value="profile">Profile</TabsTrigger>
          <TabsTrigger value="explain">Explain</TabsTrigger>
        </TabsList>
        <Tooltip content="Close the panel">
          <Button
            variant="ghost"
            size="icon-sm"
            className="mr-1"
            aria-label="Close the panel"
            onClick={close}
          >
            <X />
          </Button>
        </Tooltip>
      </div>
      <TabsContent value="profile" className="min-h-0 flex-1">
        <ProfilePanel tables={tables} />
      </TabsContent>
      <TabsContent value="explain" className="min-h-0 flex-1">
        <ExplainPanel
          explain={explain}
          current={explainCurrent}
          onExplain={onExplain}
          handlers={handlers}
        />
      </TabsContent>
    </Tabs>
  );
}
