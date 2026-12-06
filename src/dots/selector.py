"""Host selector expressions.

Same grammar as dee's manifest::

    NAME        host named NAME, or a host tagged NAME
    *           every host
    a+b         a AND b
    a,b         a OR b          (',' binds loosest; spaces are ignored)
    !a          NOT a           (binds tightest)
    (a,b)+c     parentheses group

"All hosts except haiku" is simply ``!haiku``.
"""

import re

from .errors import SelectorError

_TOKEN = re.compile(r"\s*([,+!()*]|[A-Za-z0-9_.@-]+)")


def _tokenize(expr: str) -> list[str]:
    toks, pos = [], 0
    expr = expr.strip()
    while pos < len(expr):
        m = _TOKEN.match(expr, pos)
        if not m:
            raise SelectorError(f"bad character at {pos} in selector {expr!r}")
        toks.append(m.group(1))
        pos = m.end()
        while pos < len(expr) and expr[pos].isspace():
            pos += 1
    if not toks:
        raise SelectorError("empty selector")
    return toks


class _Parser:
    def __init__(self, expr: str):
        self.expr = expr
        self.toks = _tokenize(expr)
        self.i = 0

    def peek(self):
        return self.toks[self.i] if self.i < len(self.toks) else None

    def take(self):
        tok = self.peek()
        self.i += 1
        return tok

    def parse(self):
        node = self.or_()
        if self.peek() is not None:
            raise SelectorError(f"unexpected {self.peek()!r} in selector {self.expr!r}")
        return node

    def or_(self):
        node = self.and_()
        while self.peek() == ",":
            self.take()
            node = ("or", node, self.and_())
        return node

    def and_(self):
        node = self.not_()
        while self.peek() == "+":
            self.take()
            node = ("and", node, self.not_())
        return node

    def not_(self):
        if self.peek() == "!":
            self.take()
            return ("not", self.not_())
        return self.atom()

    def atom(self):
        tok = self.take()
        if tok == "(":
            node = self.or_()
            if self.take() != ")":
                raise SelectorError(f"missing ')' in selector {self.expr!r}")
            return node
        if tok == "*":
            return ("all",)
        if tok is None or tok in ",+!)":
            raise SelectorError(f"unexpected {tok!r} in selector {self.expr!r}")
        return ("name", tok)


def parse(expr: str):
    return _Parser(expr).parse()


def _eval(node, names: frozenset[str]) -> bool:
    op = node[0]
    if op == "all":
        return True
    if op == "name":
        return node[1] in names
    if op == "not":
        return not _eval(node[1], names)
    if op == "and":
        return _eval(node[1], names) and _eval(node[2], names)
    return _eval(node[1], names) or _eval(node[2], names)


def matches(expr: str, names) -> bool:
    """True if the selector matches a host whose name and tags are ``names``."""
    return _eval(parse(expr), frozenset(names))


def names_in(expr: str) -> set[str]:
    """All host/tag names mentioned by ``expr`` (for linting)."""
    out: set[str] = set()

    def walk(n):
        if n[0] == "name":
            out.add(n[1])
        elif n[0] in ("and", "or"):
            walk(n[1])
            walk(n[2])
        elif n[0] == "not":
            walk(n[1])

    walk(parse(expr))
    return out
