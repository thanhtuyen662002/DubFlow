"""Fixed request rules for public media CDNs that refuse plain requests (#982).

Xinpianchang's CDN (``*.xpccdn.com``) serves its signed MP4 links only to a
request that carries the site's Referer **and** a byte Range: a plain GET of
the whole file is refused with 403, ``Range: bytes=0-`` gets the whole file as
206. The rules are fixed per host suffix: a URL never chooses a value, and no
cookie or authorization is ever added. Such links are inspected directly
(yt-dlp's generic extractor makes the plain GET the CDN refuses).
"""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import urlsplit


@dataclass(frozen=True)
class SiteRule:
    referer: str
    # Ask for "bytes=0-" when the caller asks for no range.
    range_only: bool


RULES = {"xpccdn.com": SiteRule("https://www.xinpianchang.com/", True)}


# YouTube's media servers send a whole file at a trickle and drop it on the way; players ask for one stretch after
# another, and so does DubFlow, over a single connection (#1335).
RANGED_HOSTS = ("googlevideo.com",)


def _https_host(url: str) -> str | None:
    try:
        parts = urlsplit(url)
        host = (parts.hostname or "").lower().rstrip(".")
    except ValueError:
        return None
    return host if parts.scheme == "https" else None


def _on(host: str | None, suffix: str) -> bool:
    return host is not None and (host == suffix or host.endswith("." + suffix))


def rule_for(url: str) -> SiteRule | None:
    """The rule of a public media URL's host, or None."""
    host = _https_host(url)
    return next((rule for suffix, rule in RULES.items() if _on(host, suffix)), None)


def wants_ranges(url: str) -> bool:
    """Whether this media host is read in bounded ranges from the first request."""
    host = _https_host(url)
    return any(_on(host, suffix) for suffix in RANGED_HOSTS)


__all__ = ["RANGED_HOSTS", "RULES", "SiteRule", "rule_for", "wants_ranges"]
