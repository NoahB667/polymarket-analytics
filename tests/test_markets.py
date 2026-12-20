import json
from pathlib import Path
from unittest.mock import Mock

import pytest
import requests

from trade_alerts.services.market_target import parse_target
from trade_alerts.services.markets import GAMMA_API, MarketLookupError, resolve_markets

FIXTURES = Path(__file__).parent / "fixtures"
EVENT_URL = "https://polymarket.com/event/nba-2027-champion"
MARKET_SLUG = "will-atlanta-hawks-win-the-2027-nba-finals"


def response(status, data=None):
    result = requests.Response()
    result.status_code = status
    result._content = json.dumps(data).encode()
    return result


@pytest.fixture
def api(monkeypatch):
    fixture_data = {
        "markets": json.loads((FIXTURES / "gamma_market.json").read_text()),
        "events": json.loads((FIXTURES / "gamma_event.json").read_text()),
    }
    responses = {
        f"{GAMMA_API}/{resource}/slug/{data['slug']}": response(200, data)
        for resource, data in fixture_data.items()
    }
    request = Mock(side_effect=lambda url, **kwargs: responses.get(url, response(404)))
    monkeypatch.setattr(requests, "get", request)
    return fixture_data, request


@pytest.mark.parametrize(
    "target",
    [
        MARKET_SLUG,
        f"{EVENT_URL}/{MARKET_SLUG}",
        f"{EVENT_URL}?marketSlug={MARKET_SLUG}&utm_source=test",
        f"https://www.polymarket.com/market/{MARKET_SLUG}",
    ],
)
def test_direct_market_selection_uses_only_market_endpoint(api, target):
    data, request = api
    market, = resolve_markets(parse_target(target))
    assert market.slug == MARKET_SLUG
    assert market.condition_id == data["markets"]["conditionId"]
    assert market.outcomes == dict(zip(
        json.loads(data["markets"]["clobTokenIds"]), json.loads(data["markets"]["outcomes"])
    ))
    request.assert_called_once_with(
        f"{GAMMA_API}/markets/slug/{MARKET_SLUG}", timeout=(4, 6), allow_redirects=False
    )


def test_event_has_enough_markets_for_multiple_pages(api):
    markets = resolve_markets(parse_target(EVENT_URL))
    assert len(markets) == 10
    assert markets[0].slug == MARKET_SLUG


def test_plain_slug_falls_back_to_event_after_exact_market_miss(api):
    _, request = api
    assert len(resolve_markets(parse_target("nba-2027-champion"))) == 10
    assert [call.args[0] for call in request.call_args_list] == [
        f"{GAMMA_API}/markets/slug/nba-2027-champion",
        f"{GAMMA_API}/events/slug/nba-2027-champion",
    ]


def test_live_link_looks_up_the_event_even_if_the_main_market_shares_its_slug(api):
    data, request = api
    slug = "nfl-sea-phi-2026-12-19"
    main_market = {**data["markets"], "slug": slug}
    second_market = {**main_market, "slug": f"{slug}-second", "conditionId": "condition-2"}
    request.side_effect = [response(200, {"slug": slug, "markets": [main_market, second_market]})]

    markets = resolve_markets(parse_target(f"https://polymarket.com/live/nfl/{slug}"))

    assert [market.slug for market in markets] == [slug, second_market["slug"]]
    assert request.call_args.args[0] == f"{GAMMA_API}/events/slug/{slug}"
    request.assert_called_once()


def test_live_link_honors_explicit_market_selection(api):
    _, request = api
    url = f"https://polymarket.com/live/nfl/nfl-sea-phi-2026-12-19?marketSlug={MARKET_SLUG}"
    market, = resolve_markets(parse_target(url))
    assert market.slug == MARKET_SLUG
    assert request.call_args.args[0] == f"{GAMMA_API}/markets/slug/{MARKET_SLUG}"
    request.assert_called_once()


def test_single_market_event_and_invalid_mappings(api):
    data, request = api
    market = data["markets"]
    request.side_effect = None
    request.return_value = response(200, {
        "slug": "single-market-event",
        "markets": [
            market,
            {**market, "conditionId": "bad", "outcomes": '["Yes"]'},
            {**market, "conditionId": "disabled", "enableOrderBook": False},
            {**market, "conditionId": "closed", "closed": True},
            market,
        ],
    })
    result = resolve_markets(parse_target("https://polymarket.com/event/single-market-event"))
    assert [item.slug for item in result] == [MARKET_SLUG]


def test_unknown_input_and_explicit_market_miss(api):
    _, request = api
    assert resolve_markets(parse_target("no-such-slug")) == []
    assert request.call_count == 2
    request.reset_mock()
    assert resolve_markets(parse_target(f"{EVENT_URL}?marketSlug=no-such-market")) == []
    assert request.call_count == 1


@pytest.mark.parametrize("status", [302, 429, 500])
def test_api_failure_does_not_fall_back_to_event(api, status):
    _, request = api
    request.side_effect = None
    request.return_value = response(status)
    with pytest.raises(MarketLookupError):
        resolve_markets(parse_target("unknown"))
    assert request.call_count == 1


@pytest.mark.parametrize("target", [
    "https://polymarket.com.invalid/event/example",
    "https://polymarket.com/event/example?marketSlug=",
    "https://polymarket.com/event/example?marketSlug=a&marketSlug=b",
    "https://polymarket.com/event/example/path%2Fescape",
    "https://polymarket.com/live/nfl",
    "two words",
])
def test_bad_targets_are_rejected_before_http(api, target):
    _, request = api
    with pytest.raises(ValueError):
        parse_target(target)
    request.assert_not_called()
