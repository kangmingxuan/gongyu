"""Literal, single-line display of values supplied by the host or ledger."""


def printable(value):
    text = str(value)
    if text.isprintable():
        return text
    return "".join(c if c.isprintable() else ascii(c)[1:-1] for c in text)
