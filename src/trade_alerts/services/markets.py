import json
import logging

import redis
import requests
from fastapi import HTTPException

from trade_alerts.utils.log_sanitizer import redact_urls

logger = logging.getLogger(__name__)


def get_token_ids(slug: str) -> list[str]:
    try:
        response = requests.get(
            "https://gamma-api.polymarket.com/events",
            params={"slug": slug},
            timeout=4,
        )
        response.raise_for_status()
        events = response.json()
        if not events:
            return []
        token_ids = []
        for market in events[0].get("markets", []):
            tokens = market.get("clobTokenIds")
            if isinstance(tokens, str):
                tokens = json.loads(tokens)
            if isinstance(tokens, list):
                token_ids.extend(str(token) for token in tokens)
        return list(dict.fromkeys(token_ids))
    except (requests.RequestException, ValueError, AttributeError, TypeError, KeyError) as exc:
        logger.warning("Market lookup failed for %s: %s", slug, redact_urls(exc))
        raise HTTPException(status_code=502, detail="Market lookup failed.") from exc


def get_market_metadata(market: str, redis_client: redis.Redis | None) -> dict:
    question_key = f"meta:question:{market}"
    outcomes_hash_key = f"meta:outcomes:{market}"

    if redis_client is not None:
        try:
            # 1. Fetch both the question string and the outcomes hash in parallel pipelines
            pipe = redis_client.pipeline()
            pipe.get(question_key)
            pipe.hgetall(outcomes_hash_key)
            cached_question, cached_outcomes = pipe.execute()

            if cached_question and cached_outcomes:
                return {
                    "question": cached_question,
                    "outcomes": cached_outcomes,
                }
        except Exception as e:
            logger.warning("Redis metadata lookup failed: %s", redact_urls(e))

    # Fallback to Live REST API if cache miss occurs
    url = f"https://clob.polymarket.com/markets/{market}"
    try:
        response = requests.get(url, timeout=2.0)
        response.raise_for_status()
        data = response.json()
        question = data.get("question", "N/A")
        outcomes = {}
        for token in data.get("tokens", []):
            token_id = str(token.get("token_id"))
            outcomes[token_id] = token.get("outcome", "N/A")

        if redis_client is not None:
            try:
                # 2. Write the fresh data back using an atomic pipeline
                pipe = redis_client.pipeline()
                pipe.setex(question_key, 86400, question)
                pipe.delete(outcomes_hash_key) # Clear old mapping
                pipe.hset(outcomes_hash_key, mapping=outcomes)
                pipe.expire(outcomes_hash_key, 86400)
                pipe.execute()
            except Exception:
                pass

        return {"question": question, "outcomes": outcomes}
    except Exception:
        return {"question": "N/A", "outcomes": {}}
