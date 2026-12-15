import redis

from trade_alerts.config import REDIS_URL

# Single, shared Redis client connection instance
r = redis.from_url(REDIS_URL, decode_responses=True)
