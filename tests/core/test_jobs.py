import threading
import time
from collections.abc import Iterator

import pytest

from stelle.core.errors import StelleError
from stelle.core.jobs import JobHandle, JobRunner, JobStatus


@pytest.fixture
def runner() -> Iterator[JobRunner]:
    jobs = JobRunner(max_workers=2)
    yield jobs
    jobs.shutdown()


def test_job_returns_result(runner: JobRunner) -> None:
    job = runner.submit("sum", lambda h: 40 + 2)
    done = runner.wait(job.id, 5)
    assert done.status == JobStatus.DONE
    assert done.result == 42
    assert done.error is None
    assert done.elapsed >= 0


def test_stelle_error_becomes_job_error(runner: JobRunner) -> None:
    def fail(handle: JobHandle) -> None:
        raise StelleError("query_failed", "The query failed: boom.")

    job = runner.wait(runner.submit("x", fail).id, 5)
    assert job.status == JobStatus.FAILED
    assert job.error is not None
    assert job.error.code == "query_failed"


def test_unexpected_error_hides_details(runner: JobRunner) -> None:
    def fail(handle: JobHandle) -> None:
        raise RuntimeError("secret detail")

    job = runner.wait(runner.submit("x", fail).id, 5)
    assert job.status == JobStatus.FAILED
    assert job.error is not None
    assert job.error.code == "internal_error"
    assert "secret detail" not in job.error.message


def test_cancel_runs_callbacks_and_stops(runner: JobRunner) -> None:
    stop = threading.Event()

    def work(handle: JobHandle) -> None:
        handle.on_cancel(stop.set)
        stop.wait(10)
        handle.check()

    job = runner.submit("wait", work)
    while runner.get(job.id).status == JobStatus.QUEUED:
        time.sleep(0.01)
    started = time.monotonic()
    runner.cancel(job.id)
    done = runner.wait(job.id, 5)
    assert done.status == JobStatus.CANCELLED
    assert time.monotonic() - started < 1


def test_cancel_before_start(runner: JobRunner) -> None:
    gate = threading.Event()
    ran: list[str] = []
    blockers = [runner.submit("block", lambda h: gate.wait(5)) for _ in range(2)]
    queued = runner.submit("late", lambda h: ran.append("ran"))
    runner.cancel(queued.id)
    gate.set()
    for blocker in blockers:
        runner.wait(blocker.id, 5)
    assert runner.wait(queued.id, 5).status == JobStatus.CANCELLED
    time.sleep(0.05)
    assert ran == []


def test_on_cancel_after_cancel_runs_at_once(runner: JobRunner) -> None:
    calls: list[int] = []

    def work(handle: JobHandle) -> None:
        while not handle.cancelled:
            time.sleep(0.01)
        handle.on_cancel(lambda: calls.append(1))

    job = runner.submit("x", work)
    time.sleep(0.05)
    runner.cancel(job.id)
    runner.wait(job.id, 5)
    assert calls == [1]


def test_unknown_job(runner: JobRunner) -> None:
    with pytest.raises(StelleError) as err:
        runner.get("job_000000000000")
    assert err.value.code == "job_not_found"


def test_keeps_only_recent_finished_jobs() -> None:
    jobs = JobRunner(max_workers=1, keep=3)
    try:
        ids = [jobs.wait(jobs.submit("x", lambda h: 1).id, 5).id for _ in range(6)]
        jobs.submit("x", lambda h: 1)
        kept = {j.id for j in jobs.list()}
        assert ids[0] not in kept
        assert len(kept) <= 4
    finally:
        jobs.shutdown()
