"""The chart template actions MCP clients, the CLI and the web UI share.

Listing is free. Applying writes a notebook's file and saving writes a
template file, so both are `write` actions. The approvals screen shows the
cells or the template through the routes in `server/chart_routes.py`.
"""

from stelle.core.actions import ActionContext, AuditResult, action
from stelle.data.charts import notebook as charts
from stelle.data.charts.models import (
    ApplyChartTemplateIn,
    ApplyChartTemplateOut,
    ListChartTemplatesIn,
    ListChartTemplatesOut,
    SaveChartTemplateIn,
    SaveChartTemplateOut,
)
from stelle.data.notebooks.runtime import manager_for


@action(
    "data_list_chart_templates",
    action_class="read",
    input=ListChartTemplatesIn,
    output=ListChartTemplatesOut,
    summary=lambda a: (
        f"List chart templates for cell {a.cell} in notebook {a.notebook}"
        if a.notebook and a.cell
        else "List chart templates"
    ),
    audit=lambda a, out: AuditResult(
        summary={"templates": len(out.templates) + len(out.matches), "skipped": len(out.problems)}
    ),
)
def data_list_chart_templates(
    ctx: ActionContext, args: ListChartTemplatesIn
) -> ListChartTemplatesOut:
    """List chart templates: ready-made charts for a question, such as a time series with anomaly
    bands, a funnel, a waterfall or a candlestick. Read-only. Use it before you write a Vega-Lite
    spec by hand: a template aggregates in SQL where the raw rows would mislead, and follows the
    app's theme. With notebook and cell it returns the templates that fit that cell's result,
    best first, each with a guess for every slot and the reason. A slot is a column the chart
    needs, of a kind: temporal, quantitative, nominal, ordinal or id. The cell has to have run.
    Without a cell it returns every template with its slots and options.
    """
    return charts.list_templates(manager_for(ctx), args, mcp=ctx.actor.kind == "mcp")


@action(
    "data_apply_chart_template",
    action_class="write",
    input=ApplyChartTemplateIn,
    output=ApplyChartTemplateOut,
    summary=lambda a: f"Add the {a.template} chart of cell {a.cell} to notebook {a.notebook}",
    audit=lambda a, out: AuditResult(
        summary={"notebook": out.notebook, "template": out.template, "cells": len(out.cells)},
        hashes={out.path: out.sha256},
    ),
)
def data_apply_chart_template(
    ctx: ActionContext, args: ApplyChartTemplateIn
) -> ApplyChartTemplateOut:
    """Add a chart to a notebook from a template, drawing the result of one cell. Needs the
    user's approval, and they see the cells it would add: the chart, and before it a SQL cell
    when the template aggregates first. Pass the template's id and the cell's id. Slots you leave
    out of mapping get the best-fitting column, the same guess data_list_chart_templates gives,
    and options keep their defaults. The cells go into the file right after the charted cell.
    Returns the cells, the diff and the file's SHA-256. It doesn't run anything: call
    data_run_notebook_cell on the new SQL cell if there is one.
    """
    return charts.apply(manager_for(ctx), args)


@action(
    "data_save_chart_template",
    action_class="write",
    input=SaveChartTemplateIn,
    output=SaveChartTemplateOut,
    summary=lambda a: (
        f"Save chart {a.cell} of notebook {a.notebook} as the template {a.name!r}"
        + (", replacing the one saved under that name" if a.replace else "")
    ),
    audit=lambda a, out: AuditResult(
        summary={"template": out.id, "replaced": out.replaced}, hashes={out.path: out.sha256}
    ),
)
def data_save_chart_template(ctx: ActionContext, args: SaveChartTemplateIn) -> SaveChartTemplateOut:
    """Save a chart cell as a template in the workspace, in charts/templates/, so it can be
    applied to other results with the same shape. Needs the user's approval, and they see the
    template file it would write. The columns the chart's spec uses become slots: name them in
    slots to choose which ones and their kinds, or leave slots empty to take them all. The cell
    the chart draws has to have run, so the column types are known. Returns the template's id,
    its path and the YAML written.
    """
    return charts.save(manager_for(ctx), args, "workspace")
