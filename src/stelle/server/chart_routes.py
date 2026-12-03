"""Routes the web UI uses for the chart gallery and the approvals screen.

Previews, the cells for the open copy of a notebook, what a waiting request
would write, and saving a template to the user's config folder. They take the
UI and CLI tokens only and call `stelle.data.charts`. MCP clients get 403:
they list, apply and save through actions, where approvals apply, and their
save only ever goes to the workspace.
"""

from collections.abc import Callable

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel

from stelle.core.actions import ActionClass, ActionContext
from stelle.core.dispatcher import Dispatcher
from stelle.data.charts import notebook as charts
from stelle.data.charts.models import (
    ApplyChartTemplateIn,
    ApplyDiffOut,
    PreviewIn,
    PreviewOut,
    RenderedTemplate,
    SaveChartTemplateOut,
    SaveDraftOut,
    SaveTemplateRouteIn,
)
from stelle.data.notebooks.runtime import NotebookManager, manager_for
from stelle.server.auth import Caller


def chart_router(dispatcher: Dispatcher, user: Callable[[Request], Caller]) -> APIRouter:
    """`user` is the dependency that lets the UI and the CLI in and refuses MCP clients."""
    router = APIRouter(prefix="/api/data/charts")
    as_user = Depends(user)

    def manager(caller: Caller) -> NotebookManager:
        return manager_for(
            ActionContext(
                workspace=dispatcher.workspace,
                settings=dispatcher.settings,
                secrets=dispatcher.secrets,
                actor=caller.actor,
                started_at=dispatcher.started_at,
            )
        )

    def scrubbed[M: BaseModel](model: M) -> M:
        """Through the redactor, like everything else that leaves the core."""
        return type(model).model_validate(dispatcher.redactor.redact(model.model_dump(mode="json")))

    @router.post("/preview")
    def preview(body: PreviewIn, caller: Caller = as_user) -> PreviewOut:  # pyright: ignore[reportUnusedFunction]
        """A template drawn on the first rows of a cell in the open notebook. Changes nothing."""
        return scrubbed(charts.preview(manager(caller), body))

    @router.post("/render")
    def render(body: ApplyChartTemplateIn, caller: Caller = as_user) -> RenderedTemplate:  # pyright: ignore[reportUnusedFunction]
        """The cells a template adds, for the UI to put in the open copy. Changes nothing."""
        return scrubbed(charts.render_for_open_copy(manager(caller), body))

    @router.post("/apply-diff")
    def apply_diff(body: ApplyChartTemplateIn, caller: Caller = as_user) -> ApplyDiffOut:  # pyright: ignore[reportUnusedFunction]
        """What a waiting `data_apply_chart_template` would add to the file. Writes nothing."""
        return scrubbed(charts.apply_diff(manager(caller), body))

    @router.post("/save-draft")
    def save_draft(body: SaveTemplateRouteIn, caller: Caller = as_user) -> SaveDraftOut:  # pyright: ignore[reportUnusedFunction]
        """The template file a save would write. Writes nothing."""
        return scrubbed(charts.save_draft(manager(caller), body, body.scope))

    @router.post("/save")
    def save(body: SaveTemplateRouteIn, caller: Caller = as_user) -> SaveChartTemplateOut:  # pyright: ignore[reportUnusedFunction]
        """Save a chart as a template, in the workspace or in the user's config folder."""
        args = {
            "notebook": body.notebook,
            "cell": body.cell,
            "name": body.name,
            "scope": body.scope,
        }
        with dispatcher.user_change(
            caller.actor, "chart_template_save", args, ActionClass.WRITE
        ) as record:
            out = charts.save(manager(caller), body, body.scope)
            record.result.update({"template": out.id, "replaced": out.replaced})
            record.hashes[out.path] = out.sha256
        return scrubbed(out)

    return router
