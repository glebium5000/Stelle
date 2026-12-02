import json

import pytest
from check_licences import (
    Ecosystem,
    LicenceCheckError,
    LicenceException,
    Package,
    Verdict,
    classify,
    find_problems,
    parse_exceptions,
    parse_pip_licenses,
    parse_pnpm_licenses,
)

HEADER = "| Ecosystem | Package | Licence | Reason |\n| --- | --- | --- | --- |\n"


# Allow-list parsing


def test_empty_table_has_no_exceptions() -> None:
    assert parse_exceptions("# Licence exceptions\n\nSome prose.\n\n" + HEADER) == []


def test_rows_are_parsed() -> None:
    markdown = HEADER + (
        "| npm | caniuse-lite | CC-BY-4.0 | Browser data, build-time only |\n"
        "| Python | Some_Pkg | LGPL-3.0-only | Dynamic linking only |\n"
    )
    assert parse_exceptions(markdown) == [
        LicenceException("npm", "caniuse-lite", "CC-BY-4.0", "Browser data, build-time only"),
        LicenceException("python", "Some_Pkg", "LGPL-3.0-only", "Dynamic linking only"),
    ]


def test_row_without_reason_fails() -> None:
    with pytest.raises(LicenceCheckError, match="reason"):
        parse_exceptions(HEADER + "| npm | foo | GPL-3.0 |  |\n")


def test_unknown_ecosystem_fails() -> None:
    with pytest.raises(LicenceCheckError, match="ecosystem"):
        parse_exceptions(HEADER + "| cargo | foo | GPL-3.0 | because |\n")


def test_missing_table_fails() -> None:
    with pytest.raises(LicenceCheckError, match="no table"):
        parse_exceptions("# Licence exceptions\n")


def test_wrong_columns_fail() -> None:
    with pytest.raises(LicenceCheckError, match="columns"):
        parse_exceptions("| Package | Licence |\n| --- | --- |\n")


# Licence matching


@pytest.mark.parametrize(
    "licence",
    [
        "MIT",
        "MIT License",
        "BSD-3-Clause",
        "BSD License",
        "Apache-2.0",
        "Apache Software License",
        "ISC License (ISCL)",
        "MPL-2.0",
        "PSF-2.0",
        "BlueOak-1.0.0",
        "Unlicense",
        "MIT OR Apache-2.0",
        "Apache-2.0 OR BSD-2-Clause",
        "MIT License; BSD License",
        "(MIT OR GPL-2.0) AND BSD-3-Clause",
        "MIT OR GPL-3.0-only",
    ],
)
def test_allowed(licence: str) -> None:
    assert classify(licence) == Verdict("allowed")


@pytest.mark.parametrize(
    ("licence", "family"),
    [
        ("GPL-3.0-only", "GPL"),
        ("GPL-2.0-or-later", "GPL"),
        ("GNU General Public License v3 (GPLv3)", "GPL"),
        ("LGPL-2.1-only", "LGPL"),
        ("GNU Lesser General Public License v3 (LGPLv3)", "LGPL"),
        ("AGPL-3.0-or-later", "AGPL"),
        ("GNU Affero General Public License v3", "AGPL"),
        ("SSPL-1.0", "SSPL"),
        ("Server Side Public License", "SSPL"),
        ("BUSL-1.1", "BSL"),
        ("Business Source License 1.1", "BSL"),
        ("Apache-2.0 WITH Commons-Clause", "Commons Clause"),
        ("MIT AND GPL-3.0-only", "GPL"),
        ("MIT License; GNU General Public License v2 (GPLv2)", "GPL"),
        ("GPL-2.0-only WITH Classpath-exception-2.0", "GPL"),
    ],
)
def test_denied(licence: str, family: str) -> None:
    assert classify(licence) == Verdict("denied", (family,))


@pytest.mark.parametrize(
    "licence",
    ["", "UNKNOWN", "Unknown", "UNLICENSED", "SEE LICENSE IN LICENSE.md", "BSL-1.0", "MIT AND"],
)
def test_unknown(licence: str) -> None:
    assert classify(licence) == Verdict("unknown")


def test_denied_beats_unknown_in_and() -> None:
    assert classify("Custom AND GPL-3.0-only") == Verdict("denied", ("GPL",))


# Exceptions applied to packages


def test_exception_covers_exact_licence() -> None:
    package = Package("python", "Some_Pkg", "1.0", "LGPL-3.0-only")
    exception = LicenceException("python", "some-pkg", "LGPL-3.0-only", "reason")
    assert find_problems([package], [exception]) == ([], [])


def test_exception_stops_matching_when_licence_changes() -> None:
    package = Package("npm", "foo", "2.0.0", "AGPL-3.0-only")
    exception = LicenceException("npm", "foo", "GPL-3.0-only", "reason")
    problems, unused = find_problems([package], [exception])
    assert [p.package for p in problems] == [package]
    assert unused == [exception]


def test_exception_is_per_ecosystem() -> None:
    package = Package("npm", "foo", "1.0.0", "GPL-3.0-only")
    exception = LicenceException("python", "foo", "GPL-3.0-only", "reason")
    problems, _ = find_problems([package], [exception])
    assert len(problems) == 1


# Tool output parsing


def test_parse_pip_licenses() -> None:
    output = json.dumps([{"Name": "typer", "Version": "0.29.3", "License": "MIT"}])
    assert parse_pip_licenses(output) == [Package("python", "typer", "0.29.3", "MIT")]


def test_parse_pnpm_licenses() -> None:
    output = json.dumps(
        {
            "MIT": [{"name": "react", "versions": ["19.3.1"], "license": "MIT"}],
            "Unknown": [{"name": "mystery", "versions": ["1.0.0", "1.1.0"]}],
        }
    )
    assert parse_pnpm_licenses(output) == [
        Package("npm", "react", "19.3.1", "MIT"),
        Package("npm", "mystery", "1.0.0, 1.1.0", "Unknown"),
    ]


def test_parse_pnpm_licenses_empty() -> None:
    assert parse_pnpm_licenses("") == []


# Fonts


@pytest.mark.parametrize(
    "name", ["@fontsource/ibm-plex-mono", "@fontsource-variable/ibm-plex-sans"]
)
def test_ofl_passes_for_fontsource_packages(name: str) -> None:
    package = Package("npm", name, "5.3.0", "OFL-1.1")
    assert find_problems([package], []) == ([], [])


@pytest.mark.parametrize(
    ("ecosystem", "name"),
    [
        ("npm", "some-font-tool"),
        ("npm", "@fontsourcery/thing"),
        ("npm", "fontsource-like"),
        ("python", "fontsource"),
    ],
)
def test_ofl_fails_outside_fontsource(ecosystem: Ecosystem, name: str) -> None:
    package = Package(ecosystem, name, "1.0.0", "OFL-1.1")
    problems, _ = find_problems([package], [])
    assert [p.package for p in problems] == [package]
    assert problems[0].verdict == Verdict("unknown")


def test_font_scope_only_relaxes_ofl() -> None:
    assert classify("OFL-1.1", font=True) == Verdict("allowed")
    assert classify("OFL-1.1") == Verdict("unknown")
    assert classify("GPL-3.0-only", font=True) == Verdict("denied", ("GPL",))
    assert classify("OFL-1.1 AND MIT", font=True) == Verdict("allowed")
    assert classify("OFL-1.1 AND CC-BY-4.0", font=True) == Verdict("unknown")
