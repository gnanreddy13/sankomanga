"""Tests for ratelimit.py."""

import pytest
from starlette.requests import Request

from conftest import FakeSource, assert_json
from ratelimit import (IP_IDLE_SECONDS, MAX_TRACKED_IPS, PER_IP_BURST, IPLimiter, TokenBucket,
                       client_key, retry_after_seconds)


def test_token_bucket_burst_then_refill(clock):
    bucket = TokenBucket(5, 20, clock.now())  # 20/min = one token every 3s

    # A full bucket allows a burst of 5 right away.
    for _ in range(5):
        assert bucket.reserve(clock.now(), 0) == (0, True)

    # The 6th must wait 3s for the next token; with max_wait 0 it's refused.
    wait, ok = bucket.reserve(clock.now(), 0)
    assert ok is False
    assert wait == pytest.approx(3)

    # 3 seconds later, one token has dripped back in.
    clock.advance(3)
    assert bucket.reserve(clock.now(), 0)[1] is True


def test_token_bucket_never_holds_more_than_capacity(clock):
    bucket = TokenBucket(5, 20, clock.now())

    clock.advance(3600)  # a long quiet spell must not save up 1,200 tokens

    for _ in range(5):
        bucket.reserve(clock.now(), 0)
    assert bucket.reserve(clock.now(), 0)[1] is False


def test_token_bucket_reserve_ahead(clock):
    bucket = TokenBucket(1, 20, clock.now())
    bucket.reserve(clock.now(), 0)  # empty the bucket

    # The next token is 3s away, within max_wait: reserved, wait 3s.
    wait, ok = bucket.reserve(clock.now(), 3)
    assert ok is True
    assert wait == pytest.approx(3)

    # The one after that is 6s away, past max_wait: refused, nothing taken.
    wait, ok = bucket.reserve(clock.now(), 3)
    assert ok is False
    assert wait == pytest.approx(6)

    # Since the refused call took nothing, 6s later a token is available now.
    clock.advance(6)
    assert bucket.reserve(clock.now(), 0) == (0, True)


@pytest.mark.parametrize("wait, want", [
    (0, 1),  # never tell a client "retry after 0"
    (0.2, 1),
    (3, 3),
    (3.001, 4),  # rounds up
    (2.9999999999, 3),  # floating-point maths noise doesn't round up
    (60, 60),
])
def test_retry_after_seconds(wait, want):
    assert retry_after_seconds(wait) == want


def ip_limiter(clock, max_visitors=MAX_TRACKED_IPS) -> IPLimiter:
    """A per-visitor limiter with a fake clock."""
    limiter = IPLimiter(now=clock.now)
    limiter.max_visitors = max_visitors
    return limiter


def test_ip_limiter_burst_and_refill(clock):
    limiter = ip_limiter(clock)

    for _ in range(PER_IP_BURST):
        assert limiter.allow("192.0.2.1")[0] is True

    ok, wait = limiter.allow("192.0.2.1")
    assert ok is False
    assert wait == pytest.approx(2)  # 30/min = one every 2s

    # Another visitor is not affected.
    assert limiter.allow("192.0.2.2")[0] is True

    clock.advance(2)
    assert limiter.allow("192.0.2.1")[0] is True


def test_ip_limiter_forgets_idle_visitors(clock):
    limiter = ip_limiter(clock)

    limiter.allow("192.0.2.1")
    clock.advance(IP_IDLE_SECONDS)
    limiter.allow("192.0.2.2")  # cleanup is due, so 192.0.2.1 is forgotten

    assert list(limiter.visitors) == ["192.0.2.2"]


def test_ip_limiter_when_full(clock, caplog):
    limiter = ip_limiter(clock, max_visitors=2)

    limiter.allow("a")
    clock.advance(30)
    limiter.allow("b")

    # Full, and nobody is idle: a new visitor is let through, untracked.
    assert limiter.allow("c")[0] is True
    assert "c" not in limiter.visitors
    assert len(limiter.visitors) == 2
    assert "per-IP limiter is full" in caplog.text

    # Once "a" has gone idle, a new visitor takes its place and is tracked.
    clock.advance(IP_IDLE_SECONDS - 30)
    limiter.allow("d")
    assert "d" in limiter.visitors
    assert "a" not in limiter.visitors


def fake_request(client_host: str, headers: dict | None = None) -> Request:
    """A request as the server would see it, without sending one."""
    return Request({
        "type": "http",
        "client": (client_host, 1234),
        "headers": [(name.lower().encode(), value.encode()) for name, value in (headers or {}).items()],
    })


@pytest.mark.parametrize("address, want", [
    ("192.0.2.1", "192.0.2.1"),
    # Two addresses in the same IPv6 /64 count as one visitor...
    ("2001:db8:1:2:aaaa::1", "2001:db8:1:2::/64"),
    ("2001:db8:1:2:bbbb::9", "2001:db8:1:2::/64"),
    # ...but a different /64 is a different visitor.
    ("2001:db8:1:3::1", "2001:db8:1:3::/64"),
    # IPv4 written in IPv6 form is treated as plain IPv4.
    ("::ffff:192.0.2.1", "192.0.2.1"),
    # Not an IP address at all: used as is.
    ("not-an-address", "not-an-address"),
])
def test_client_key(address, want):
    assert client_key(fake_request(address), "") == want


@pytest.mark.parametrize("header, want", [
    pytest.param("203.0.113.7", "203.0.113.7", id="visitor's address"),
    pytest.param("203.0.113.7, 10.0.0.2", "203.0.113.7", id="first of a list is the visitor"),
    pytest.param("  203.0.113.7 ", "203.0.113.7", id="spaces are ignored"),
    pytest.param("2001:db8:1:2::5", "2001:db8:1:2::/64", id="IPv6 grouped by /64 as usual"),
    # Missing or nonsense values fall back to the connection's address.
    pytest.param(None, "10.0.0.1", id="header missing"),
    pytest.param("hello", "10.0.0.1", id="not an address"),
])
def test_client_key_behind_proxy(header, want):
    """Behind a proxy, visitors are told apart by the address in the proxy's
    header, not by the proxy's own address (which every request shares)."""
    headers = {"X-Real-IP": header} if header is not None else {}
    assert client_key(fake_request("10.0.0.1", headers), "X-Real-IP") == want


def test_client_key_ignores_header_without_proxy():
    """With no proxy header configured (running locally, or a host without a
    proxy), a made-up header can't change who a visitor counts as."""
    request = fake_request("192.0.2.1", {"X-Real-IP": "203.0.113.7"})
    assert client_key(request, "") == "192.0.2.1"


def test_routes_per_ip_limit():
    """The limit, through the whole app."""
    from fastapi.testclient import TestClient

    from main import create_app

    app = create_app(FakeSource())
    visitor = TestClient(app, client=("192.0.2.1", 1000))
    other_visitor = TestClient(app, client=("192.0.2.2", 1000))

    # Search and title pages share one allowance.
    for i in range(PER_IP_BURST):
        path = "/api/manga/1" if i % 2 else "/api/search?q=x"
        assert visitor.get(path).status_code == 200

    response = visitor.get("/api/manga/1")
    assert_json(response, 429, '{"error":"too many requests, try again shortly"}')
    assert response.headers["Retry-After"] == "2"
    assert response.headers["Cache-Control"] == "no-store"

    # Health checks are never limited, and other visitors are unaffected.
    assert visitor.get("/api/health").status_code == 200
    assert other_visitor.get("/api/search?q=x").status_code == 200
