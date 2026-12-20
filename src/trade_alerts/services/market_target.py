"""Parse Polymarket links and slugs into lookup targets."""

import re
from dataclasses import dataclass
from typing import Literal
from urllib.parse import parse_qs, unquote, urlsplit

SLUG = re.compile(r"[a-z0-9][a-z0-9_-]*", re.IGNORECASE | re.ASCII)


@dataclass(frozen=True)
class MarketTarget:
    slug: str
    kind: Literal["slug", "market", "event"]


def is_valid_slug(value: object) -> bool:
    return isinstance(value, str) and len(value) <= 200 and SLUG.fullmatch(value) is not None


def parse_target(text: str) -> MarketTarget:
    """Identify a market, event, or unresolved slug without making a network request."""
    text = text.strip()
    if is_valid_slug(text):
        return MarketTarget(text.lower(), "slug")

    if text.lower().startswith(("polymarket.com/", "www.polymarket.com/")):
        text = "https://" + text
    error = ValueError("Enter a Polymarket market or event link, or a slug.")
    try:
        url = urlsplit(text)
    except ValueError:
        raise error from None
    if url.scheme not in ("http", "https") or url.netloc.lower() not in (
        "polymarket.com", "www.polymarket.com"
    ):
        raise error
    parts = [unquote(part) for part in url.path.strip("/").split("/")]
    if len(parts) not in (2, 3) or not all(is_valid_slug(part) for part in parts[1:]):
        raise error
    selected = parse_qs(url.query, keep_blank_values=True).get("marketSlug")

    # Normalize /live/<league>/<event> to the same shape as /event/<event>.
    if parts[0] == "live" and len(parts) == 3:
        parts = ["event", parts[2]]
    page, slug, *child_market = parts
    if page == "event":
        if selected is not None:
            if len(selected) != 1 or not is_valid_slug(selected[0]):
                raise error
            return MarketTarget(selected[0].lower(), "market")
        if child_market:
            return MarketTarget(child_market[0].lower(), "market")
        return MarketTarget(slug.lower(), "event")
    if page == "market" and not child_market and selected is None:
        return MarketTarget(slug.lower(), "market")
    raise error
