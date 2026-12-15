"""File-backed journal for the in-process engine in the local runtime (#70).

``InProcessEngine`` keeps instance history in memory. The local worker persists that
journal to one private file so a restarted worker process resumes the same instances,
as a durable engine replays history. The file is written atomically (temporary file,
fsync, rename) after every engine start and after every worker pass. A process that
stops inside an activity loses only that pass: its activity runs again on replay, and
``AttemptExecutor`` looks the operation key up before any submission.

This is a local development store for one worker process, not a workflow runtime.
"""

import json
import os
import tempfile
from pathlib import Path
from typing import override

from passish_api.adapters.inprocess_workflow import InProcessEngine, Instance, Journal
from passish_api.application.mission_contract import Json
from passish_api.application.runtime import EngineStatus

FORMAT = 1


def load_journal(path: Path) -> Journal:
    if not path.exists():
        return Journal()
    data = json.loads(path.read_text())
    if not isinstance(data, dict) or data.get("format") != FORMAT:
        raise ValueError("unsupported journal format")
    instances = {
        instance_id: Instance(
            entry["attempt"],
            EngineStatus(entry["status"]),
            list(entry["history"]),
            entry["output"],
            int(entry["stops"]),
        )
        for instance_id, entry in data["instances"].items()
    }
    return Journal(instances, dict(data["starts"]), dict(data["activity_runs"]))


def save_journal(path: Path, journal: Journal) -> None:
    instances: dict[str, Json] = {
        instance_id: {
            "attempt": current.attempt,
            "status": current.status.value,
            "history": current.history,
            "output": current.output,
            "stops": current.stops,
        }
        for instance_id, current in journal.instances.items()
    }
    document = {
        "format": FORMAT,
        "instances": instances,
        "starts": journal.starts,
        "activity_runs": journal.activity_runs,
    }
    descriptor, temporary = tempfile.mkstemp(prefix=".journal-", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w") as file:
            json.dump(document, file, sort_keys=True)
            file.flush()
            os.fsync(file.fileno())
        os.chmod(temporary, 0o600)
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


class PersistentEngine(InProcessEngine):
    """Persists the journal once an instance is scheduled, before the receipt returns."""

    def __init__(self, journal: Journal, path: Path, name: str = "in-process") -> None:
        super().__init__(journal, name)
        self.path = path

    @override
    def start(self, instance_id: str, attempt: Json) -> None:
        try:
            super().start(instance_id, attempt)
        finally:
            self.save()

    def save(self) -> None:
        save_journal(self.path, self.journal)


__all__ = ["PersistentEngine", "load_journal", "save_journal"]
