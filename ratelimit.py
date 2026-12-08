"""Rate limiting: a token bucket, and a limit per visitor.

A note on safety: the server runs every request on one thread, taking turns
at each `await` (that's what async means). None of the functions here
`await`, so each one runs from start to finish without another request
cutting in. That's why, unlike the Go version, they need no locks.
"""

import ipaddress
import logging
import math
import time

from fastapi import Request

import config
from logs import log

# Per-visitor limits. These protect us (and our shared AniList allowance)
# from any single visitor sending too many requests, e.g. a script. Someone
# pressing Enter on searches and clicking through title pages never gets
# close.
PER_IP_PER_MINUTE = 30
PER_IP_BURST = 10

# How many visitors we remember at once (roughly 200 bytes each, so a few
# MB at most).
MAX_TRACKED_IPS = 10_000

# Visitors not seen for this long are forgotten. Forgetting them loses
# nothing: after 20 seconds of quiet their bucket would be full again
# anyway, exactly like a brand-new visitor's.
IP_IDLE_SECONDS = 5 * 60

# How often we look for idle visitors to forget.
IP_CLEANUP_SECONDS = 60


class TokenBucket:
    """A classic way to limit how often something happens.

    Picture a bucket that holds up to `capacity` tokens and is refilled at a
    steady rate. Each action takes one token. When the bucket is empty, the
    action has to wait for the next token (or is refused). This allows short
    bursts (up to capacity) while keeping the long-run average at the refill
    rate.

    In the worst case, a full bucket is used up and then every refilled
    token is used too, so the most actions in any one minute is
    capacity + per_minute. Keep that sum under the real limit.

    Times are in seconds, from time.monotonic() (a clock that never jumps
    when the computer's date and time are changed).
    """

    def __init__(self, capacity: int, per_minute: float, now: float):
        self.capacity = capacity
        self.per_second = per_minute / 60
        self.tokens = float(capacity)  # starts full; can dip below 0, see reserve
        self.updated = now

    def refill(self, now: float) -> None:
        """Adds the tokens earned since the last update, up to capacity.

        Instead of a timer adding tokens in the background, we work out how
        many have "dripped in" whenever the bucket is used. Same result, less
        code.
        """
        elapsed = now - self.updated
        if elapsed <= 0:
            return
        self.tokens = min(self.capacity, self.tokens + elapsed * self.per_second)
        self.updated = now

    def reserve(self, now: float, max_wait: float) -> tuple[float, bool]:
        """Takes one token if one is available now, or will be within max_wait.

        Returns (wait, ok): how long the caller must wait before acting
        (0 means right away), and whether a token was taken. If the wait
        would be longer than max_wait, nothing is taken, ok is False, and
        wait says how long the caller would have had to wait (useful for a
        Retry-After header).
        """
        self.refill(now)

        if self.tokens >= 1:
            self.tokens -= 1
            return 0.0, True

        wait = (1 - self.tokens) / self.per_second
        if wait > max_wait:
            return wait, False

        # Take the token now, even though it hasn't arrived yet. The count goes
        # below zero, so the next caller sees it's taken and waits even longer.
        self.tokens -= 1
        return wait, True


def retry_after_seconds(wait: float) -> int:
    """A wait as whole seconds for a Retry-After header, rounded up.

    A 0.2s wait becomes 1, and it's never 0.
    """
    # round(..., 6) first, so 2.9999999 seconds of floating-point maths
    # counts as 3, not 4.
    return max(math.ceil(round(wait, 6)), 1)


class Visitor:
    """One visitor's bucket, plus when we last saw them."""

    def __init__(self, bucket: TokenBucket, last_seen: float):
        self.bucket = bucket
        self.last_seen = last_seen


class IPLimiter:
    """Gives every visitor (by IP address) their own token bucket."""

    def __init__(self, now=time.monotonic):
        # now is replaceable so tests can control time.
        self.now = now
        self.visitors: dict[str, Visitor] = {}
        self.max_visitors = MAX_TRACKED_IPS
        self.last_cleanup = now()
        # The header holding each visitor's real address when the app runs
        # behind a hosting provider's proxy ("" when it doesn't).
        self.proxy_header = config.trusted_proxy_header()

    def allow(self, key: str) -> tuple[bool, float]:
        """Whether the visitor identified by key may make a request now.

        Returns (ok, retry_after): if not ok, retry_after says how many
        seconds until they may.
        """
        now = self.now()
        if now - self.last_cleanup >= IP_CLEANUP_SECONDS:
            self.forget_idle(now)

        visitor = self.visitors.get(key)
        if visitor is None:
            if len(self.visitors) >= self.max_visitors:
                self.forget_idle(now)
            if len(self.visitors) >= self.max_visitors:
                # We're tracking as many visitors as we allow and none are
                # idle: likely an attack from very many addresses. Let this
                # one through untracked rather than locking out real people;
                # our AniList limiter (anilist.py) still keeps AniList safe.
                log(logging.WARNING, "per-IP limiter is full; allowing an untracked visitor",
                    tracked=len(self.visitors))
                return True, 0.0
            visitor = Visitor(TokenBucket(PER_IP_BURST, PER_IP_PER_MINUTE, now), now)
            self.visitors[key] = visitor

        visitor.last_seen = now
        wait, ok = visitor.bucket.reserve(now, max_wait=0)  # never wait: answer right away
        return ok, wait

    def forget_idle(self, now: float) -> None:
        """Removes visitors we haven't seen for IP_IDLE_SECONDS."""
        self.visitors = {
            key: visitor for key, visitor in self.visitors.items()
            if now - visitor.last_seen < IP_IDLE_SECONDS
        }
        self.last_cleanup = now


def client_key(request: Request, proxy_header: str) -> str:
    """Which "visitor" a request comes from.

    IPv4 addresses are used as they are. IPv6 addresses are grouped by their
    first half (the "/64"): a single home connection is usually given a
    whole /64 block (billions of billions of addresses), so limiting each
    IPv6 address separately would be trivial to get around.
    """
    host = client_address(request, proxy_header)

    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return host  # not an IP address; use it as is

    if address.version == 6:
        # An IPv4 address written in IPv6 form (::ffff:1.2.3.4) is treated
        # like any other IPv4 visitor.
        if address.ipv4_mapped:
            return str(address.ipv4_mapped)
        return str(ipaddress.ip_network(f"{address}/64", strict=False))  # e.g. "2001:db8:1:2::/64"
    return str(address)


def client_address(request: Request, proxy_header: str) -> str:
    """The address a request comes from.

    Behind a hosting provider's proxy (proxy_header set), that's the address
    the proxy writes into proxy_header. A header like X-Forwarded-For can
    list several addresses ("visitor, proxy1, proxy2"); the first is the
    visitor. If the header is missing or doesn't hold a valid address, it
    falls back to the connection's own address, so a request is never left
    without one.

    Otherwise (proxy_header empty, e.g. when running locally) it's simply
    the address of whoever connected.
    """
    if proxy_header:
        first = request.headers.get(proxy_header, "").split(",")[0].strip()
        try:
            ipaddress.ip_address(first)
            return first
        except ValueError:
            pass
    return request.client.host if request.client else ""
