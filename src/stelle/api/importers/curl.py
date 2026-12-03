"""A curl command as a request.

Takes one command as a browser's dev tools or an API's docs give it, in bash quoting
or Windows cmd quoting, and turns it into one request. Options curl has but Stelle
doesn't use are listed in the report.

Quoting rules:

- bash: words split on spaces and tabs; `'...'` is literal; `"..."` keeps a backslash
  only before `$`, `` ` ``, `"`, `\\` and a line break; `$'...'` takes C escapes; a
  backslash at the end of a line joins the lines. Reading stops at an unquoted `|`,
  `;`, `&&` or `>`, and what follows is reported.
- cmd: used when the command has `^"`, ends a line with `^`, or starts `curl.exe`. A
  caret escapes the next character outside double quotes, `^` at the end of a line
  joins the lines and `^` followed by two line breaks is a line break, as Chrome writes
  it. Words are then split the way Windows programs split their command line:
  quotes group, and backslashes count only before a quote.
"""

import base64
import binascii
import re
from dataclasses import dataclass, field
from urllib.parse import quote, unquote_plus

from stelle.api.importers.draft import Draft, DraftRequest
from stelle.api.importers.loading import failed
from stelle.api.models import (
    NO_BODY,
    Auth,
    BasicAuth,
    BearerAuth,
    BinaryBody,
    Body,
    DigestAuth,
    FormBody,
    JsonBody,
    MultipartBody,
    NoAuth,
    Part,
    RequestDef,
    RequestSettings,
    Row,
    TextBody,
)
from stelle.core.errors import StelleError

MAX_COMMAND = 1024**2
LABEL = "The curl command"

# Options that take a value, by every name curl knows them by.
_WITH_VALUE = {
    "-X": "request", "--request": "request",
    "-H": "header", "--header": "header",
    "-d": "data", "--data": "data", "--data-ascii": "data",
    "--data-raw": "data-raw", "--data-binary": "data-binary",
    "--data-urlencode": "data-urlencode", "--json": "json",
    "-F": "form", "--form": "form", "--form-string": "form-string",
    "-u": "user", "--user": "user",
    "-b": "cookie", "--cookie": "cookie",
    "-A": "user-agent", "--user-agent": "user-agent",
    "-e": "referer", "--referer": "referer",
    "-m": "max-time", "--max-time": "max-time",
    "--max-redirs": "max-redirs", "--url": "url",
    "--oauth2-bearer": "oauth2-bearer",
    # Known, take a value, and change nothing about the request Stelle keeps.
    "-o": "ignore", "--output": "ignore", "-w": "ignore", "--write-out": "ignore",
    "--connect-timeout": "ignore", "--retry": "ignore", "--retry-delay": "ignore",
    "--retry-max-time": "ignore", "-D": "ignore", "--dump-header": "ignore",
    "-c": "ignore", "--cookie-jar": "ignore", "-r": "ignore", "--range": "ignore",
    "-x": "unsupported", "--proxy": "unsupported", "-E": "unsupported",
    "--cert": "unsupported", "--key": "unsupported", "--cacert": "unsupported",
    "-T": "unsupported", "--upload-file": "unsupported", "--resolve": "unsupported",
    "--aws-sigv4": "unsupported", "-K": "unsupported", "--config": "unsupported",
}  # fmt: skip

_FLAGS = {
    "-L": "location", "--location": "location", "--location-trusted": "location",
    "-k": "insecure", "--insecure": "insecure",
    "-G": "get", "--get": "get",
    "-I": "head", "--head": "head",
    "--compressed": "ignore", "--http2": "http2", "--http2-prior-knowledge": "http2",
    "--digest": "digest", "--basic": "ignore",
    "-s": "ignore", "--silent": "ignore", "-S": "ignore", "--show-error": "ignore",
    "-v": "ignore", "--verbose": "ignore", "-i": "ignore", "--include": "ignore",
    "-f": "ignore", "--fail": "ignore", "--fail-with-body": "ignore",
    "-g": "ignore", "--globoff": "ignore", "--no-progress-meter": "ignore",
    "-#": "ignore", "--progress-bar": "ignore", "-N": "ignore", "--no-buffer": "ignore",
    "--http1.1": "ignore", "-0": "ignore", "--http1.0": "ignore", "--tr-encoding": "ignore",
    "--path-as-is": "ignore", "-n": "unsupported", "--netrc": "unsupported",
    "--ntlm": "unsupported", "--negotiate": "unsupported", "--anyauth": "unsupported",
}  # fmt: skip

_STOP_WORDS = frozenset({"|", "||", "&&", ";", ">", ">>", "2>", "&", "<"})


@dataclass
class _Data:
    kind: str
    text: str = ""
    file: str | None = None


@dataclass
class _Parsed:
    method: str | None = None
    urls: list[str] = field(default_factory=list[str])
    headers: list[tuple[str, str]] = field(default_factory=list[tuple[str, str]])
    data: list[_Data] = field(default_factory=list[_Data])
    form: list[Part] = field(default_factory=list[Part])
    user: str | None = None
    bearer: str | None = None
    digest: bool = False
    follow: bool = False
    insecure: bool = False
    get: bool = False
    head: bool = False
    http2: bool = False
    json: bool = False
    max_time: float | None = None
    max_redirs: int | None = None


# Splitting the command into words


def split(command: str) -> tuple[list[str], str | None]:
    """The command's words, and what was left after an operator such as `|`, if anything."""
    if len(command) > MAX_COMMAND:
        raise failed(LABEL, "it's over 1 MB")
    text = command.strip()
    if _is_cmd(text):
        return _split_windows(_strip_carets(text)), None
    return _split_bash(text)


def _is_cmd(text: str) -> bool:
    first = text.split(None, 1)[0].lower() if text else ""
    return '^"' in text or bool(re.search(r"\^\r?\n", text)) or first.endswith("curl.exe")


def _split_bash(text: str) -> tuple[list[str], str | None]:
    words: list[str] = []
    word: list[str] = []
    started = False
    i = 0
    n = len(text)

    def end_word() -> None:
        nonlocal started
        if started:
            words.append("".join(word))
        word.clear()
        started = False

    while i < n:
        c = text[i]
        if c in " \t\r\n":
            end_word()
            i += 1
        elif c == "\\":
            if i + 1 < n and text[i + 1] == "\n":
                i += 2
            elif text[i + 1 : i + 3] == "\r\n":
                i += 3
            elif i + 1 < n:
                word.append(text[i + 1])
                started = True
                i += 2
            else:
                i += 1
        elif c == "'":
            close = text.find("'", i + 1)
            if close < 0:
                raise failed(LABEL, f"the quote at character {i + 1} isn't closed")
            word.append(text[i + 1 : close])
            started = True
            i = close + 1
        elif c == "$" and i + 1 < n and text[i + 1] == "'":
            value, i = _ansi_c(text, i + 2)
            word.append(value)
            started = True
        elif c == '"':
            j = i + 1
            while True:
                if j >= n:
                    raise failed(LABEL, f"the quote at character {i + 1} isn't closed")
                d = text[j]
                if d == '"':
                    break
                if d == "\\" and j + 1 < n and text[j + 1] in '$`"\\\n':
                    if text[j + 1] != "\n":
                        word.append(text[j + 1])
                    j += 2
                    continue
                word.append(d)
                j += 1
            started = True
            i = j + 1
        elif not started and c == "#":
            newline = text.find("\n", i)
            i = n if newline < 0 else newline
        elif c in "|;&<>":
            end_word()
            j = i
            while j < n and text[j] in "|;&<>":
                j += 1
            operator = text[i:j]
            if operator in _STOP_WORDS or operator.startswith((">", "|", "&", ";", "<")):
                rest = text[i:].strip()
                return words, rest
            i = j
        else:
            word.append(c)
            started = True
            i += 1
    end_word()
    return words, None


_C_ESCAPES = {
    "n": "\n", "t": "\t", "r": "\r", "a": "\a", "b": "\b", "f": "\f", "v": "\v",
    "e": "\x1b", "E": "\x1b", "\\": "\\", "'": "'", '"': '"', "?": "?",
}  # fmt: skip


def _ansi_c(text: str, i: int) -> tuple[str, int]:
    out: list[str] = []
    n = len(text)
    while True:
        if i >= n:
            raise failed(LABEL, "a $'...' quote isn't closed")
        c = text[i]
        if c == "'":
            return "".join(out), i + 1
        if c != "\\" or i + 1 >= n:
            out.append(c)
            i += 1
            continue
        e = text[i + 1]
        if e in _C_ESCAPES:
            out.append(_C_ESCAPES[e])
            i += 2
        elif e in "xuU":
            width = {"x": 2, "u": 4, "U": 8}[e]
            digits = re.match(rf"[0-9A-Fa-f]{{1,{width}}}", text[i + 2 : i + 2 + width])
            if not digits:
                out.append("\\" + e)
                i += 2
                continue
            code = int(digits.group(0), 16)
            out.append(chr(code) if code <= 0x10FFFF else "�")
            i += 2 + len(digits.group(0))
        elif e in "01234567":
            digits = re.match(r"[0-7]{1,3}", text[i + 1 : i + 4])
            assert digits
            out.append(chr(int(digits.group(0), 8)))
            i += 1 + len(digits.group(0))
        else:
            out.append("\\" + e)
            i += 2


def _strip_carets(text: str) -> str:
    """cmd's own layer: carets out, line joins done. Quotes stay for the next step."""
    out: list[str] = []
    quoted = False
    i = 0
    n = len(text)
    while i < n:
        c = text[i]
        if c == '"':
            quoted = not quoted
            out.append(c)
            i += 1
        elif c == "^" and not quoted:
            rest = text[i + 1 :]
            two_breaks = re.match(r"\r?\n\r?\n", rest)
            one_break = re.match(r"\r?\n", rest)
            if two_breaks:
                out.append("\n")
                i += 1 + two_breaks.end()
            elif one_break:
                i += 1 + one_break.end()
            elif rest:
                out.append(rest[0])
                i += 2
            else:
                i += 1
        else:
            out.append(c)
            i += 1
    return "".join(out)


def _split_windows(text: str) -> list[str]:
    words: list[str] = []
    word: list[str] = []
    started = False
    quoted = False
    i = 0
    n = len(text)
    while i < n:
        c = text[i]
        if c == "\\":
            j = i
            while j < n and text[j] == "\\":
                j += 1
            count = j - i
            if j < n and text[j] == '"':
                word.append("\\" * (count // 2))
                if count % 2:
                    word.append('"')
                    i = j + 1
                else:
                    i = j
            else:
                word.append("\\" * count)
                i = j
            started = True
        elif c == '"':
            if quoted and i + 1 < n and text[i + 1] == '"':
                word.append('"')
                i += 2
                continue
            quoted = not quoted
            started = True
            i += 1
        elif c in " \t\r\n" and not quoted:
            if started:
                words.append("".join(word))
            word = []
            started = False
            i += 1
        else:
            word.append(c)
            started = True
            i += 1
    if quoted:
        raise failed(LABEL, "a double quote isn't closed")
    if started:
        words.append("".join(word))
    return words


# Reading the options


def _parse(words: list[str], draft: Draft) -> _Parsed:
    if not words or words[0].replace("\\", "/").rsplit("/", 1)[-1].lower() not in (
        "curl",
        "curl.exe",
    ):
        raise failed(LABEL, "it doesn't start with curl")
    out = _Parsed()
    i = 1
    only_urls = False
    while i < len(words):
        word = words[i]
        i += 1
        if only_urls or not word.startswith("-") or word == "-":
            out.urls.append(word)
            continue
        if word == "--":
            only_urls = True
            continue
        options: list[tuple[str, str | None]] = []
        if word.startswith("--"):
            if word in _WITH_VALUE:
                if i >= len(words):
                    raise failed(LABEL, f"{word} needs a value after it")
                options.append((word, words[i]))
                i += 1
            else:
                options.append((word, None))
        else:
            # Short options can be bunched: -sSL, -XPOST, -HAccept:x.
            j = 1
            while j < len(word):
                letter = f"-{word[j]}"
                if letter in _WITH_VALUE:
                    value = word[j + 1 :]
                    if not value:
                        if i >= len(words):
                            raise failed(LABEL, f"{letter} needs a value after it")
                        value = words[i]
                        i += 1
                    options.append((letter, value))
                    break
                options.append((letter, None))
                j += 1
        for name, value in options:
            if value is None and name not in _FLAGS:
                # Unknown: a following word that isn't an option and doesn't look like
                # the address is taken as its value.
                taken = None
                if (
                    i < len(words)
                    and not words[i].startswith("-")
                    and (out.urls or not re.match(r"^[A-Za-z][A-Za-z0-9+.-]*://", words[i]))
                ):
                    taken = words[i]
                    i += 1
                draft.skip(
                    "the command",
                    f"the option {_option_name(name)}"
                    + (" and the value after it" if taken else ""),
                    "Stelle doesn't know it",
                )
                continue
            _apply(out, name, value, draft)
    return out


def _apply(out: _Parsed, name: str, value: str | None, draft: Draft) -> None:
    kind = _WITH_VALUE.get(name) or _FLAGS[name]
    match kind:
        case "request":
            assert value is not None
            out.method = value
        case "header":
            assert value is not None
            _header(out, value, draft)
        case "data" | "data-raw" | "data-binary" | "data-urlencode" | "json":
            assert value is not None
            _data(out, kind, value, draft)
        case "form" | "form-string":
            assert value is not None
            _form(out, value, literal=kind == "form-string", draft=draft)
        case "user":
            out.user = value
        case "oauth2-bearer":
            out.bearer = value
        case "cookie":
            assert value is not None
            if "=" in value:
                out.headers.append(("Cookie", value))
            else:
                draft.skip("the command", f"{name} with a file", "Stelle doesn't read cookie files")
        case "user-agent":
            out.headers.append(("User-Agent", value or ""))
        case "referer":
            out.headers.append(("Referer", (value or "").removesuffix(";auto")))
        case "max-time":
            out.max_time = _number(name, value, draft)
        case "max-redirs":
            number = _number(name, value, draft)
            if number is not None:
                out.max_redirs = max(0, min(50, int(number)))
        case "url":
            out.urls.append(value or "")
        case "location":
            out.follow = True
        case "insecure":
            out.insecure = True
        case "get":
            out.get = True
        case "head":
            out.head = True
        case "http2":
            out.http2 = True
        case "digest":
            out.digest = True
        case "unsupported":
            draft.skip("the command", f"the option {name}", "Stelle doesn't support it yet")
        case _:
            pass


def _number(name: str, value: str | None, draft: Draft) -> float | None:
    try:
        number = float(value or "")
    except ValueError:
        draft.skip("the command", f"the option {name}", "its value isn't a number")
        return None
    return number if number > 0 else None


def _header(out: _Parsed, value: str, draft: Draft) -> None:
    if value.startswith("@"):
        draft.skip("the command", "headers read from a file", "Stelle doesn't read header files")
        return
    name, colon, rest = value.partition(":")
    name = name.strip()
    if not colon:
        if name.endswith(";"):
            out.headers.append((name[:-1].strip(), ""))
        else:
            draft.skip("the command", "a header with no colon", "curl would ignore it too")
        return
    rest = rest.strip()
    if not rest:
        draft.skip(
            "the command",
            f"the empty header {name}",
            "in curl it only removes a header curl adds itself",
        )
        return
    out.headers.append((name, rest))


def _data(out: _Parsed, kind: str, value: str, draft: Draft) -> None:
    if kind == "json":
        out.json = True
        kind = "data-binary"
    if kind == "data-raw":
        out.data.append(_Data("text", value))
    elif kind in ("data", "data-binary"):
        if value.startswith("@"):
            if kind == "data":
                draft.skip(
                    "the command",
                    "-d @file",
                    "curl drops the file's line breaks; Stelle sends the file as it is",
                )
            out.data.append(_Data("file", file=value[1:]))
        else:
            out.data.append(_Data("text", value))
    else:  # data-urlencode
        name, eq, content = value.partition("=")
        if eq and "@" not in name:
            out.data.append(_Data("text", (f"{name}=" if name else "") + quote(content, safe="")))
        elif "@" in value.split("=", 1)[0]:
            draft.skip("the command", "--data-urlencode from a file", "Stelle doesn't read it")
        else:
            out.data.append(_Data("text", quote(value, safe="")))


def _option_name(word: str) -> str:
    """An option as the note names it: never what follows an `=`, which can be a value."""
    return re.sub(r"[^A-Za-z0-9-]", "", word.split("=", 1)[0])[:40]


def _form(out: _Parsed, value: str, *, literal: bool, draft: Draft) -> None:
    name, eq, rest = value.partition("=")
    if not eq:
        draft.skip("the command", "a form part with no =", "curl would refuse it")
        return
    if literal or not rest.startswith(("@", "<")):
        if not literal:
            rest = rest.split(";type=", 1)[0]
        out.form.append(Part(name=name, value=rest))
        return
    path, *options = _form_options(rest[1:])
    part = Part(name=name, file=path)
    for option in options:
        key, _, option_value = option.partition("=")
        key = key.strip().lower()
        option_value = option_value.strip().strip('"')
        if key == "type":
            part.content_type = option_value
        elif key == "filename":
            part.filename = option_value
    if rest.startswith("<"):
        draft.skip(
            "the command",
            f"the form part {name} read with <",
            "it's sent as a file with its name, not as a plain field",
        )
    out.form.append(part)


def _form_options(text: str) -> list[str]:
    """`path;type=x;filename=y`, where a quoted path may hold a semicolon."""
    if text.startswith('"'):
        close = text.find('"', 1)
        if close > 0:
            rest = text[close + 1 :]
            return [text[1:close], *[p for p in rest.split(";") if p]]
    return text.split(";")


# Building the request


def parse_command(command: str, draft: Draft) -> RequestDef:
    """The command as a request. Things left out go in the draft's report."""
    words, rest = split(command)
    if rest:
        draft.skip(
            "the command",
            "everything after an |, ; or > in the command",
            "only the curl part is read",
        )
    parsed = _parse(words, draft)
    if not parsed.urls:
        raise failed(LABEL, "it has no address")
    if len(parsed.urls) > 1:
        # Not quoted: an address can hold a key.
        extra = len(parsed.urls) - 1
        draft.skip(
            "the command",
            f"{extra} more address{'es' if extra > 1 else ''} after the first",
            "a request has one address",
        )
    url = parsed.urls[0]
    if not re.match(r"^[A-Za-z][A-Za-z0-9+.-]*://", url):
        url = "http://" + url
    url = url.split("#", 1)[0]

    headers = [Row(name=n, value=v) for n, v in parsed.headers]
    content_type = next(
        (h.value for h in reversed(headers) if h.name.lower() == "content-type"), None
    )
    if parsed.json:
        for name, header_value in (
            ("Content-Type", "application/json"),
            ("Accept", "application/json"),
        ):
            if not any(h.name.lower() == name.lower() for h in headers):
                headers.append(Row(name=name, value=header_value))
        content_type = content_type or "application/json"

    body: Body = NO_BODY
    query_text = ""
    if parsed.form:
        if parsed.data:
            draft.skip("the command", "the -d data", "curl can't send it with -F parts either")
        body = MultipartBody(type="multipart", parts=parsed.form)
        headers = [h for h in headers if h.name.lower() != "content-type"]
    elif parsed.data:
        texts = [d for d in parsed.data if d.kind == "text"]
        files = [d for d in parsed.data if d.kind == "file"]
        if parsed.get:
            query_text = "&".join(d.text for d in texts)
            if files:
                draft.skip("the command", "data from a file with -G", "it can't go in the address")
        elif files and not texts and len(files) == 1:
            body = BinaryBody(
                type="binary",
                file=files[0].file or "",
                content_type=content_type or "application/x-www-form-urlencoded",
            )
            headers = _without_content_type(headers)
        else:
            if files:
                draft.skip(
                    "the command",
                    "data from a file mixed with other data",
                    "Stelle sends one or the other",
                )
            body, headers = _text_body("&".join(d.text for d in texts), content_type, headers)

    url, query = _split_query(url, query_text)

    method = (parsed.method or "").upper()
    if not method:
        if parsed.head:
            method = "HEAD"
        elif body.type != "none":
            method = "POST"
        else:
            method = "GET"

    auth, headers = _auth(parsed, headers)
    settings = RequestSettings(
        follow_redirects=None if parsed.follow else False,
        max_redirects=parsed.max_redirs,
        verify_tls=False if parsed.insecure else None,
        http2=True if parsed.http2 else None,
        timeout_seconds=parsed.max_time,
    )
    return RequestDef(
        method=method,
        url=url,
        query=query,
        headers=headers,
        body=body,
        auth=auth,
        settings=settings,
    )


def _without_content_type(headers: list[Row]) -> list[Row]:
    return [h for h in headers if h.name.lower() != "content-type"]


def _text_body(text: str, content_type: str | None, headers: list[Row]) -> tuple[Body, list[Row]]:
    lowered = (content_type or "").lower()
    if content_type is not None and "json" in lowered:
        if lowered.strip() == "application/json":
            headers = _without_content_type(headers)
        return JsonBody(type="json", content=text), headers
    if content_type is None or lowered.strip() == "application/x-www-form-urlencoded":
        pieces = text.split("&") if text else []
        if pieces and all("=" in p for p in pieces):
            fields = [
                Row(name=unquote_plus(n), value=unquote_plus(v))
                for n, _, v in (p.partition("=") for p in pieces)
            ]
            return FormBody(type="form", fields=fields), _without_content_type(headers)
    return (
        TextBody(
            type="text",
            content=text,
            content_type=content_type or "application/x-www-form-urlencoded",
        ),
        _without_content_type(headers),
    )


def _split_query(url: str, extra: str) -> tuple[str, list[Row]]:
    base, question, query = url.partition("?")
    text = "&".join(p for p in (query if question else "", extra) if p)
    rows: list[Row] = []
    for piece in text.split("&"):
        if not piece:
            continue
        name, _, value = piece.partition("=")
        rows.append(Row(name=unquote_plus(name), value=unquote_plus(value)))
    return base, rows


def _auth(parsed: _Parsed, headers: list[Row]) -> tuple[Auth, list[Row]]:
    """The command's credentials as auth: a request typed as a command has no other."""
    auth: Auth = NoAuth(type="none")
    if parsed.user is not None:
        user, _, password = parsed.user.partition(":")
        if parsed.digest:
            auth = DigestAuth(type="digest", username=user, password=password)
        else:
            auth = BasicAuth(type="basic", username=user, password=password)
        return auth, headers
    if parsed.bearer is not None:
        return BearerAuth(type="bearer", token=parsed.bearer), headers
    authorization = [h for h in headers if h.name.lower() == "authorization"]
    if len(authorization) == 1:
        value = authorization[0].value
        scheme, _, credential = value.partition(" ")
        credential = credential.strip()
        if scheme.lower() == "bearer" and credential and " " not in credential:
            headers = [h for h in headers if h is not authorization[0]]
            return BearerAuth(type="bearer", token=credential), headers
        if scheme.lower() == "basic" and credential:
            try:
                decoded = base64.b64decode(credential, validate=True).decode("utf-8")
            except (binascii.Error, UnicodeDecodeError, ValueError):
                decoded = ""
            user, colon, password = decoded.partition(":")
            if colon and decoded.isprintable():
                headers = [h for h in headers if h is not authorization[0]]
                return BasicAuth(type="basic", username=user, password=password), headers
    return auth, headers


def request_name(request: RequestDef) -> str:
    path = re.sub(r"^[A-Za-z][A-Za-z0-9+.-]*://[^/]*", "", request.url) or "/"
    return f"{request.method} {path}"[:100]


def import_curl(command: str, name: str | None) -> Draft:
    draft = Draft(format="curl", name=name or "")
    try:
        request = parse_command(command, draft)
    except StelleError:
        raise
    except Exception:  # a parser bug mustn't quote the command back in a traceback
        raise failed(LABEL, "it couldn't be read") from None
    title = request_name(request)
    if not draft.name:
        match = re.match(r"^[A-Za-z][A-Za-z0-9+.-]*://([^/:?#]+)", request.url)
        draft.name = match.group(1) if match else "curl"
    draft.children.append(DraftRequest(name=title, request=request))
    return draft
