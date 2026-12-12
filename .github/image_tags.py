"""Validate release tags and decide which builds move the latest and stable tags."""

import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from trane_watchdog import VERSION  # noqa: E402  (needs the path above)

SEMVER_TAG = re.compile(
    r"v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)"
    r"(?:-([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?"
)


def moves_latest(event: str, ref: str) -> bool:
    """Only a push to main moves latest; branches, tags and dispatch never do."""
    return event == "push" and ref == "refs/heads/main"


def promotes_stable(ref: str, version: str) -> bool:
    """True for a final vX.Y.0 tag; raises if a tag doesn't match the version."""
    if not ref.startswith("refs/tags/"):
        return False
    tag = ref.removeprefix("refs/tags/")
    match = SEMVER_TAG.fullmatch(tag)
    if not match or tag != f"v{version}":
        raise ValueError(
            f"Release tag {tag!r} must be valid semver and match trane_watchdog.VERSION {version!r}"
        )
    prerelease = match.group(4)
    if prerelease and any(
        part.isdigit() and len(part) > 1 and part.startswith("0") for part in prerelease.split(".")
    ):
        raise ValueError("Numeric prerelease identifiers must not have leading zeroes")
    return match.group(3) == "0" and prerelease is None


if __name__ == "__main__":
    event = os.environ.get("GITHUB_EVENT_NAME", "")
    ref = os.environ.get("GITHUB_REF", "")
    print(f"latest={str(moves_latest(event, ref)).lower()}")
    print(f"stable={str(event == 'push' and promotes_stable(ref, VERSION)).lower()}")
