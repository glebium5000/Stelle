/** Calls for chart templates: the listing action, and the routes only the UI has. */

import { callAction, sendJson } from "../api/client";
import type {
  ApplyDiff,
  ChartPreview,
  ListChartTemplatesOut,
  OptionValues,
  RenderedTemplate,
  SaveDraft,
  SavedTemplate,
  SaveTemplateArgs,
  SlotMapping,
} from "../api/types";

const BASE = "/api/data/charts";

export const CHART_TEMPLATES_KEY = ["chart-templates"] as const;

/** A filled-in template: which one, on which cell, with which columns and settings. */
export type TemplateChoice = {
  notebook: string;
  cell: string;
  template: string;
  mapping?: SlotMapping;
  options?: OptionValues;
  chart?: string | null;
};

/** Every template against one cell's columns: the ones that fit first, then the rest. */
export function listTemplatesFor(notebook: string, cell: string): Promise<ListChartTemplatesOut> {
  return callAction<ListChartTemplatesOut>("data_list_chart_templates", {
    notebook,
    cell,
    show_all: true,
  });
}

/** The template drawn on the cell's first rows, `max_rows` of them at most. Changes nothing. */
export function previewTemplate(
  choice: TemplateChoice & { max_rows?: number },
): Promise<ChartPreview> {
  return sendJson<ChartPreview>("POST", `${BASE}/preview`, choice);
}

/** The cells the template adds, for the open copy of the notebook. Changes nothing. */
export function renderTemplate(choice: TemplateChoice): Promise<RenderedTemplate> {
  return sendJson<RenderedTemplate>("POST", `${BASE}/render`, choice);
}

/** What a waiting request to apply a template would add to the file. */
export function applyDiff(choice: TemplateChoice): Promise<ApplyDiff> {
  return sendJson<ApplyDiff>("POST", `${BASE}/apply-diff`, choice);
}

/** The template file a save would write. Writes nothing. */
export function saveDraft(args: SaveTemplateArgs): Promise<SaveDraft> {
  return sendJson<SaveDraft>("POST", `${BASE}/save-draft`, args);
}

export function saveTemplate(args: SaveTemplateArgs): Promise<SavedTemplate> {
  return sendJson<SavedTemplate>("POST", `${BASE}/save`, args);
}
