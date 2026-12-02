"""Check the licences of every installed Python and npm dependency.

Fails on GPL, AGPL, LGPL, SSPL, BSL, Commons Clause and unknown licences.
A package can pass anyway if it has a row in docs/licence-exceptions.md.
Font packages from Fontsource may also use the SIL Open Font Licence.

Usage: uv run python scripts/check_licences.py [--exceptions PATH]
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, cast

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_EXCEPTIONS = ROOT / "docs" / "licence-exceptions.md"
UI_DIR = ROOT / "ui"

Ecosystem = Literal["python", "npm"]
Status = Literal["allowed", "denied", "unknown"]
ECOSYSTEMS: tuple[Ecosystem, ...] = ("python", "npm")

# Permissive licences. Keys are canonical names; values are the spellings
# found in SPDX ids, PyPI classifiers and free-text licence fields.
ALLOWED: dict[str, tuple[str, ...]] = {
    "MIT": ("mit", "mit license", "mit-0", "expat"),
    "BSD": (
        "bsd",
        "bsd license",
        "0bsd",
        "bsd-2-clause",
        "bsd-3-clause",
        "bsd 2-clause",
        "bsd 3-clause",
        "2-clause bsd license",
        "3-clause bsd license",
        "new bsd license",
        "simplified bsd license",
    ),
    "Apache-2.0": (
        "apache-2.0",
        "apache 2.0",
        "apache-2",
        "apache 2",
        "apache license 2.0",
        "apache license, version 2.0",
        "apache license version 2.0",
        "apache software license",
        "apache software license 2.0",
    ),
    "ISC": ("isc", "isc license", "isc license (iscl)"),
    "MPL-2.0": ("mpl-2.0", "mpl 2.0", "mozilla public license 2.0 (mpl 2.0)"),
    "PSF-2.0": ("psf-2.0", "python-2.0", "psf", "python software foundation license"),
    "CC0-1.0": ("cc0-1.0", "cc0 1.0 universal (cc0 1.0) public domain dedication"),
    "Unlicense": ("unlicense", "the unlicense", "the unlicense (unlicense)"),
    "BlueOak-1.0.0": ("blueoak-1.0.0",),
    "Zlib": ("zlib", "zlib/libpng license"),
}
_ALLOWED_LOOKUP = {alias: name for name, aliases in ALLOWED.items() for alias in aliases}

# Checked in order, so AGPL and LGPL are named before plain GPL.
# "BSL-1.0" is the Boost licence, not the Business Source License, so it is
# left out here. It still fails as unknown unless it has an exception.
DENIED: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("AGPL", re.compile(r"\bagpl|affero")),
    ("LGPL", re.compile(r"\blgpl|lesser general public|library general public")),
    ("GPL", re.compile(r"\bgpl|general public licen[cs]e")),
    ("SSPL", re.compile(r"\bsspl|server side public")),
    ("BSL", re.compile(r"\bbusl\b|business source|\bbsl\b(?!-1\.0)")),
)
# The SIL Open Font Licence is allowed for fonts only: npm packages under these
# scopes. Anywhere else it fails as unknown.
FONT_LICENCES: dict[str, tuple[str, ...]] = {
    "OFL-1.1": ("ofl-1.1", "ofl", "sil open font license 1.1", "sil open font license"),
}
FONT_SCOPES = ("@fontsource/", "@fontsource-variable/")
_FONT_LOOKUP = {alias: name for name, aliases in FONT_LICENCES.items() for alias in aliases}

COMMONS_CLAUSE = re.compile(r"commons[\s-]clause", re.IGNORECASE)
SPDX_OPERATOR = re.compile(r"\s(?:OR|AND|WITH)\s|^\(")


class LicenceCheckError(Exception):
    """The check could not run. Not the same as a failing licence."""


@dataclass(frozen=True)
class Verdict:
    status: Status
    families: tuple[str, ...] = ()


@dataclass(frozen=True)
class Package:
    ecosystem: Ecosystem
    name: str
    version: str
    licence: str


@dataclass(frozen=True)
class LicenceException:
    ecosystem: Ecosystem
    name: str
    licence: str
    reason: str


@dataclass(frozen=True)
class Problem:
    package: Package
    verdict: Verdict


# Licence matching


def is_font_package(ecosystem: Ecosystem, name: str) -> bool:
    """A Fontsource font package, the only kind that may use the Open Font Licence."""
    return ecosystem == "npm" and name.lower().startswith(FONT_SCOPES)


def classify(licence: str, *, font: bool = False) -> Verdict:
    """Classify a licence string as allowed, denied or unknown.

    With `font`, the SIL Open Font Licence counts as allowed too.
    """
    text = licence.strip()
    if not text:
        return Verdict("unknown")
    if COMMONS_CLAUSE.search(text):
        return Verdict("denied", ("Commons Clause",))
    # pip-licenses joins several classifiers with "; ". Treat them as all
    # applying at once, which is the cautious reading.
    parts = [part.strip() for part in text.split(";") if part.strip()]
    return _all_of([_classify_expression(part, font) for part in parts])


def _classify_expression(text: str, font: bool) -> Verdict:
    if not SPDX_OPERATOR.search(text):
        return _classify_term(text, font)
    tokens = re.findall(r"\(|\)|[^\s()]+", text)
    return _SpdxParser(tokens, font).parse()


def _classify_term(term: str, font: bool) -> Verdict:
    key = " ".join(term.lower().replace("licence", "license").split())
    for family, pattern in DENIED:
        if pattern.search(key):
            return Verdict("denied", (family,))
    if key in _ALLOWED_LOOKUP:
        return Verdict("allowed")
    if font and key in _FONT_LOOKUP:
        return Verdict("allowed")
    return Verdict("unknown")


def _all_of(verdicts: list[Verdict]) -> Verdict:
    """Combine verdicts where every licence applies (SPDX AND)."""
    denied = [f for v in verdicts if v.status == "denied" for f in v.families]
    if denied:
        return Verdict("denied", tuple(dict.fromkeys(denied)))
    if any(v.status == "unknown" for v in verdicts):
        return Verdict("unknown")
    return Verdict("allowed")


def _any_of(verdicts: list[Verdict]) -> Verdict:
    """Combine verdicts where the user may pick one licence (SPDX OR)."""
    if any(v.status == "allowed" for v in verdicts):
        return Verdict("allowed")
    return _all_of(verdicts)


class _SpdxParser:
    """Small recursive-descent parser for SPDX licence expressions.

    expr := and_expr ("OR" and_expr)*
    and_expr := atom ("AND" atom)*
    atom := "(" expr ")" | licence-id ["WITH" exception-id]
    """

    def __init__(self, tokens: list[str], font: bool) -> None:
        self.tokens = tokens
        self.font = font
        self.pos = 0

    def parse(self) -> Verdict:
        verdict = self._expr()
        if self.pos != len(self.tokens):
            return Verdict("unknown")
        return verdict

    def _peek(self) -> str | None:
        return self.tokens[self.pos] if self.pos < len(self.tokens) else None

    def _take(self) -> str | None:
        token = self._peek()
        self.pos += 1
        return token

    def _expr(self) -> Verdict:
        verdicts = [self._and_expr()]
        while self._peek() == "OR":
            self._take()
            verdicts.append(self._and_expr())
        return _any_of(verdicts)

    def _and_expr(self) -> Verdict:
        verdicts = [self._atom()]
        while self._peek() == "AND":
            self._take()
            verdicts.append(self._atom())
        return _all_of(verdicts)

    def _atom(self) -> Verdict:
        token = self._take()
        if token is None or token in {")", "OR", "AND", "WITH"}:
            return Verdict("unknown")
        if token == "(":
            verdict = self._expr()
            if self._take() != ")":
                return Verdict("unknown")
            return verdict
        verdict = _classify_term(token, self.font)
        if self._peek() == "WITH":
            # An exception such as Classpath-exception-2.0 relaxes a licence
            # but doesn't change its family, so the base licence decides.
            self._take()
            self._take()
        return verdict


# Exceptions file

_EXCEPTION_COLUMNS = ("ecosystem", "package", "licence", "reason")


def parse_exceptions(markdown: str) -> list[LicenceException]:
    """Read the exceptions table from docs/licence-exceptions.md."""
    rows = [
        line.strip()
        for line in markdown.splitlines()
        if line.strip().startswith("|") and line.strip().endswith("|")
    ]
    if not rows:
        raise LicenceCheckError(
            "The exceptions file has no table. Restore the header row: "
            "| Ecosystem | Package | Licence | Reason |"
        )
    header = [cell.lower() for cell in _cells(rows[0])]
    if tuple(header) != _EXCEPTION_COLUMNS:
        raise LicenceCheckError(
            f"The exceptions table has columns {header}. "
            "Use | Ecosystem | Package | Licence | Reason |."
        )
    exceptions: list[LicenceException] = []
    for row in rows[1:]:
        cells = _cells(row)
        if all(set(cell) <= {"-", ":", " "} for cell in cells):
            continue
        if len(cells) != len(_EXCEPTION_COLUMNS):
            raise LicenceCheckError(f"This exceptions row needs four cells: {row}")
        ecosystem, name, licence, reason = cells
        ecosystem = ecosystem.lower()
        if ecosystem not in ECOSYSTEMS:
            raise LicenceCheckError(
                f"Unknown ecosystem '{ecosystem}' in exceptions row: {row}. Use python or npm."
            )
        if not name or not licence:
            raise LicenceCheckError(f"This exceptions row needs a package and a licence: {row}")
        if not reason:
            raise LicenceCheckError(f"Add a reason to this exceptions row: {row}")
        exceptions.append(LicenceException(ecosystem, name, licence, reason))
    return exceptions


def _cells(row: str) -> list[str]:
    return [cell.strip() for cell in row.strip().strip("|").split("|")]


def _normalise_name(ecosystem: Ecosystem, name: str) -> str:
    if ecosystem == "python":
        return re.sub(r"[-_.]+", "-", name).lower()
    return name.lower()


# Collecting installed packages


def parse_pip_licenses(output: str) -> list[Package]:
    """Parse `pip-licenses --format=json` output."""
    entries = cast(list[dict[str, str]], json.loads(output))
    return [
        Package("python", entry["Name"], entry["Version"], entry["License"]) for entry in entries
    ]


def parse_pnpm_licenses(output: str) -> list[Package]:
    """Parse `pnpm licenses list --json` output."""
    if not output.strip():
        return []
    groups = cast(dict[str, list[dict[str, object]]], json.loads(output))
    packages: list[Package] = []
    for group_licence, entries in groups.items():
        for entry in entries:
            versions = cast(list[str], entry.get("versions", []))
            licence = str(entry.get("license") or group_licence)
            packages.append(Package("npm", str(entry["name"]), ", ".join(versions), licence))
    return packages


def _run(command: list[str], cwd: Path | None = None) -> str:
    try:
        result = subprocess.run(command, cwd=cwd, capture_output=True, text=True, check=False)
    except FileNotFoundError as error:
        raise LicenceCheckError(f"Couldn't run {command[0]}. Is it installed?") from error
    if result.returncode != 0:
        raise LicenceCheckError(
            f"{' '.join(command)} failed with exit code {result.returncode}:\n{result.stderr}"
        )
    return result.stdout


def collect_python() -> list[Package]:
    output = _run(
        [sys.executable, "-m", "piplicenses", "--format=json", "--from=mixed", "--with-system"]
    )
    return parse_pip_licenses(output)


def collect_npm() -> list[Package]:
    pnpm = shutil.which("pnpm")
    if pnpm is None:
        raise LicenceCheckError("Couldn't find pnpm. Install it, then run pnpm -C ui install.")
    if not (UI_DIR / "node_modules").is_dir():
        raise LicenceCheckError("ui/node_modules is missing. Run pnpm -C ui install first.")
    return parse_pnpm_licenses(_run([pnpm, "-r", "licenses", "list", "--json"], cwd=UI_DIR))


# Checking


def find_problems(
    packages: list[Package], exceptions: list[LicenceException]
) -> tuple[list[Problem], list[LicenceException]]:
    """Return failing packages and exceptions that matched nothing."""
    covered = {
        (e.ecosystem, _normalise_name(e.ecosystem, e.name), e.licence.strip()): e
        for e in exceptions
    }
    used: set[LicenceException] = set()
    problems: list[Problem] = []
    for package in packages:
        verdict = classify(package.licence, font=is_font_package(package.ecosystem, package.name))
        if verdict.status == "allowed":
            continue
        key = (
            package.ecosystem,
            _normalise_name(package.ecosystem, package.name),
            package.licence.strip(),
        )
        exception = covered.get(key)
        if exception is not None:
            used.add(exception)
            continue
        problems.append(Problem(package, verdict))
    unused = [e for e in exceptions if e not in used]
    return problems, unused


def format_problem(problem: Problem) -> str:
    package = problem.package
    licence = package.licence or "(none)"
    if problem.verdict.status == "denied":
        why = "not allowed: " + ", ".join(problem.verdict.families)
    else:
        why = "unknown licence"
    return f"  {package.ecosystem:<6} {package.name} {package.version}: {licence} ({why})"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check dependency licences.")
    parser.add_argument("--exceptions", type=Path, default=DEFAULT_EXCEPTIONS)
    args = parser.parse_args(argv)
    exceptions_path = cast(Path, args.exceptions)

    try:
        exceptions = parse_exceptions(exceptions_path.read_text(encoding="utf-8"))
        packages = collect_python() + collect_npm()
    except (LicenceCheckError, OSError) as error:
        print(f"Licence check couldn't run. {error}", file=sys.stderr)
        return 2

    problems, unused = find_problems(packages, exceptions)
    for exception in unused:
        print(
            f"Note: the exception for {exception.ecosystem} package {exception.name} "
            f"({exception.licence}) matched nothing. Remove it if it's no longer needed."
        )
    if problems:
        print(f"Licence check failed. {len(problems)} package(s) need attention:", file=sys.stderr)
        for problem in problems:
            print(format_problem(problem), file=sys.stderr)
        shown = (
            exceptions_path.relative_to(ROOT)
            if exceptions_path.is_relative_to(ROOT)
            else exceptions_path
        )
        print(
            f"Replace these packages, or add a row with the exact licence and a reason to {shown}.",
            file=sys.stderr,
        )
        return 1

    print(f"Licence check passed: {len(packages)} packages.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
