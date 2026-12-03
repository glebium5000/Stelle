"""Exporting a request as curl, and the import, export, import round trip."""

import shutil
import subprocess

import pytest
from hypothesis import given
from hypothesis import strategies as st

from stelle.api.exporters.curl import quote_bash, quote_powershell
from stelle.api.importers.curl import split
from stelle.core.dispatcher import Dispatcher
from stelle.core.workspace import Workspace
from tests.api.conftest import Write
from tests.api.importing import do_import, fixture, load, output


def export(
    dispatcher: Dispatcher, path: str, format: str = "curl", **extra: str
) -> dict[str, object]:
    done = dispatcher.call("api_export_code", {"request": path, "format": format, **extra}, "ui")
    return output(done)


@pytest.mark.parametrize(
    ("word", "quoted"),
    [
        ("https://x.test/a?b=1", "'https://x.test/a?b=1'"),
        ("-H", "-H"),
        ("it's", "'it'\\''s'"),
        ("a b", "'a b'"),
        ("$HOME", "'$HOME'"),
        ("", "''"),
    ],
)
def test_bash_quoting(word: str, quoted: str) -> None:
    assert quote_bash(word) == quoted


@pytest.mark.parametrize(
    ("word", "quoted"),
    [("-H", "-H"), ("it's", "'it''s'"), ("@file", "'@file'"), ("$x `y`", "'$x `y`'")],
)
def test_powershell_quoting(word: str, quoted: str) -> None:
    assert quote_powershell(word) == quoted


@given(st.text(st.characters(exclude_categories=("Cs",), exclude_characters="\x00")))
def test_bash_quoting_reads_back_the_same(word: str) -> None:
    assert split("curl " + quote_bash(word))[0] == ["curl", word]


@pytest.mark.skipif(shutil.which("bash") is None, reason="bash is needed")
@pytest.mark.parametrize("word", ["it's", 'say "hi"', "$(rm -rf /)", "a\nb", "`x` \\ !"])
def test_bash_itself_reads_the_quoting(word: str) -> None:
    done = subprocess.run(
        ["bash", "-c", "printf %s " + quote_bash(word)],
        capture_output=True,
        text=True,
        check=True,
    )
    assert done.stdout == word


def test_variables_are_filled_in_and_secrets_are_not(
    dispatcher: Dispatcher, collection: str, write: Write
) -> None:
    out = export(dispatcher, f"{collection}/secure/whoami", environment="local")
    code = str(out["code"])
    assert code.splitlines()[0].startswith("curl http://127.0.0.1:")
    assert "-H 'Authorization: Bearer {{secret:db_pass}}'" in code
    assert out["uses"] == [{"reference": "{{secret:db_pass}}", "env_var": "STELLE_SECRET_DB_PASS"}]
    echo = str(export(dispatcher, f"{collection}/echo", environment="local")["code"])
    assert "-H 'X-Greeting: hi'" in echo
    assert '{"hello": "world"}' in echo


def test_powershell_uses_curl_exe_and_backticks(dispatcher: Dispatcher, collection: str) -> None:
    code = str(export(dispatcher, f"{collection}/echo", "curl-ps", environment="local")["code"])
    assert code.startswith("curl.exe ")
    assert " `\n  -H 'X-Greeting: hi'" in code


def test_body_files_are_relative_to_the_workspace(
    dispatcher: Dispatcher, collection: str, write: Write, workspace: Workspace
) -> None:
    (workspace.root / "files").mkdir()
    (workspace.root / "files" / "a b.csv").write_text("x,y\n")
    write(
        f"{collection}/upload.yaml",
        """
        method: POST
        url: /echo
        body:
          type: binary
          file: files/a b.csv
          content_type: text/csv
        """,
    )
    out = export(dispatcher, f"{collection}/upload")
    assert "--data-binary '@files/a b.csv'" in str(out["code"])
    assert "File paths are relative to the workspace, so run it from there." in out["notes"]  # type: ignore[operator]


ROUND_TRIP = [
    "curl https://x.test/a",
    "curl -X DELETE 'https://x.test/items/4?force=true' -H 'X-Trace: 1'",
    "curl https://x.test/login -d 'user=ann' -d 'remember=yes'",
    "curl https://x.test/j -H 'Content-Type: application/json' -d '{\"a\": [1, 2]}'",
    "curl https://x.test/t -H 'Content-Type: text/plain' --data-raw \"it's\"",
    "curl -L --max-redirs 2 -k -m 5 --http2 https://x.test/s",
    "curl -u 'ann:pw' https://x.test/me",
    "curl --digest -u 'ann:pw' https://x.test/me",
    "curl -H 'Authorization: Bearer tok' -b 'a=1' https://x.test/me",
    "curl -I https://x.test/h",
    "curl https://x.test/f -F 'note=hello' -F 'doc=@files/a.txt;type=text/plain'",
    "curl https://x.test/b --data-binary @files/a.txt -H 'Content-Type: text/plain'",
]


@pytest.mark.parametrize("command", ROUND_TRIP)
def test_import_export_import_gives_the_same_request(
    command: str, dispatcher: Dispatcher, workspace: Workspace
) -> None:
    (workspace.root / "files").mkdir()
    (workspace.root / "files" / "a.txt").write_text("hello\n")
    first = do_import(dispatcher, {"curl": command, "name": "first"})
    [path] = first["requests"]
    code = str(export(dispatcher, path)["code"])
    second = do_import(dispatcher, {"curl": code, "name": "second"})
    [again] = second["requests"]
    one, two = load(workspace, path + ".yaml"), load(workspace, again + ".yaml")
    del one["id"], two["id"]
    assert one == two


@pytest.mark.parametrize("name", ["curl-bash.sh", "curl-cmd.txt", "curl-urlencode.sh"])
def test_the_curl_fixtures_round_trip(
    name: str, dispatcher: Dispatcher, workspace: Workspace
) -> None:
    (workspace.root / "reports").mkdir()
    (workspace.root / "reports" / "q3.pdf").write_bytes(b"%PDF-1.7\n")
    first = do_import(dispatcher, {"path": fixture(name), "name": "first"})
    [path] = first["requests"]
    code = str(export(dispatcher, path)["code"])
    second = do_import(dispatcher, {"curl": code, "name": "second"})
    one, two = load(workspace, path + ".yaml"), load(workspace, second["requests"][0] + ".yaml")
    del one["id"], two["id"]
    assert one == two
