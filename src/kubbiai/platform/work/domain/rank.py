"""Manual order (LexoRank-style fractional keys over `0-9a-z`): moving an item writes only its own
rank. Appends step a fixed-width prefix so keys stay short; `between` finds a key strictly between
two neighbours at any depth. Plain string order is the rank order (byte order, `COLLATE "C"`)."""

from __future__ import annotations

DIGITS = "0123456789abcdefghijklmnopqrstuvwxyz"
BASE = len(DIGITS)
WIDTH = 6
STEP = BASE**3
FIRST = "i00000"


def _encode(number: int) -> str:
    out = []
    for _ in range(WIDTH):
        number, digit = divmod(number, BASE)
        out.append(DIGITS[digit])
    return "".join(reversed(out))


def _prefix(rank: str) -> int:
    return int(rank[:WIDTH].ljust(WIDTH, "0"), BASE)


def between(low: str | None, high: str | None) -> str:
    """A key with low < key < high (`None` = unbounded)."""
    low = low or ""
    if high is not None and low >= high:
        raise ValueError("rank_order")
    result, index = [], 0
    while True:
        a = DIGITS.index(low[index]) if index < len(low) else 0
        b = DIGITS.index(high[index]) if high is not None and index < len(high) else BASE
        if a == b:
            result.append(DIGITS[a])
        else:
            middle = (a + b) // 2
            if middle > a:
                result.append(DIGITS[middle])
                return "".join(result)
            # No room at this digit: keep low's digit; anything above low's tail fits now.
            result.append(DIGITS[a])
            high = None
        index += 1


def after(rank: str | None) -> str:
    if not rank:
        return FIRST
    following = _prefix(rank) + STEP
    return _encode(following) if following < BASE**WIDTH else between(rank, None)


def before(rank: str | None) -> str:
    if not rank:
        return FIRST
    preceding = _prefix(rank) - STEP
    return _encode(preceding) if preceding > 0 else between(None, rank)


def place(previous: str | None, following: str | None) -> str:
    """The rank of an item dropped between two neighbours (either may be missing)."""
    if previous and following:
        return between(previous, following)
    if previous:
        return after(previous)
    return before(following) if following else FIRST


def spread(count: int) -> list[str]:
    """`count` evenly spaced keys (initial order of existing items)."""
    step = BASE**WIDTH // (count + 1)
    return [_encode(step * (i + 1)) for i in range(count)]
