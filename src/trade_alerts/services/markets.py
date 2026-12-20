"""Resolve market targets through the Polymarket Gamma API."""

import json

import requests

from trade_alerts.domain import MarketDetails
from trade_alerts.services.market_target import MarketTarget, is_valid_slug

GAMMA_API = "https://gamma-api.polymarket.com"


class MarketLookupError(RuntimeError):
    """Gamma could not complete a market lookup."""


def resolve_markets(target: MarketTarget) -> list[MarketDetails]:
    """Resolve a target to trackable markets. Only a missing market permits slug fallback."""
    if target.kind != "event":
        data = _get_by_slug("markets", target.slug)
        if data is not None:
            market = _parse_trackable_market(data)
            return [market] if market else []
        if target.kind == "market":
            return []

    return _resolve_event(target.slug)


def _resolve_event(slug: str) -> list[MarketDetails]:
    event = _get_by_slug("events", slug)
    if event is None:
        return []
    children = event.get("markets")
    if not isinstance(children, list):
        raise MarketLookupError("Unexpected market list from Polymarket.")
    markets = {}
    for child in children:
        market = _parse_trackable_market(child)
        if market is not None:
            markets.setdefault(market.condition_id, market)
    return list(markets.values())


def _get_by_slug(resource: str, slug: str) -> dict | None:
    try:
        response = requests.get(
            f"{GAMMA_API}/{resource}/slug/{slug}", timeout=(4, 6), allow_redirects=False
        )
        if response.status_code == 404:
            return None
        response.raise_for_status()
        if response.status_code != 200:
            raise MarketLookupError("Unexpected status from Polymarket.")
        data = response.json()
    except (requests.RequestException, ValueError) as exc:
        raise MarketLookupError("Polymarket lookup failed.") from exc
    if not isinstance(data, dict) or data.get("slug") != slug:
        raise MarketLookupError("Unexpected response from Polymarket.")
    return data


def _decode_string_list(value: object) -> list[str]:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return []
    if not isinstance(value, list) or not all(isinstance(item, str) and item.strip() for item in value):
        return []
    return value


def _parse_trackable_market(data: object) -> MarketDetails | None:
    if not isinstance(data, dict) or data.get("enableOrderBook") is not True:
        return None
    if data.get("closed") or data.get("archived") or data.get("active") is False:
        return None

    condition_id = data.get("conditionId")
    slug = data.get("slug")
    question = data.get("question")
    if (
        not isinstance(condition_id, str) or not condition_id.strip() or len(condition_id) > 66
        or not is_valid_slug(slug) or not isinstance(question, str) or not question.strip()
    ):
        return None

    assets = _decode_string_list(data.get("clobTokenIds"))
    labels = _decode_string_list(data.get("outcomes"))
    if len(assets) < 2 or len(assets) != len(labels) or len(set(assets)) != len(assets):
        return None
    return MarketDetails(condition_id, slug, question, dict(zip(assets, labels)))
