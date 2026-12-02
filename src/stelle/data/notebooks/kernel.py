"""The server's side of a notebook's Python kernel.

A kernel is a separate Python process running `kernel_child.py`. It is
started the first time a Python cell runs and stopped when the notebook
closes or the server stops. If the server dies, the kernel's stdin closes and
it exits with it.

The process runs as you, with your files and your network. It is not a
sandbox. See docs/architecture/security.md.
"""

import contextlib
import json
import logging
import os
import secrets
import subprocess
import sys
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Any, Literal

from stelle.core.errors import StelleError

log = logging.getLogger(__name__)

CHILD = Path(__file__).with_name("kernel_child.py")
START_TIMEOUT = 30.0
INTERRUPT_GRACE = 3.0
"""Seconds an interrupted cell gets to stop before its kernel is killed."""

# Kept from the kernel: env-backend secrets and the passphrase of the secrets file.
_SECRET_ENV_PREFIXES = ("STELLE_SECRET_", "STELLE_SECRETS_")

RequestHandler = Callable[[str, dict[str, Any]], dict[str, Any]]
"""Answers `stelle.sql` and `stelle.cell` from a cell. Raises `StelleError` to refuse."""


class KernelDied(Exception):
    """The kernel process ended while it was needed."""

    def __init__(self, exit_code: int | None) -> None:
        super().__init__(f"kernel exited with {exit_code}")
        self.exit_code = exit_code


@dataclass
class KernelResult:
    status: Literal["ok", "error", "interrupted"]
    text: str
    truncated: bool
    error_type: str | None = None
    error_message: str | None = None
    traceback: str | None = None
    table_path: Path | None = None
    table_rows: int | None = None


def kernel_env() -> dict[str, str]:
    """The server's environment without the secrets Stelle keeps in it."""
    env = {k: v for k, v in os.environ.items() if not k.startswith(_SECRET_ENV_PREFIXES)}
    env["PYTHONIOENCODING"] = "utf-8"
    env["STELLE_KERNEL"] = "1"
    return env


class Kernel:
    """One kernel process. Not restartable: make a new one after it stops or dies."""

    def __init__(self, cwd: Path, log_path: Path, handler: RequestHandler) -> None:
        self._cwd = cwd
        self._log_path = log_path
        self._handler = handler
        self._process: subprocess.Popen[bytes] | None = None
        self._log: IO[bytes] | None = None
        self._write_lock = threading.Lock()
        self._run_lock = threading.Lock()
        self._ready = threading.Event()
        self._done = threading.Event()
        self._run_id: str | None = None
        self._result: dict[str, Any] | None = None
        self._dead = False
        self.info: dict[str, Any] = {}
        """What the kernel said when it started: its pid and the versions it found."""

    @property
    def alive(self) -> bool:
        return self._process is not None and not self._dead and self._process.poll() is None

    @property
    def pid(self) -> int | None:
        return self._process.pid if self._process is not None else None

    @property
    def busy(self) -> bool:
        return self._run_id is not None

    def start(self) -> None:
        self._log_path.parent.mkdir(parents=True, exist_ok=True)
        self._log = open(self._log_path, "wb")  # noqa: SIM115
        options: dict[str, Any] = {}
        if sys.platform == "win32":
            options["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
        else:
            # Its own session, so Ctrl+C in the server's terminal doesn't reach it.
            options["start_new_session"] = True
        self._process = subprocess.Popen[bytes](
            # -P keeps this folder's modules off the path, so `import cache` in a cell
            # can't pick up Stelle's own files.
            [sys.executable, "-P", "-X", "utf8", "-u", str(CHILD)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=self._log,
            cwd=self._cwd,
            env=kernel_env(),
            **options,
        )
        threading.Thread(target=self._read, name="stelle-kernel", daemon=True).start()
        if not self._ready.wait(START_TIMEOUT) or self._dead:
            self.stop()
            raise StelleError(
                "kernel_failed",
                "The Python kernel didn't start. " + self._log_hint(),
            )

    def run(
        self,
        source: str,
        *,
        label: str,
        table_path: Path,
        cancelled: Callable[[], bool] = lambda: False,
    ) -> KernelResult:
        """Run a cell's code and wait for it. Raises `KernelDied` if the process ends first.

        `cancelled` is asked once the run has been sent, for a cancel that came
        in before there was a run to interrupt.
        """
        with self._run_lock:
            if not self.alive:
                raise KernelDied(self._exit_code())
            run_id = secrets.token_hex(6)
            self._done.clear()
            self._result = None
            self._run_id = run_id
            try:
                self._send(
                    {
                        "type": "run",
                        "run": run_id,
                        "source": source,
                        "label": label,
                        "table_path": str(table_path),
                    }
                )
                if cancelled():
                    self.interrupt()
                self._done.wait()
                result = self._result
            finally:
                self._run_id = None
            if result is None:
                raise KernelDied(self._exit_code())
        error = result.get("error") or {}
        table = result.get("table") or None
        return KernelResult(
            status=result.get("status", "error"),
            text=str(result.get("text") or ""),
            truncated=bool(result.get("truncated")),
            error_type=error.get("type"),
            error_message=error.get("message"),
            traceback=error.get("traceback"),
            table_path=Path(table["path"]) if table else None,
            table_rows=int(table["rows"]) if table else None,
        )

    def interrupt(self, grace: float = INTERRUPT_GRACE) -> None:
        """Stop the running cell. A cell that won't stop within `grace` takes the kernel with it."""
        run_id = self._run_id
        if run_id is None or not self.alive:
            return
        with contextlib.suppress(KernelDied):
            # The kernel is told which run, so a late interrupt can't stop the next cell.
            self._send({"type": "interrupt", "run": run_id})

        def enforce() -> None:
            if not self._done.wait(grace) and self._run_id == run_id:
                log.warning(
                    "kernel %s ignored an interrupt for %.0f s; killing it", self.pid, grace
                )
                self.kill()

        threading.Thread(target=enforce, name="stelle-kernel-interrupt", daemon=True).start()

    def kill(self) -> None:
        process = self._process
        if process is not None and process.poll() is None:
            with contextlib.suppress(OSError):
                process.kill()

    def stop(self) -> None:
        """End the process: ask first, then insist."""
        process = self._process
        if process is None:
            return
        if process.poll() is None:
            with contextlib.suppress(KernelDied):
                self._send({"type": "shutdown"})
            with contextlib.suppress(OSError):
                if process.stdin is not None:
                    process.stdin.close()
            try:
                process.wait(2)
            except subprocess.TimeoutExpired:
                self.kill()
                with contextlib.suppress(subprocess.TimeoutExpired):
                    process.wait(5)
        self._dead = True
        self._done.set()
        for stream in (process.stdin, process.stdout, self._log):
            if stream is not None:
                with contextlib.suppress(OSError):
                    stream.close()
        self._log = None

    def log_tail(self, limit: int = 600) -> str:
        """The last of what the process wrote to stderr, for the message when it dies."""
        try:
            data = self._log_path.read_bytes()
        except OSError:
            return ""
        return data[-limit:].decode("utf-8", errors="replace").strip()

    def _log_hint(self) -> str:
        tail = self.log_tail()
        return f"Its last output was: {tail}" if tail else "It wrote no error output."

    def _exit_code(self) -> int | None:
        process = self._process
        if process is None:
            return None
        try:
            return process.wait(1)
        except subprocess.TimeoutExpired:
            return None

    def _send(self, message: dict[str, Any]) -> None:
        process = self._process
        if process is None or process.stdin is None:
            raise KernelDied(None)
        data = json.dumps(message).encode("utf-8") + b"\n"
        try:
            with self._write_lock:
                process.stdin.write(data)
                process.stdin.flush()
        except (OSError, ValueError):
            raise KernelDied(self._exit_code()) from None

    def _read(self) -> None:
        process = self._process
        assert process is not None and process.stdout is not None
        try:
            for raw in process.stdout:
                line = raw.strip()
                if not line:
                    continue
                try:
                    message = json.loads(line)
                except ValueError:
                    continue
                kind = message.get("type")
                if kind == "ready":
                    self.info = message
                    self._ready.set()
                elif kind == "request":
                    threading.Thread(
                        target=self._serve,
                        args=(message,),
                        name="stelle-kernel-request",
                        daemon=True,
                    ).start()
                elif kind == "done" and message.get("run") == self._run_id:
                    self._result = message
                    self._done.set()
        except (OSError, ValueError):
            pass
        finally:
            self._dead = True
            self._ready.set()
            self._done.set()

    def _serve(self, message: dict[str, Any]) -> None:
        reply: dict[str, Any] = {"type": "reply", "id": message.get("id")}
        try:
            args = {k: v for k, v in message.items() if k not in ("type", "id", "call")}
            reply.update(self._handler(str(message.get("call")), args))
            reply["ok"] = True
        except StelleError as exc:
            reply.update(ok=False, error={"code": exc.code, "message": exc.message})
        except Exception as exc:
            log.exception("a kernel request failed")
            reply.update(
                ok=False,
                error={
                    "code": "internal_error",
                    "message": f"Stelle couldn't answer this ({type(exc).__name__}).",
                },
            )
        with contextlib.suppress(KernelDied):
            self._send(reply)
