"""Where templates live: built in, in the workspace, in the user's config folder."""

import sys
from pathlib import Path

import pytest

from stelle.core.errors import StelleError
from stelle.core.workspace import CONFIG_DIR_ENV, Workspace, user_config_dir
from stelle.data.charts.models import ChartTemplate
from stelle.data.charts.store import (
    MAX_FILE_BYTES,
    TemplateStore,
    builtin_templates,
    dump_template,
)
from tests.data.charts.test_models import minimal


def mine(**changes: object) -> ChartTemplate:
    return ChartTemplate.model_validate(minimal(**changes))


def test_built_in_templates_load_in_group_order() -> None:
    loaded = builtin_templates()
    groups = [t.template.group for t in loaded]
    assert list(dict.fromkeys(groups)) == ["fraud", "product", "finance", "general"]
    for group in set(groups):
        names = [t.template.name.lower() for t in loaded if t.template.group == group]
        assert names == sorted(names)
    assert all(t.origin == "builtin" and t.path == f"builtin/{t.template.id}.yaml" for t in loaded)
    info = loaded[0].info()
    assert info.group_label == "Fraud and AML"
    assert info.has_prep


def test_the_user_folder_follows_the_environment(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # Imported at the top of this file, so this is the real function, not the test stand-in.
    monkeypatch.setenv(CONFIG_DIR_ENV, str(tmp_path / "elsewhere"))
    assert user_config_dir() == tmp_path / "elsewhere"
    monkeypatch.delenv(CONFIG_DIR_ENV)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    expected = {
        "win32": tmp_path / "appdata" / "Stelle",
        "darwin": tmp_path / "home" / "Library" / "Application Support" / "Stelle",
    }.get(sys.platform, tmp_path / "xdg" / "stelle")
    assert user_config_dir() == expected


def test_template_folders(config_dir: Path, workspace: Workspace) -> None:
    store = TemplateStore(workspace)
    assert store.folder("user") == config_dir / "charts" / "templates"
    assert store.folder("workspace") == workspace.root / "charts" / "templates"
    # Nothing is created just by looking.
    assert not config_dir.exists()
    assert not store.folder("workspace").exists()


def test_saved_templates_show_beside_the_built_in_ones(
    workspace: Workspace, config_dir: Path
) -> None:
    store = TemplateStore(workspace)
    in_workspace = store.save(mine(), "workspace", replace=False)
    in_config = store.save(mine(id="weekly_total", name="Weekly total"), "user", replace=False)
    assert in_workspace.loaded.path == "charts/templates/daily_total.yaml"
    assert in_config.loaded.path == str(config_dir / "charts" / "templates" / "weekly_total.yaml")
    assert not in_workspace.replaced

    loaded, problems = store.load()
    assert problems == []
    assert len(loaded) == 17
    origins = {t.template.id: t.origin for t in loaded if t.origin != "builtin"}
    assert origins == {"daily_total": "workspace", "weekly_total": "user"}
    assert store.get("weekly_total").template.name == "Weekly total"

    text = (workspace.root / in_workspace.loaded.path).read_text(encoding="utf-8")
    assert text == in_workspace.text == dump_template(mine())
    assert text.startswith("id: daily_total\nname: Daily total\ngroup: general\n")
    # No temporary file is left behind.
    assert [p.name for p in store.folder("workspace").iterdir()] == ["daily_total.yaml"]


def test_saving_over_a_template_needs_replace(workspace: Workspace) -> None:
    store = TemplateStore(workspace)
    store.save(mine(), "workspace", replace=False)
    with pytest.raises(StelleError) as err:
        store.save(mine(question="Something else?"), "workspace", replace=False)
    assert err.value.code == "chart_template_exists"
    assert "Pick another name, or replace it" in err.value.message
    again = store.save(mine(question="Something else?"), "workspace", replace=True)
    assert again.replaced
    assert store.get("daily_total").template.question == "Something else?"


def test_a_built_in_template_cannot_be_replaced(workspace: Workspace) -> None:
    store = TemplateStore(workspace)
    with pytest.raises(StelleError) as err:
        store.save(mine(id="waterfall"), "workspace", replace=True)
    assert err.value.code == "chart_template_exists"
    assert "one of Stelle's own templates" in err.value.message


def test_an_unknown_template_says_how_to_list_them(workspace: Workspace) -> None:
    with pytest.raises(StelleError) as err:
        TemplateStore(workspace).get("nope")
    assert err.value.code == "chart_template_not_found"
    assert "data_list_chart_templates" in err.value.message


def test_a_bad_file_is_skipped_with_a_clear_reason(workspace: Workspace, config_dir: Path) -> None:
    store = TemplateStore(workspace)
    folder = store.folder("workspace")
    folder.mkdir(parents=True)
    good = dump_template(mine())
    (folder / "daily_total.yaml").write_text(good, encoding="utf-8")
    (folder / "broken.yaml").write_text("id: broken\n\tname: tabbed\n", encoding="utf-8")
    (folder / "renamed.yaml").write_text(good, encoding="utf-8")
    (folder / "no_group.yaml").write_text(
        dump_template(mine(id="no_group")).replace("group: general\n", ""), encoding="utf-8"
    )
    (folder / "waterfall.yaml").write_text(dump_template(mine(id="waterfall")), encoding="utf-8")
    (folder / "writes.yaml").write_text(
        dump_template(mine(id="writes")).replace("spec:", "prep: drop table {{source}}\nspec:"),
        encoding="utf-8",
    )
    (folder / "huge.yaml").write_text("#" * (MAX_FILE_BYTES + 1), encoding="utf-8")
    (folder / "notes.txt").write_text("not a template", encoding="utf-8")
    (folder / ".hidden.yaml").write_text("nor this", encoding="utf-8")
    user = store.folder("user")
    user.mkdir(parents=True)
    (user / "daily_total.yaml").write_text(good, encoding="utf-8")

    loaded, problems = store.load()
    assert [t.template.id for t in loaded if t.origin != "builtin"] == ["daily_total"]
    assert len(loaded) == 16
    told = {Path(p.path).name: p.message for p in problems if "charts/templates" in p.path}
    assert told["broken.yaml"] == "This template was skipped: it isn't valid YAML at line 2."
    assert "its id is 'daily_total', so the file has to be daily_total.yaml" in told["renamed.yaml"]
    assert told["no_group.yaml"].startswith("This template was skipped: group: ")
    assert "is also the id of one of Stelle's own templates" in told["waterfall.yaml"]
    assert told["writes.yaml"].startswith("This template was skipped: prep: ")
    assert told["huge.yaml"] == "This template was skipped: it's over 200 KB."
    assert "notes.txt" not in told and ".hidden.yaml" not in told
    # The user's copy loses to the workspace's, and says which file it clashes with.
    clash = next(p for p in problems if p.path == str(user / "daily_total.yaml"))
    assert "is also the id of charts/templates/daily_total.yaml" in clash.message
    assert all(p.message.endswith(".") and ".." not in p.message for p in problems)
