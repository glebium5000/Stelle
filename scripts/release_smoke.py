"""Smoke-test an installed Stelle: the release workflow runs this on Linux, Windows and macOS.

    python scripts/release_smoke.py <path to the stelle command> <expected version>

Standard library only, so it runs with any Python. It checks `stelle --version`,
`stelle init`, `stelle serve --no-browser`, `GET /api/health`, the built UI, one
import and one query through the API, that the token files are private and the
server listens on 127.0.0.1 only, and `stelle stop`.
"""

import json
import socket
import stat
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

TIMEOUT = 60


def run(stelle: str, *args: str) -> str:
    print("$ stelle", " ".join(args), flush=True)
    result = subprocess.run([stelle, *args], capture_output=True, text=True, timeout=TIMEOUT)
    print(result.stdout + result.stderr, flush=True)
    if result.returncode != 0:
        raise SystemExit(f"stelle {' '.join(args)} exited with {result.returncode}")
    return result.stdout


def call(port: int, token: str, method: str, path: str, body: Any = None) -> tuple[int, Any]:
    data = None if body is None else json.dumps(body).encode("utf-8")
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}",
        data=data,
        method=method,
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            raw = response.read()
            kind = response.headers.get("Content-Type", "")
            return response.status, json.loads(raw) if "json" in kind else raw.decode()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", "replace")


def wait_for(path: Path, server: subprocess.Popen[bytes]) -> dict[str, Any]:
    deadline = time.monotonic() + TIMEOUT
    while time.monotonic() < deadline:
        if server.poll() is not None:
            raise SystemExit(f"stelle serve exited early with {server.returncode}")
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            time.sleep(0.2)
    raise SystemExit(f"{path.name} didn't appear within {TIMEOUT} seconds")


def check_private(path: Path) -> None:
    if sys.platform == "win32":
        listed = subprocess.run(["icacls", str(path)], capture_output=True, text=True, check=True)
        print(listed.stdout, flush=True)
        for group in ("Everyone", "BUILTIN\\Users", "Authenticated Users"):
            if group in listed.stdout:
                raise SystemExit(f"{path.name} is readable by {group}")
        return
    mode = stat.S_IMODE(path.stat().st_mode)
    if mode != 0o600:
        raise SystemExit(f"{path.name} has mode {oct(mode)}, not 0o600")


def check_loopback_only(port: int) -> None:
    """Nothing answers on the machine's other addresses."""
    addresses: set[str] = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            addresses.add(str(info[4][0]))
    except OSError:
        pass
    others = sorted(a for a in addresses if not a.startswith("127."))
    for address in others:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.settimeout(2)
            if sock.connect_ex((address, port)) == 0:
                raise SystemExit(f"The server answers on {address}:{port}, not only 127.0.0.1")
    print(f"Not listening on {others or 'any other address (none found)'}", flush=True)


def main() -> None:
    stelle, expected = sys.argv[1], sys.argv[2]
    out = run(stelle, "--version")
    if out.strip() != f"stelle {expected}":
        raise SystemExit(f"Expected version {expected}, got {out.strip()!r}")

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        ws = Path(tmp) / "smoke"
        run(stelle, "init", str(ws))
        # CI runners have no keychain service, so use environment variables for secrets.
        settings = ws / "stelle.toml"
        settings.write_text(
            settings.read_text(encoding="utf-8").replace('backend = "keyring"', 'backend = "env"'),
            encoding="utf-8",
        )
        (ws / "people.csv").write_text("name,age\nAda,36\nGrace,45\n", encoding="utf-8")

        log = (Path(tmp) / "serve.log").open("wb")
        server = subprocess.Popen(
            [stelle, "serve", "--no-browser", "--workspace", str(ws)],
            stdout=log,
            stderr=subprocess.STDOUT,
        )
        try:
            cli = wait_for(ws / ".stelle" / "cli.json", server)
            port, token = int(cli["port"]), str(cli["cli_token"])
            print(f"Server on port {port}, process {cli['pid']}", flush=True)

            status, body = call(port, token, "GET", "/api/health")
            assert status == 200, (status, body)
            print("health:", body, flush=True)

            status, page = call(port, token, "GET", "/")
            assert status == 200, status
            if "isn't built" in str(page) or '<div id="root"' not in str(page):
                raise SystemExit("The wheel doesn't serve the built UI")

            status, body = call(
                port,
                token,
                "POST",
                "/api/actions/data_import_file",
                {"path": "people.csv", "mode": "import"},
            )
            assert status == 200, (status, body)
            status, body = call(
                port,
                token,
                "POST",
                "/api/actions/data_query",
                {
                    "sql": "SELECT CAST(sum(age) AS INTEGER) AS total FROM people",
                    "wait_seconds": 30,
                },
            )
            assert status == 200, (status, body)
            output = body["output"]
            assert output["status"] == "done", output
            assert output["total_rows"] == 1, output
            assert output["page"]["rows"] == [[81]], output["page"]
            print("query:", output["page"], flush=True)

            for name in ("server.json", "cli.json"):
                check_private(ws / ".stelle" / name)
            check_loopback_only(port)

            run(stelle, "stop", "--workspace", str(ws))
            server.wait(timeout=30)
            if (ws / ".stelle" / "server.json").exists():
                raise SystemExit("server.json is still there after stelle stop")
        finally:
            if server.poll() is None:
                server.kill()
                server.wait()
            log.close()
            print((Path(tmp) / "serve.log").read_text(encoding="utf-8", errors="replace"))
    print("Smoke test passed on", sys.platform, flush=True)


if __name__ == "__main__":
    main()
