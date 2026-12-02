from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from stelle.core.dispatcher import Completed, Dispatcher, Pending
from stelle.core.workspace import Workspace
from stelle.data.notebooks.models import CellView, NotebookView
from stelle.data.notebooks.runtime import NotebookManager, manager_for
from tests.data.conftest import UI

WriteNotebook = Callable[[str, str], Path]


def ok(result: Completed | Pending) -> dict[str, Any]:
    assert isinstance(result, Completed)
    return result.output


def cell(language: str, source: str, cell_id: str | None = None, data: str | None = None) -> str:
    attrs = ([f"#{cell_id}"] if cell_id else []) + ([f"data={data}"] if data else [])
    info = language + (" {" + " ".join(attrs) + "}" if attrs else "")
    return f"```{info}\n{source}\n```\n\n"


def by_id(view: NotebookView, cell_id: str) -> CellView:
    return next(c for c in view.cells if c.id == cell_id)


def states(view: NotebookView) -> dict[str, str | None]:
    return {c.id or c.key: c.state for c in view.cells if c.kind != "prose"}


@pytest.fixture
def loaded(dispatcher: Dispatcher, data_dir: Path) -> Dispatcher:
    """A workspace with the transactions fixture linked as a source."""
    ok(
        dispatcher.call(
            "data_import_file", {"path": "data/transactions.parquet", "mode": "link"}, "ui"
        )
    )
    return dispatcher


@pytest.fixture
def manager(dispatcher: Dispatcher) -> NotebookManager:
    return manager_for(dispatcher._context(UI))  # pyright: ignore[reportPrivateUsage]


@pytest.fixture
def write_notebook(workspace: Workspace) -> WriteNotebook:
    def write(name: str, text: str) -> Path:
        path = workspace.notebooks / f"{name}.md"
        path.write_bytes(text.encode("utf-8"))
        return path

    return write
