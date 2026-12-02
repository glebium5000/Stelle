"""A small runner for long operations.

A job has an id, a status, an elapsed time and a cancel. The function a job
runs gets a `JobHandle`: it registers what cancelling should do (for example
DuckDB's `interrupt`) and checks `cancelled` between steps.
"""

import logging
import secrets
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from stelle.core.errors import ErrorInfo, StelleError

log = logging.getLogger(__name__)


class JobStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"
    CANCELLED = "cancelled"


FINISHED = frozenset({JobStatus.DONE, JobStatus.FAILED, JobStatus.CANCELLED})


class JobCancelled(Exception):
    """Raised inside a job when it notices it was cancelled."""


@dataclass
class Job:
    id: str
    kind: str
    status: JobStatus = JobStatus.QUEUED
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    started: float | None = None
    finished: float | None = None
    result: Any = None
    error: ErrorInfo | None = None
    _done: threading.Event = field(default_factory=threading.Event, repr=False)

    @property
    def elapsed(self) -> float:
        """Seconds the job has run, or ran. Zero while queued."""
        if self.started is None:
            return 0.0
        end = self.finished if self.finished is not None else time.monotonic()
        return end - self.started

    @property
    def is_finished(self) -> bool:
        return self.status in FINISHED


class JobHandle:
    """What a running job uses to cooperate with cancel."""

    def __init__(self, job: Job) -> None:
        self.job = job
        self._lock = threading.Lock()
        self._callbacks: list[Callable[[], None]] = []
        self._cancelled = False

    @property
    def id(self) -> str:
        return self.job.id

    @property
    def cancelled(self) -> bool:
        return self._cancelled

    def on_cancel(self, callback: Callable[[], None]) -> None:
        """Call `callback` when the job is cancelled. Runs at once if it already was."""
        with self._lock:
            if not self._cancelled:
                self._callbacks.append(callback)
                return
        callback()

    def check(self) -> None:
        """Raise `JobCancelled` if the job was cancelled."""
        if self._cancelled:
            raise JobCancelled

    def _cancel(self) -> None:
        with self._lock:
            if self._cancelled:
                return
            self._cancelled = True
            callbacks = list(self._callbacks)
        for callback in callbacks:
            try:
                callback()
            except Exception:
                log.exception("cancel callback for job %s failed", self.job.id)


class JobRunner:
    """Runs jobs on a thread pool and remembers the most recent `keep` of them."""

    def __init__(self, max_workers: int = 4, keep: int = 200) -> None:
        self._pool = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="stelle-job")
        self._lock = threading.Lock()
        self._jobs: OrderedDict[str, tuple[Job, JobHandle]] = OrderedDict()
        self._keep = keep

    def submit(self, kind: str, func: Callable[[JobHandle], Any]) -> Job:
        job = Job(id=f"job_{secrets.token_hex(6)}", kind=kind)
        handle = JobHandle(job)
        with self._lock:
            self._jobs[job.id] = (job, handle)
            self._forget_old()
        self._pool.submit(self._run, job, handle, func)
        return job

    def get(self, job_id: str) -> Job:
        with self._lock:
            entry = self._jobs.get(job_id)
        if entry is None:
            raise StelleError(
                "job_not_found",
                f"There's no job {job_id!r}. Jobs are kept until the server restarts; "
                "run the operation again.",
            )
        return entry[0]

    def wait(self, job_id: str, timeout: float | None = None) -> Job:
        """Wait up to `timeout` seconds for the job to finish and return it either way."""
        job = self.get(job_id)
        job._done.wait(timeout)  # pyright: ignore[reportPrivateUsage]
        return job

    def cancel(self, job_id: str) -> Job:
        """Ask the job to stop. A queued job never starts; a running one stops at its next check."""
        job = self.get(job_id)
        with self._lock:
            handle = self._jobs[job_id][1]
            if job.status == JobStatus.QUEUED:
                self._finish(job, JobStatus.CANCELLED)
        handle._cancel()  # pyright: ignore[reportPrivateUsage]
        return job

    def list(self) -> list[Job]:
        with self._lock:
            return [job for job, _ in self._jobs.values()]

    def shutdown(self) -> None:
        """Cancel every job and stop the pool."""
        for job in self.list():
            if not job.is_finished:
                self.cancel(job.id)
        self._pool.shutdown(wait=True, cancel_futures=True)

    def _run(self, job: Job, handle: JobHandle, func: Callable[[JobHandle], Any]) -> None:
        with self._lock:
            if job.status != JobStatus.QUEUED:
                return
            job.status = JobStatus.RUNNING
            job.started = time.monotonic()
        result: Any = None
        error: ErrorInfo | None = None
        try:
            result = func(handle)
        except JobCancelled:
            status, result, error = JobStatus.CANCELLED, None, None
        except StelleError as exc:
            if handle.cancelled:
                status, result, error = JobStatus.CANCELLED, None, None
            else:
                status, result, error = JobStatus.FAILED, None, exc.info()
        except Exception as exc:
            log.exception("job %s failed", job.id)
            if handle.cancelled:
                status, result, error = JobStatus.CANCELLED, None, None
            else:
                error = ErrorInfo(
                    code="internal_error",
                    message=f"The job failed unexpectedly ({type(exc).__name__}). "
                    "Check the server log and try again.",
                )
                status, result = JobStatus.FAILED, None
        else:
            status = JobStatus.CANCELLED if handle.cancelled else JobStatus.DONE
            error = None
        with self._lock:
            job.result = result if status == JobStatus.DONE else None
            job.error = error
            self._finish(job, status)

    @staticmethod
    def _finish(job: Job, status: JobStatus) -> None:
        job.status = status
        job.finished = time.monotonic()
        if job.started is None:
            job.started = job.finished
        job._done.set()  # pyright: ignore[reportPrivateUsage]

    def _forget_old(self) -> None:
        while len(self._jobs) > self._keep:
            oldest_id = next((jid for jid, (job, _) in self._jobs.items() if job.is_finished), None)
            if oldest_id is None:
                return
            del self._jobs[oldest_id]
