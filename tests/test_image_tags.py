import importlib.util
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / ".github" / "image_tags.py"
spec = importlib.util.spec_from_file_location("image_tags", SCRIPT)
image_tags = importlib.util.module_from_spec(spec)
spec.loader.exec_module(image_tags)


@pytest.mark.parametrize(
    ("event", "ref", "expected"),
    [
        ("push", "refs/heads/main", True),
        ("push", "refs/heads/feat/x", False),
        ("push", "refs/tags/v0.1.0", False),
        ("workflow_dispatch", "refs/heads/main", False),
        ("pull_request", "refs/pull/1/merge", False),
    ],
)
def test_moves_latest(event, ref, expected):
    assert image_tags.moves_latest(event, ref) is expected


def test_final_minor_promotes_stable():
    assert image_tags.promotes_stable("refs/tags/v0.1.0", "0.1.0") is True


@pytest.mark.parametrize(("tag", "version"), [("v0.1.1", "0.1.1"), ("v0.2.0-rc.0", "0.2.0-rc.0")])
def test_patch_and_prerelease_do_not_promote(tag, version):
    assert image_tags.promotes_stable(f"refs/tags/{tag}", version) is False


def test_branches_never_promote():
    assert image_tags.promotes_stable("refs/heads/main", "0.1.0") is False


@pytest.mark.parametrize("tag", ["v0.2.0", "v0.1", "v00.1.0", "0.1.0"])
def test_bad_or_mismatched_tags_fail(tag):
    with pytest.raises(ValueError):
        image_tags.promotes_stable(f"refs/tags/{tag}", "0.1.0")


def test_leading_zero_prerelease_fails():
    with pytest.raises(ValueError, match="leading zeroes"):
        image_tags.promotes_stable("refs/tags/v0.1.0-01", "0.1.0-01")
