"""Where chart templates live: Stelle's own, the workspace's and the user's.

Built-in templates are YAML files in `templates/` beside this module. Yours
are in the workspace's `charts/templates/`, or in the user config folder so
every workspace sees them. A file that doesn't validate is skipped and
reported; it never stops the others from loading.
"""

import hashlib
import secrets
from dataclasses import dataclass
from functools import cache
from importlib import resources
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from stelle.core import fileops
from stelle.core import workspace as workspaces
from stelle.core.errors import StelleError
from stelle.core.workspace import Workspace
from stelle.data.charts.models import (
    GROUP_LABELS,
    ChartTemplate,
    Origin,
    SaveScope,
    TemplateInfo,
    TemplateProblem,
)
from stelle.data.charts.render import render_prep, render_spec
from stelle.data.guard import check_read_only

SUFFIX = ".yaml"
MAX_FILE_BYTES = 200_000
_GROUP_ORDER = {group: index for index, group in enumerate(GROUP_LABELS)}


@dataclass(frozen=True)
class Loaded:
    template: ChartTemplate
    origin: Origin
    path: str
    """Shown to the user: relative to the workspace, or absolute for the config folder."""

    def info(self) -> TemplateInfo:
        t = self.template
        return TemplateInfo(
            id=t.id,
            name=t.name,
            group=t.group,
            group_label=GROUP_LABELS[t.group],
            question=t.question,
            origin=self.origin,
            slots=t.slots,
            options=t.options,
            has_prep=t.prep is not None,
            notes=t.notes,
        )


class TemplateError(ValueError):
    """Why a template file can't be used."""


def parse_template(text: str, *, stem: str | None = None) -> ChartTemplate:
    """A template from its YAML, checked all the way: the model, the prep and the spec."""
    try:
        data: Any = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        mark = getattr(exc, "problem_mark", None)
        where = f" at line {mark.line + 1}" if mark is not None else ""
        raise TemplateError(f"it isn't valid YAML{where}") from None
    if not isinstance(data, dict):
        raise TemplateError("it has to be a YAML mapping with id, name, group, slots and spec")
    try:
        template = ChartTemplate.model_validate(data)
    except ValidationError as exc:
        problems = "; ".join(
            f"{'.'.join(str(p) for p in err['loc']) or 'template'}: "
            f"{err['msg'].removeprefix('Value error, ')}"
            for err in exc.errors(include_url=False, include_input=False)[:5]
        )
        raise TemplateError(problems) from None
    if stem is not None and template.id != stem:
        raise TemplateError(f"its id is {template.id!r}, so the file has to be {template.id}.yaml")
    check_template(template)
    return template


def check_template(template: ChartTemplate) -> None:
    """Fill the template with stand-in columns and check what comes out."""
    defaults = {o.name: o.default for o in template.options}
    everything: dict[str, str | None] = {s.name: s.name for s in template.slots}
    required: dict[str, str | None] = {
        s.name: (s.name if s.required else None) for s in template.slots
    }
    for mapping in (everything, required):
        sql = render_prep(template, mapping, defaults, "source")
        if sql is not None:
            try:
                check_read_only(sql, in_cell=True)
            except StelleError as exc:
                raise TemplateError(f"prep: {exc.message}") from None
        spec = render_spec(template, mapping, defaults)
        if not any(k in spec for k in ("mark", "layer", "facet", "concat", "hconcat", "vconcat")):
            raise TemplateError(
                "spec: nothing is left to draw when the optional slots are empty. "
                "Keep a mark or a layer that only uses required slots."
            )


def dump_template(template: ChartTemplate) -> str:
    """A template as its YAML file, with the fields in reading order."""
    data = template.model_dump(mode="json", exclude_defaults=True)
    data["slots"] = [s.model_dump(mode="json", exclude_defaults=True) for s in template.slots]
    ordered = {
        key: data[key]
        for key in ("id", "name", "group", "question", "slots", "options", "prep", "spec", "notes")
        if key in data
    }
    text: str = yaml.dump(  # pyright: ignore[reportUnknownMemberType]
        ordered, Dumper=_Dumper, sort_keys=False, allow_unicode=True, width=100, indent=2
    )
    return text


class _Dumper(yaml.SafeDumper):
    pass


def _represent_str(dumper: yaml.SafeDumper, value: str) -> yaml.ScalarNode:
    style = "|" if "\n" in value else None
    return dumper.represent_scalar(  # pyright: ignore[reportUnknownMemberType]
        "tag:yaml.org,2002:str", value, style=style
    )


_Dumper.add_representer(str, _represent_str)


def _read(path: Path, origin: Origin, shown: str) -> Loaded:
    try:
        if path.stat().st_size > MAX_FILE_BYTES:
            raise TemplateError(f"it's over {MAX_FILE_BYTES // 1000} KB")
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise TemplateError(f"it can't be read ({type(exc).__name__})") from None
    return Loaded(parse_template(text, stem=path.stem), origin, shown)


@cache
def builtin_templates() -> tuple[Loaded, ...]:
    """Stelle's own templates, by group and then by name. A broken one is a bug, so it raises."""
    folder = resources.files("stelle.data.charts") / "templates"
    found: list[Loaded] = []
    for entry in folder.iterdir():
        if not entry.name.endswith(SUFFIX):
            continue
        stem = entry.name.removesuffix(SUFFIX)
        try:
            template = parse_template(entry.read_text(encoding="utf-8"), stem=stem)
        except TemplateError as exc:
            raise RuntimeError(f"built-in chart template {entry.name}: {exc}") from None
        found.append(Loaded(template, "builtin", f"builtin/{entry.name}"))
    found.sort(key=lambda t: (_GROUP_ORDER[t.template.group], t.template.name.lower()))
    return tuple(found)


class TemplateStore:
    """Every chart template one workspace can use."""

    def __init__(self, workspace: Workspace) -> None:
        self.workspace = workspace
        self.workspace_dir = workspace.chart_templates
        self.user_dir = workspaces.user_config_dir() / "charts" / "templates"

    def folder(self, scope: SaveScope) -> Path:
        return self.workspace_dir if scope == "workspace" else self.user_dir

    def shown(self, path: Path, origin: Origin) -> str:
        if origin == "workspace":
            return path.relative_to(self.workspace.root).as_posix()
        return str(path)

    def load(self) -> tuple[list[Loaded], list[TemplateProblem]]:
        """Built-in templates, then the workspace's, then the user's.

        A file with the id of a template already loaded is skipped and reported.
        """
        loaded = list(builtin_templates())
        taken = {t.template.id: t for t in loaded}
        problems: list[TemplateProblem] = []
        places: list[tuple[Path, Origin]] = [
            (self.workspace_dir, "workspace"),
            (self.user_dir, "user"),
        ]
        for folder, origin in places:
            if not folder.is_dir():
                continue
            for path in sorted(folder.glob(f"*{SUFFIX}"), key=lambda p: p.name.lower()):
                if not path.is_file() or path.name.startswith("."):
                    continue
                shown = self.shown(path, origin)
                try:
                    item = _read(path, origin, shown)
                except TemplateError as exc:
                    problems.append(
                        TemplateProblem(
                            path=shown,
                            message=f"This template was skipped: {str(exc).rstrip('.')}.",
                        )
                    )
                    continue
                other = taken.get(item.template.id)
                if other is not None:
                    whose = (
                        "one of Stelle's own templates" if other.origin == "builtin" else other.path
                    )
                    problems.append(
                        TemplateProblem(
                            path=shown,
                            message=f"This template was skipped: its id, {item.template.id}, "
                            f"is also the id of {whose}. Give one of them another id.",
                        )
                    )
                    continue
                taken[item.template.id] = item
                loaded.append(item)
        return loaded, problems

    def get(self, template_id: str) -> Loaded:
        loaded, _ = self.load()
        for item in loaded:
            if item.template.id == template_id:
                return item
        raise StelleError(
            "chart_template_not_found",
            f"There's no chart template called {template_id!r}. "
            "List them with data_list_chart_templates.",
        )

    def target(self, template: ChartTemplate, scope: SaveScope, replace: bool) -> tuple[Path, bool]:
        """Where a template would be saved, and whether that replaces a file. Writes nothing."""
        if any(t.template.id == template.id for t in builtin_templates()):
            raise StelleError(
                "chart_template_exists",
                f"{template.id} is one of Stelle's own templates. Pick another name.",
            )
        path = self.folder(scope) / f"{template.id}{SUFFIX}"
        exists = path.is_file()
        if exists and not replace:
            raise StelleError(
                "chart_template_exists",
                f"You already have a template saved as {template.id}. "
                "Pick another name, or replace it.",
            )
        return path, exists

    def save(self, template: ChartTemplate, scope: SaveScope, *, replace: bool) -> "Saved":
        check_saved(template)
        path, replaced = self.target(template, scope, replace)
        text = dump_template(template)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f".{path.name}.{secrets.token_hex(4)}.tmp")
        try:
            tmp.write_text(text, encoding="utf-8", newline="\n")
            fileops.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)
        return Saved(
            loaded=Loaded(template, scope, self.shown(path, scope)),
            text=text,
            replaced=replaced,
            sha256=hashlib.sha256(text.encode("utf-8")).hexdigest(),
        )


@dataclass(frozen=True)
class Saved:
    loaded: Loaded
    text: str
    replaced: bool
    sha256: str


def check_saved(template: ChartTemplate) -> None:
    """The same checks a file gets on load, as an error the caller can show."""
    try:
        check_template(template)
    except TemplateError as exc:
        raise StelleError(
            "invalid_chart_template",
            f"This can't be saved as a template: {str(exc).rstrip('.')}.",
        ) from None
