"""Settings that come from the environment, plus the app's name."""

import os

# The app's name. It is the only place the backend spells it out (the
# frontend has its own, APP_NAME in web/static/js/config.js).
APP_NAME = "sankomanga"

# Used when the PORT environment variable is not set.
DEFAULT_PORT = 8080


def port() -> int:
    """The port the server listens on.

    Hosting platforms usually tell an app which port to use through the PORT
    environment variable, so we read that first and fall back to a default.
    """
    return int(os.environ.get("PORT") or DEFAULT_PORT)


def trusted_proxy_header() -> str:
    """The header that holds each visitor's real address, or "" if not set.

    Set with the TRUSTED_PROXY_HEADER environment variable (for example
    "X-Real-IP" on Railway). Behind a hosting provider's proxy, every
    request reaches us from the proxy, so the connection's own address is
    the proxy's, not the visitor's; the proxy passes the visitor's address
    in a header instead.

    Only set this when the app really runs behind a proxy that writes that
    header itself: anyone can send a made-up header straight to the app,
    which would let them pose as many different visitors.
    """
    return os.environ.get("TRUSTED_PROXY_HEADER", "")


def site_url() -> str:
    """The site's public address, like "https://sankomanga.up.railway.app".

    Link previews need it: the apps that show them want full addresses, not
    ones relative to the page. It never ends in "/".

    It's the SITE_URL environment variable when set (use that with your own
    domain). Otherwise, on Railway, it's the address Railway gave the app
    (RAILWAY_PUBLIC_DOMAIN, which Railway sets by itself). Otherwise
    (running locally) it's empty, and those addresses simply start with "/",
    which is fine on your own computer.
    """
    if url := os.environ.get("SITE_URL"):
        return url.removesuffix("/")
    if domain := os.environ.get("RAILWAY_PUBLIC_DOMAIN"):
        return "https://" + domain
    return ""
