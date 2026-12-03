"""When a connection is fetched again (plan 2.3, 3.2): the cache time, the backoff after errors and the jitter. Pure."""

import random
from datetime import timedelta

MAX_BACKOFF_MINUTES = 6 * 60
MIN_CACHE_MINUTES, MAX_CACHE_MINUTES = 1, 1440
JITTER = 0.1  # up to this share of the wait is added, so many connections do not fetch in the same second
MIN_GAP_SECONDS = 15  # the per-connection minimum interval: no fetch within this time of the last attempt


def clamp_cache(minutes):
	"""`cache_minutes` of a connection kept inside its limits (an empty value means the default 5)."""
	return min(max(int(minutes or 5), MIN_CACHE_MINUTES), MAX_CACHE_MINUTES)


def wait_minutes(cache_minutes, errors):
	"""Minutes until the next fetch: the cache time, doubled for each error in a row up to `MAX_BACKOFF_MINUTES`."""
	base = clamp_cache(cache_minutes)
	if errors <= 0:
		return base
	return min(base * 2 ** min(errors, 12), max(MAX_BACKOFF_MINUTES, base))


def next_refresh(now, cache_minutes, errors, rand=random.random):
	"""The time of the next fetch: `now` plus `wait_minutes` plus up to `JITTER` of it. `rand` gives 0 to 1 (a test)."""
	wait = wait_minutes(cache_minutes, errors)
	return now + timedelta(minutes=wait) + timedelta(minutes=wait * JITTER * rand())


def recently_tried(now, last_attempt):
	"""Whether the last attempt is so recent that the minimum interval forbids another fetch."""
	return last_attempt is not None and now - last_attempt < timedelta(seconds=MIN_GAP_SECONDS)
