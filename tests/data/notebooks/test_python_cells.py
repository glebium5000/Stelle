"""Python cells: the kernel process, what cells can read, cancel, crashes and shutdown."""

import os
import signal
import sys
import time
from pathlib import Path

import pytest

from stelle.core.dispatcher import Dispatcher
from stelle.data.notebooks.kernel import Kernel, KernelDied, kernel_env
from stelle.data.notebooks.models import CellView
from stelle.data.notebooks.runtime import NotebookManager, NotebookSession
from stelle.server.runtime import pid_alive
from tests.data.notebooks.conftest import WriteNotebook, by_id, cell, states


def run(session: NotebookSession, cell_id: str | None, scope: str = "cell") -> list[str]:
    ticket = session.run(cell_id, scope, mcp=False)  # type: ignore[arg-type]
    assert ticket.done.wait(60)
    return ticket.labels


def ran(session: NotebookSession, cell_id: str) -> CellView:
    run(session, cell_id)
    return by_id(session.view(), cell_id)


def rows(session: NotebookSession, cell_id: str) -> list[dict[str, object]]:
    output = by_id(session.view(), cell_id).output
    assert output is not None
    page = session.cache.page(output.key, 0, 100)
    assert page is not None
    return page.to_pylist()


def wait_until_running(session: NotebookSession, cell_id: str) -> None:
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        view = by_id(session.view(), cell_id)
        if view.state == "running" and not view.queued and session.kernel_pid is not None:
            # The kernel has the cell once its process is up; give the code a moment to start.
            time.sleep(0.3)
            return
        time.sleep(0.02)
    raise AssertionError(f"{cell_id} never started")


NOTEBOOK = cell("sql", "select range as n, range * 1.5 as amount from range(5)", "numbers") + cell(
    "python",
    'df = stelle.cell("numbers")\n'
    'print("rows:", len(df))\n'
    'df["double"] = df["n"] * 2\n'
    "df[df.n > 2]",
    "bigger",
)


def test_python_cell_reads_a_sql_cell_and_returns_a_frame(
    manager: NotebookManager, write_notebook: WriteNotebook
) -> None:
    write_notebook("py", NOTEBOOK)
    session = manager.session("py")
    assert run(session, None, "all") == ["numbers", "bigger"]
    view = by_id(session.view(), "bigger")
    assert view.state == "fresh"
    assert view.output is not None
    assert view.output.text == "rows: 5\n"
    assert view.output.row_count == 2
    assert view.output.columns is not None
    assert [(c.name, c.type) for c in view.output.columns] == [
        ("n", "BIGINT"),
        ("amount", "DOUBLE"),
        ("double", "BIGINT"),
    ]
    assert rows(session, "bigger") == [
        {"n": 3, "amount": 4.5, "double": 6},
        {"n": 4, "amount": 6.0, "double": 8},
    ]
    assert [r.label for r in view.reads] == ["numbers"]
    assert session.view().kernel == "idle"


def test_reading_a_sql_cell_that_has_not_run_runs_it(
    manager: NotebookManager, write_notebook: WriteNotebook
) -> None:
    write_notebook("py", NOTEBOOK)
    session = manager.session("py")
    assert run(session, "bigger") == ["bigger"]
    assert states(session.view()) == {"numbers": "fresh", "bigger": "fresh"}


def test_python_cells_only_rerun_when_asked_and_go_stale(
    manager: NotebookManager, write_notebook: WriteNotebook
) -> None:
    write_notebook("py", NOTEBOOK)
    session = manager.session("py")
    run(session, None, "all")
    first = by_id(session.view(), "bigger").output
    assert first is not None
    # Running what it reads doesn't run it, but marks it stale and keeps the old output.
    assert run(session, "numbers") == ["numbers"]
    view = by_id(session.view(), "bigger")
    assert view.state == "stale"
    assert view.output is not None
    assert view.output.stale
    assert view.output.finished_at == first.finished_at
    assert ran(session, "bigger").state == "fresh"


def test_stelle_sql_is_read_only_and_sees_cells_by_name(
    loaded: Dispatcher, manager: NotebookManager, write_notebook: WriteNotebook
) -> None:
    write_notebook(
        "py",
        cell("sql", "select country, count(*) as n from transactions group by 1", "by_country")
        + cell(
            "python",
            'top = stelle.sql("select * from by_country order by n desc limit 3")\n'
            'total = stelle.sql("select count(*) as n from transactions")\n'
            'print(int(total["n"][0]))\n'
            "top",
            "top",
        )
        + cell("python", 'stelle.sql("create table sneaky as select 1")', "writes")
        + cell("python", "stelle.sql(\"copy (select 1) to 'out.csv'\")", "copies"),
    )
    session = manager.session("py")
    top = ran(session, "top")
    assert top.state == "fresh"
    assert top.output is not None
    assert top.output.text == "50000\n"
    assert top.output.row_count == 3
    # It read by_country through the query, so it's listed and by_country now has a view.
    assert "by_country" in manager.sql.views("nb_py")
    for name in ("writes", "copies"):
        view = ran(session, name)
        assert view.state == "error"
        assert view.error is not None
        assert view.error.code == "python_error"
        assert "only run statements that read data" in view.error.message
    assert not (loaded.workspace.root / "out.csv").exists()


def test_printed_text_values_and_state_between_cells(
    manager: NotebookManager, write_notebook: WriteNotebook
) -> None:
    write_notebook(
        "py",
        cell("python", 'import sys\ncounter = 41\nprint("out")\nprint("err", file=sys.stderr)', "a")
        + cell("python", "counter += 1\ncounter", "b")
        + cell("python", "x = 1", "quiet")
        + cell(
            "python",
            "import stelle\ntype(stelle.sql('select 1 as one', frame='arrow')).__name__",
            "c",
        ),
    )
    session = manager.session("py")
    run(session, None, "all")
    view = session.view()
    a, b, quiet, c = (by_id(view, name).output for name in ("a", "b", "quiet", "c"))
    assert a is not None and b is not None and quiet is not None and c is not None
    assert a.text == "out\nerr\n"
    assert b.text == "42\n"
    assert quiet.text is None
    assert quiet.row_count is None
    assert c.text == "'Table'\n"


def test_python_error_shows_the_traceback_from_the_cell(
    manager: NotebookManager, write_notebook: WriteNotebook
) -> None:
    write_notebook("py", cell("python", "print('before')\ndef f():\n    return 1 / 0\nf()", "boom"))
    view = ran(manager.session("py"), "boom")
    assert view.state == "error"
    assert view.error is not None
    assert view.error.code == "python_error"
    assert view.error.message == "ZeroDivisionError: division by zero"
    assert view.output is not None and view.output.text is not None
    assert view.output.text.startswith("before\nTraceback (most recent call last):\n")
    assert 'File "<boom>", line 4' in view.output.text
    assert "kernel_child" not in view.output.text


def test_reading_python_cells(manager: NotebookManager, write_notebook: WriteNotebook) -> None:
    write_notebook(
        "py",
        cell("python", "import pandas as pd\npd.DataFrame({'a': [1, 2, 3]})", "frame")
        + cell("python", "42", "number")
        + cell("python", 'int(stelle.cell("frame")["a"].sum())', "reads_frame")
        + cell("python", 'stelle.cell("number")', "reads_number")
        + cell("python", 'stelle.cell("frame")', "too_early"),
    )
    session = manager.session("py")
    early = ran(session, "too_early")
    assert early.error is not None
    assert "hasn't run since it last changed" in early.error.message
    run(session, "frame")
    run(session, "number")
    reads_frame = ran(session, "reads_frame")
    assert reads_frame.output is not None
    assert reads_frame.output.text == "6\n"
    reads_number = ran(session, "reads_number")
    assert reads_number.error is not None
    assert "didn't end with a DataFrame" in reads_number.error.message


def test_a_frame_stelle_cannot_show_falls_back_to_text(
    manager: NotebookManager, write_notebook: WriteNotebook
) -> None:
    source = "import pandas as pd\npd.DataFrame({'mixed': [1, 'two', 3.0]})"
    write_notebook("py", cell("python", source, "mixed"))
    view = ran(manager.session("py"), "mixed")
    assert view.state == "fresh"
    assert view.output is not None
    assert view.output.row_count is None
    assert view.output.text is not None
    assert "couldn't show this as a table" in view.output.text


def test_cancelling_a_sleeping_cell_stops_it_within_a_second(
    manager: NotebookManager, write_notebook: WriteNotebook
) -> None:
    write_notebook(
        "py",
        cell("python", "kept = 'still here'", "setup")
        + cell("python", "import time\ntime.sleep(60)", "sleeper")
        + cell("python", "kept", "after"),
    )
    session = manager.session("py")
    run(session, "setup")
    pid = session.kernel_pid
    ticket = session.run("sleeper", "cell", mcp=False)
    wait_until_running(session, "sleeper")
    started = time.monotonic()
    session.cancel()
    assert ticket.done.wait(5)
    assert time.monotonic() - started < 1
    view = by_id(session.view(), "sleeper")
    assert view.state == "stale"
    assert view.note == "Cancelled."
    # The same kernel carries on, with its variables.
    assert session.kernel_pid == pid
    after = ran(session, "after")
    assert after.output is not None
    assert after.output.text == "'still here'\n"


@pytest.mark.skipif(sys.platform == "win32", reason="kills the kernel with a POSIX signal")
def test_killing_the_kernel_shows_an_error_and_the_next_run_works(
    manager: NotebookManager, write_notebook: WriteNotebook
) -> None:
    write_notebook(
        "py",
        cell("python", "import time\nmarker = 1\ntime.sleep(60)", "sleeper")
        + cell("python", "'marker' in globals()", "after"),
    )
    session = manager.session("py")
    ticket = session.run("sleeper", "cell", mcp=False)
    wait_until_running(session, "sleeper")
    pid = session.kernel_pid
    assert pid is not None
    os.kill(pid, signal.SIGKILL)
    assert ticket.done.wait(10)
    view = by_id(session.view(), "sleeper")
    assert view.state == "error"
    assert view.error is not None
    assert view.error.code == "kernel_failed"
    assert "exit code -9" in view.error.message
    assert session.view().kernel == "not_started"

    after = ran(session, "after")
    assert after.state == "fresh"
    assert after.output is not None
    # A new process, so the old variables are gone.
    assert after.output.text == "False\n"
    assert session.kernel_pid not in (None, pid)


def test_a_cell_that_exits_the_process_is_an_error_too(
    manager: NotebookManager, write_notebook: WriteNotebook
) -> None:
    write_notebook(
        "py", cell("python", "import os\nos._exit(3)", "quits") + cell("python", "1", "one")
    )
    session = manager.session("py")
    view = ran(session, "quits")
    assert view.error is not None
    assert view.error.code == "kernel_failed"
    assert "exit code 3" in view.error.message
    assert ran(session, "one").state == "fresh"


def test_kernel_starts_on_first_use_and_stops_when_the_notebook_closes(
    manager: NotebookManager, write_notebook: WriteNotebook
) -> None:
    write_notebook("py", NOTEBOOK)
    session = manager.session("py")
    assert session.view().kernel == "not_started"
    run(session, "numbers")
    assert session.kernel_pid is None
    run(session, "bigger")
    pid = session.kernel_pid
    assert pid is not None and pid_alive(pid)

    manager.close_notebook("py")
    assert session.kernel_pid is None
    _wait_gone(pid)
    # The outputs are still there, and running again starts a new kernel.
    assert states(session.view()) == {"numbers": "fresh", "bigger": "fresh"}
    run(session, "bigger")
    assert session.kernel_pid not in (None, pid)


def test_kernels_stop_with_the_engine(
    manager: NotebookManager, write_notebook: WriteNotebook
) -> None:
    from stelle.data.engine import close_all

    write_notebook("py", NOTEBOOK)
    session = manager.session("py")
    run(session, "bigger")
    pid = session.kernel_pid
    assert pid is not None
    close_all()
    _wait_gone(pid)


def _wait_gone(pid: int) -> None:
    deadline = time.monotonic() + 10
    while pid_alive(pid) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not pid_alive(pid)


# The kernel process on its own


@pytest.fixture
def kernel(tmp_path: Path) -> Kernel:
    return Kernel(tmp_path, tmp_path / "kernel.log", lambda call, args: {})


def test_kernel_exits_when_its_stdin_closes(kernel: Kernel) -> None:
    kernel.start()
    pid = kernel.pid
    assert pid is not None
    process = kernel._process  # pyright: ignore[reportPrivateUsage]
    assert process is not None and process.stdin is not None
    process.stdin.close()
    process.wait(10)
    assert not kernel.alive
    kernel.stop()


def test_kernel_that_ignores_an_interrupt_is_killed(kernel: Kernel, tmp_path: Path) -> None:
    import threading

    kernel.start()
    stubborn = (
        "import time\n"
        "while True:\n"
        "    try:\n"
        "        time.sleep(60)\n"
        "    except KeyboardInterrupt:\n"
        "        pass\n"
    )
    threading.Timer(0.5, lambda: kernel.interrupt(grace=0.5)).start()
    with pytest.raises(KernelDied):
        kernel.run(stubborn, label="stubborn", table_path=tmp_path / "t.arrows")
    assert not kernel.alive
    kernel.stop()


def test_an_interrupt_sent_before_the_code_starts_still_stops_it(
    kernel: Kernel, tmp_path: Path
) -> None:
    kernel.start()
    started = time.monotonic()
    # Cancelled before the run was even sent: the kernel is told as soon as it has been.
    result = kernel.run(
        "import time\ntime.sleep(60)",
        label="sleeper",
        table_path=tmp_path / "t.arrows",
        cancelled=lambda: True,
    )
    assert result.status == "interrupted"
    assert time.monotonic() - started < 1
    # A late interrupt for that run doesn't stop the next one.
    kernel._send({"type": "interrupt", "run": "gone"})  # pyright: ignore[reportPrivateUsage]
    after = kernel.run("21 * 2", label="after", table_path=tmp_path / "t.arrows")
    assert (after.status, after.text) == ("ok", "42\n")
    kernel.stop()


def test_printing_cannot_break_the_protocol(kernel: Kernel, tmp_path: Path) -> None:
    kernel.start()
    source = (
        "import os, sys\n"
        'os.write(1, b\'{"type": "done", "run": "x"}\\n\')\n'
        'sys.__stdout__.write(\'{"type": "ready"}\\n\')\n'
        "sys.__stdout__.flush()\n"
        'print("fine")\n'
    )
    result = kernel.run(source, label="noisy", table_path=tmp_path / "t.arrows")
    assert result.status == "ok"
    assert result.text == "fine\n"
    kernel.stop()


def test_long_output_is_cut(kernel: Kernel, tmp_path: Path) -> None:
    kernel.start()
    result = kernel.run("print('x' * 500_000)", label="long", table_path=tmp_path / "t.arrows")
    assert len(result.text) == 200_000
    assert result.truncated
    kernel.stop()


def test_kernel_env_leaves_out_stelle_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("STELLE_SECRET_DB", "hunter2-not-for-cells")
    monkeypatch.setenv("STELLE_SECRETS_PASSPHRASE", "also-not-for-cells")
    monkeypatch.setenv("STELLE_WORKSPACE", "/somewhere")
    env = kernel_env()
    assert "STELLE_SECRET_DB" not in env
    assert "STELLE_SECRETS_PASSPHRASE" not in env
    assert env["STELLE_WORKSPACE"] == "/somewhere"
    assert "hunter2-not-for-cells" not in env.values()


def test_cells_do_not_see_stelle_secrets(
    monkeypatch: pytest.MonkeyPatch, manager: NotebookManager, write_notebook: WriteNotebook
) -> None:
    monkeypatch.setenv("STELLE_SECRET_DB", "hunter2-not-for-cells")
    source = "import os\nsorted(k for k in os.environ if k.startswith('STELLE_'))"
    write_notebook("py", cell("python", source, "env"))
    view = ran(manager.session("py"), "env")
    assert view.output is not None
    assert view.output.text == "['STELLE_KERNEL']\n"
