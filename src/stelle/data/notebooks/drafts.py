"""Unsaved notebook edits kept on disk, so they survive a server restart.

Each edit that changes the open copy writes it to `.stelle/drafts/<name>.md`,
with a sidecar `<name>.json` that records when, a hash of the draft and a hash
of the file it started from. The page sends typing at most every 400 ms, so
drafts are written at most that often per notebook.

When the server opens a notebook that has a draft different from its file, the
draft is offered: the notebook's view carries `draft`, and the UI asks whether
to restore it. Saving, discarding and deleting the notebook remove the draft.
"""

import contextlib
import hashlib
import json
import os
import secrets
from datetime import UTC, datetime
from pathlib import Path

from pydantic import BaseModel, ValidationError

from stelle.core import fileops
from stelle.data.notebooks.models import DraftInfo


class _Sidecar(BaseModel):
    written_at: datetime
    draft_sha256: str
    base_sha256: str | None


def _sha(data: bytes | None) -> str | None:
    return None if data is None else hashlib.sha256(data).hexdigest()


def _write_atomic(path: Path, data: bytes) -> None:
    tmp = path.with_name(f".{path.name}.{secrets.token_hex(4)}.tmp")
    try:
        tmp.write_bytes(data)
        fileops.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


class DraftStore:
    def __init__(self, folder: Path) -> None:
        self.folder = folder

    def _paths(self, name: str) -> tuple[Path, Path]:
        return self.folder / f"{name}.md", self.folder / f"{name}.json"

    def write(self, name: str, data: bytes, base: bytes | None) -> None:
        """Keep `data`, the open copy, as the draft of a notebook whose file holds `base`."""
        text, meta = self._paths(name)
        self.folder.mkdir(parents=True, exist_ok=True)
        _write_atomic(text, data)
        sidecar = _Sidecar(
            written_at=datetime.now(UTC),
            draft_sha256=hashlib.sha256(data).hexdigest(),
            base_sha256=_sha(base),
        )
        _write_atomic(meta, sidecar.model_dump_json().encode("utf-8"))

    def read(self, name: str, current: bytes | None) -> tuple[bytes, DraftInfo] | None:
        """The draft and what to say about it, if there is a usable one.

        A draft that matches its sidecar's hash is usable. One that is the same as
        the file now is removed, since there's nothing to restore. `current` is
        the file as it is now.
        """
        text, meta = self._paths(name)
        try:
            data = text.read_bytes()
            sidecar = _Sidecar.model_validate(json.loads(meta.read_text(encoding="utf-8")))
        except (OSError, ValueError, ValidationError):
            return None
        if hashlib.sha256(data).hexdigest() != sidecar.draft_sha256:
            return None
        if data == current:
            self.remove(name)
            return None
        info = DraftInfo(
            written_at=sidecar.written_at,
            file_changed=sidecar.base_sha256 != _sha(current),
        )
        return data, info

    def remove(self, name: str) -> None:
        for path in self._paths(name):
            with contextlib.suppress(OSError):
                path.unlink(missing_ok=True)

    def rename(self, name: str, new_name: str) -> None:
        for old, new in zip(self._paths(name), self._paths(new_name), strict=True):
            with contextlib.suppress(OSError):
                if old.exists():
                    os.replace(old, new)
