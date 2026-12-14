"""Schedule files in the data directory: snapshots, the audit trail, the kill switch."""

from __future__ import annotations

import json
import os
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .files import fsync_dir, write_durably

KEEP_SNAPSHOTS = 20
DAY_SECONDS = 24 * 60 * 60
KILL_SWITCH = "writes-disabled"
AUDIT = "schedule-audit.jsonl"
SNAPSHOTS = "schedules"

_SNAPSHOT_ID = re.compile(r"^\d{8}T\d{9}Z$")


class SnapshotNotFound(Exception):
    pass


@dataclass(frozen=True)
class Snapshot:
    id: str
    zone: str
    # The wire schedule before the write, and the version the write meant to produce.
    before: dict[str, Any]
    before_version: str
    target_version: str


def zone_slug(zone: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", zone.lower()).strip("-") or "zone"


class ScheduleStore:
    def __init__(self, data_dir: Path, clock: Callable[[], float] = time.time) -> None:
        self._data_dir = data_dir
        self._clock = clock

    def writes_disabled(self) -> bool:
        return (self._data_dir / KILL_SWITCH).exists()

    # Snapshots

    def save_snapshot(
        self, zone: str, before: dict[str, Any], before_version: str, target_version: str
    ) -> str:
        """Write a snapshot durably and return its id. Raises OSError."""
        directory = self._data_dir / SNAPSHOTS / zone_slug(zone)
        directory.mkdir(parents=True, exist_ok=True)
        snapshot_id = self._new_id(directory)
        record = {
            "id": snapshot_id,
            "zone": zone,
            "before": before,
            "before_version": before_version,
            "target_version": target_version,
        }
        write_durably(directory / f"{snapshot_id}.json", json.dumps(record).encode())
        self._prune(directory)
        return snapshot_id

    def load_snapshot(self, zone: str, snapshot_id: str | None) -> Snapshot:
        """The named snapshot, or the zone's newest. Raises SnapshotNotFound."""
        directory = self._data_dir / SNAPSHOTS / zone_slug(zone)
        if snapshot_id is None:
            ids = self._ids(directory)
            if not ids:
                raise SnapshotNotFound(f"no snapshots for {zone}")
            snapshot_id = ids[-1]
        elif not _SNAPSHOT_ID.match(snapshot_id):
            raise SnapshotNotFound(f"{snapshot_id[:40]!r} is not a snapshot id")
        try:
            record = json.loads((directory / f"{snapshot_id}.json").read_text(encoding="utf-8"))
            snapshot = Snapshot(
                id=record["id"],
                zone=record["zone"],
                before=record["before"],
                before_version=record["before_version"],
                target_version=record["target_version"],
            )
        except FileNotFoundError:
            raise SnapshotNotFound(f"no snapshot {snapshot_id} for {zone}") from None
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise SnapshotNotFound(f"snapshot {snapshot_id} is unreadable: {exc}") from None
        if snapshot.zone != zone:
            raise SnapshotNotFound(f"snapshot {snapshot_id} belongs to {snapshot.zone}")
        return snapshot

    def _new_id(self, directory: Path) -> str:
        stamp = self._clock()
        while True:
            moment = datetime.fromtimestamp(stamp, UTC)
            snapshot_id = moment.strftime("%Y%m%dT%H%M%S") + f"{moment.microsecond // 1000:03d}Z"
            if not (directory / f"{snapshot_id}.json").exists():
                return snapshot_id
            stamp += 0.001

    @staticmethod
    def _ids(directory: Path) -> list[str]:
        if not directory.is_dir():
            return []
        return sorted(p.stem for p in directory.glob("*.json") if _SNAPSHOT_ID.match(p.stem))

    def _prune(self, directory: Path) -> None:
        for old in self._ids(directory)[:-KEEP_SNAPSHOTS]:
            (directory / f"{old}.json").unlink(missing_ok=True)

    # Audit

    def append_audit(self, entry: dict[str, Any]) -> None:
        """Append one line and fsync it. Raises OSError."""
        path = self._data_dir / AUDIT
        path.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps({"t": self._clock(), **entry}, sort_keys=True) + "\n"
        created = not path.exists()
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(line)
            handle.flush()
            os.fsync(handle.fileno())
        if created:
            fsync_dir(path.parent)

    def posted_applies_last_day(self) -> int:
        """Applies that sent a write POST in the last 24 h, from the audit file.

        A write's `sending` line is written before its POST and its result line
        after; the last line for a snapshot id decides. An unreadable line
        counts as a write, so damage can only tighten the cap.
        """
        path = self._data_dir / AUDIT
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except FileNotFoundError:
            return 0
        since = self._clock() - DAY_SECONDS
        damaged = 0
        posted: dict[object, bool] = {}
        for index, line in enumerate(lines):
            if not line.strip():
                continue
            try:
                entry = json.loads(line)
                recent = float(entry["t"]) > since
                is_apply = entry.get("tool") == "apply"
                key = entry.get("snapshot_id") or ("line", index)
            except (ValueError, KeyError, TypeError, AttributeError):
                damaged += 1
                continue
            if recent and is_apply:
                posted[key] = entry.get("posted") is True
        return damaged + sum(posted.values())
