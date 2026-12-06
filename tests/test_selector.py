import pytest

from dots.errors import SelectorError
from dots.selector import matches, names_in


@pytest.mark.parametrize(
    "expr,names,want",
    [
        ("*", {"a"}, True),
        ("haiku", {"haiku", "home"}, True),
        ("home", {"haiku", "home"}, True),
        ("!haiku", {"hokum"}, True),
        ("!haiku", {"haiku"}, False),
        ("haiku, hokum", {"hokum"}, True),
        ("haiku, hokum", {"hal"}, False),
        ("home+seat", {"home", "seat"}, True),
        ("home+seat", {"home"}, False),
        ("work+!gpu", {"work"}, True),
        ("work+!gpu", {"work", "gpu"}, False),
        ("(a,b)+c", {"b", "c"}, True),
        ("(a,b)+c", {"b"}, False),
        ("!!a", {"a"}, True),
    ],
)
def test_matches(expr, names, want):
    assert matches(expr, names) is want


@pytest.mark.parametrize("bad", ["", "a+", "+a", "a,,b", "(a", "a b", "a$"])
def test_bad_selectors(bad):
    with pytest.raises(SelectorError):
        matches(bad, {"a"})


def test_names_in():
    assert names_in("work+!gpu, (a,b)") == {"work", "gpu", "a", "b"}
