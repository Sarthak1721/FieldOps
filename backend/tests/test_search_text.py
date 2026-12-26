"""How names are spelled out for the search."""

import pytest

from app.services.search_text import both_spellings, piece_name, spell_out


@pytest.mark.parametrize(
    ("name", "words"),
    [
        ("KubePodCrashLooping", "Kube Pod Crash Looping"),
        ("KubeAPIDown", "Kube API Down"),              # initials stay together
        ("etcdGRPCRequestsSlow", "etcd GRPC Requests Slow"),
        ("CPUThrottlingHigh", "CPU Throttling High"),
        ("Why does KubeAPIDown fire?", "Why does Kube API Down fire?"),
    ],
)
def test_glued_names_are_taken_apart(name: str, words: str) -> None:
    assert spell_out(name) == words


@pytest.mark.parametrize(
    "text",
    ["the disk is full", "HTTP 502", "kube_pod_status", "x509: unknown authority", ""],
)
def test_ordinary_text_stays_as_it_is(text: str) -> None:
    assert spell_out(text) == text


def test_both_spellings_keep_the_name_as_it_was_written() -> None:
    """Only the glued form is unique to one guide. "Kube", "Pod" and "Down" are
    in dozens of them."""
    assert both_spellings("KubeAPIDown").split("\n") == ["KubeAPIDown", "Kube API Down"]


def test_a_piece_is_named_after_its_guide_and_section() -> None:
    assert piece_name("KubeAPIDown", "Impact") == "KubeAPIDown › Impact"
    assert piece_name("KubeAPIDown", None) == "KubeAPIDown"
