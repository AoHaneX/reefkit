import pytest

from reefkit_launcher.core import versions


@pytest.mark.parametrize(
    ("candidate", "current", "newer"),
    [
        ("1.10.0", "1.9.0", True),  # alphabetical order would say the opposite
        ("1.2.0", "1.2.0", False),
        ("1.1.9", "1.2.0", False),
        ("2.0.0", "1.99.99", True),
        ("v1.2.1", "1.2.0", True),
        ("1.2.0", None, False),  # unknown installed version: never claim an update
        ("garbage", "1.0.0", False),
    ],
)
def test_is_newer(candidate, current, newer):
    assert versions.is_newer(candidate, current) is newer


def test_version_from_tag_follows_the_convention():
    assert versions.version_from_tag("v1.2.3") == "1.2.3"
    assert versions.version_from_tag("1.2.3") is None
    assert versions.version_from_tag("v1.2") is None
    assert versions.version_from_tag("v01.2.3") is None


@pytest.mark.parametrize(("raw", "expected"), [("1.2.0.0", "1.2.0"), ("1.2", "1.2.0"), ("v3.0.1", "3.0.1"), ("", None)])
def test_normalize_file_versions(raw, expected):
    assert versions.normalize(raw) == expected
