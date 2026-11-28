"""
Async per-user fixed-window rate limiter backed by Redis.

Key pattern:  rl:{user_id}:{bucket}
where bucket = current_epoch_seconds // window_seconds

Uses a Redis pipeline so INCR + EXPIRE are atomic — a key can never
lose its TTL and permanently lock out a user.
"""

import time

import redis.asyncio as aioredis
from fastapi import HTTPException, status

from app.core.config import settings

_redis: aioredis.Redis | None = None


def get_redis() -> aioredis.Redis:
    """Return (and lazily create) the async Redis client."""
    global _redis
    if _redis is None:
        _redis = aioredis.from_url(
            settings.REDIS_URL, decode_responses=True
        )
    return _redis


async def close_redis() -> None:
    """Cleanly shut down the Redis connection."""
    global _redis
    if _redis is not None:
        await _redis.aclose()
        _redis = None


async def check_rate_limit(
    user_id: str,
    *,
    limit: int = 20,
    window_seconds: int = 60,
) -> None:
    """Increment the counter for *user_id* in the current window.

    Raises HTTP 429 if the user has exceeded *limit* requests inside
    the current *window_seconds* window.
    """
    r = get_redis()
    bucket = int(time.time()) // window_seconds
    key = f"rl:{user_id}:{bucket}"

    async with r.pipeline(transaction=True) as pipe:
        pipe.incr(key)
        pipe.expire(key, window_seconds + 1)  # +1s grace
        results = await pipe.execute()

    current_count = results[0]
    if current_count > limit:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Rate limit exceeded. Please wait and try again.",
        )
