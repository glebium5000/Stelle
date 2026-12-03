"""A request as a curl command, quoted for bash or for PowerShell.

bash: every word in single quotes, a single quote inside written as `'\\''`. Words
that are only letters, digits and `-_./:=@,` stay bare.

PowerShell: the program is `curl.exe`, so PowerShell's own `curl` alias doesn't take
it. Every word in single quotes, a single quote inside doubled, and lines joined with
a backtick. PowerShell 7.3 and later pass double quotes inside an argument through to
curl; Windows PowerShell 5.1 drops them, so a JSON body needs PowerShell 7.3.

Secrets are written as `{{secret:name}}`. Put each value in before running it.
"""

import re
from typing import Literal

from stelle.api.exporters.wire import Wire, from_definition, masked
from stelle.api.models import RequestDef

Shell = Literal["bash", "powershell"]
_BARE = re.compile(r"^[A-Za-z0-9_./:=@,+-]+\Z")


def quote_bash(word: str) -> str:
    if _BARE.match(word):
        return word
    return "'" + word.replace("'", "'\\''") + "'"


def quote_powershell(word: str) -> str:
    if _BARE.match(word) and not word.startswith("@"):
        return word
    return "'" + word.replace("'", "''") + "'"


def words(wire: Wire) -> list[list[str]]:
    """The command as lines of words, before quoting."""
    url = masked(wire.url)
    lines: list[list[str]] = []
    method = wire.method
    has_body = wire.body != "none"
    first = ["curl"]
    if method == "HEAD" and not has_body:
        first.append("--head")
    elif not ((method == "GET" and not has_body) or (method == "POST" and has_body)):
        first += ["-X", method]
    if re.search(r"[\[\]{}]", url):
        first.append("--globoff")
    first.append(url)
    lines.append(first)
    for name, item in wire.headers:
        header_value = masked(item)
        lines.append(
            ["-H", f"{masked(name)}: {header_value}" if header_value else f"{masked(name)};"]
        )
    if wire.basic is not None:
        lines.append(["-u", f"{masked(wire.basic[0])}:{masked(wire.basic[1])}"])
    if wire.digest is not None:
        lines.append(["--digest", "-u", f"{masked(wire.digest[0])}:{masked(wire.digest[1])}"])
    if wire.body == "text":
        lines.append(["--data-raw", masked(wire.text)])
    elif wire.body == "form":
        text = "&".join(f"{masked(n)}={masked(v)}" for n, v in wire.form)
        lines.append(["--data-raw", text])
    elif wire.body == "file" and wire.file is not None:
        lines.append(["--data-binary", f"@{wire.file}"])
    elif wire.body == "multipart":
        for part in wire.parts:
            name = masked(part.name)
            if part.file is not None:
                spec = (
                    f'{name}=@"{part.file}"'
                    if re.search(r'[;,"]', part.file)
                    else (f"{name}=@{part.file}")
                )
                if part.filename is not None:
                    spec += f";filename={masked(part.filename)}"
                if part.content_type is not None:
                    spec += f";type={masked(part.content_type)}"
                lines.append(["-F", spec])
            else:
                lines.append(["--form-string", f"{name}={masked(part.value)}"])
    settings = wire.settings
    if settings.follow_redirects:
        if settings.max_redirects != 10:
            lines.append(["-L", "--max-redirs", str(settings.max_redirects)])
        else:
            lines.append(["-L"])
    if not settings.verify_tls:
        lines.append(["-k"])
    if settings.http2:
        lines.append(["--http2"])
    if settings.timeout_seconds != 30:
        seconds = settings.timeout_seconds
        lines.append(["-m", str(int(seconds) if seconds.is_integer() else seconds)])
    return lines


def render(wire: Wire, shell: Shell = "bash") -> str:
    lines = words(wire)
    if shell == "powershell":
        lines[0][0] = "curl.exe"
        quoted = [" ".join(quote_powershell(w) for w in line) for line in lines]
        return " `\n  ".join(quoted) + "\n"
    quoted = [" ".join(quote_bash(w) for w in line) for line in lines]
    return " \\\n  ".join(quoted) + "\n"


def render_definition(request: RequestDef) -> str:
    """A request as written, as a bash curl command, without filling in variables."""
    return render(from_definition(request))
