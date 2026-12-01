"""One request/action per host invocation; exactly one JSON line on stdout.

``bilibili account`` asks Bilibili whether the login cookie in the ``DUBFLOW_BILIBILI_SESSDATA``
environment variable is a live login (the value never goes through the command line or the output).
"""

import argparse
import json
import os
import sys
from typing import TextIO

from .bilibili import Bilibili
from .douyin import Douyin
from .http import DiscoveryError, HttpClient
from .kuaishou import Kuaishou
from .skypixel import SkyPixel
from .youtube import FILTERS, YouTube


def _positive(value: str) -> int:
    try:
        number = int(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError("must be a positive integer") from error
    if number < 1:
        raise argparse.ArgumentTypeError("must be a positive integer")
    return number


SESSDATA_ENV = "DUBFLOW_BILIBILI_SESSDATA"


def _login_cookie(environ) -> str | None:
    """The SESSDATA value to check, or None when it is missing or could not be a cookie value."""
    value = (environ.get(SESSDATA_ENV) or "").strip()
    if not value or len(value) > 4096 or not value.isascii() or any(c in value for c in ";\r\n\t "):
        return None
    return value


def main(argv: list[str] | None = None, *, client: HttpClient | None = None,
         stdout: TextIO | None = None, environ=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("platform", choices=("douyin", "bilibili", "kuaishou", "youtube", "skypixel"))
    parser.add_argument("action", choices=("trends", "suggest", "popular", "ranking", "search", "creator", "media", "account"))
    parser.add_argument("--query")
    parser.add_argument("--page", type=_positive, default=1)
    parser.add_argument("--mid")
    # YouTube pages by continuation token and has its own quality filters.
    parser.add_argument("--cursor")
    parser.add_argument("--filter", choices=tuple(FILTERS), default="any")
    # SkyPixel "media": the video whose MP4 rendition to look up.
    parser.add_argument("--id")
    args = parser.parse_args(argv)
    if args.action in ("suggest", "search") and not (args.query and args.query.strip()):
        parser.error("--query is required for suggest/search")
    if args.action == "creator" and not args.mid:
        parser.error("--mid is required for creator")
    if args.action == "media" and not (args.platform == "skypixel" and args.id):
        parser.error("media needs skypixel and --id")
    if args.cursor is not None and args.platform != "youtube":
        parser.error("--cursor is only for youtube")
    if args.platform == "bilibili" and args.action == "creator":
        if not args.mid.isascii() or not args.mid.isdigit() or int(args.mid) < 1:
            parser.error("--mid must be a positive numeric Bilibili UID")
    sessdata = None
    if args.action == "account":
        if args.platform != "bilibili":
            parser.error("account is only for bilibili")
        sessdata = _login_cookie(os.environ if environ is None else environ)
        if sessdata is None:
            parser.error(f"account needs a login cookie in {SESSDATA_ENV}")
    adapter = {"douyin": Douyin, "bilibili": Bilibili, "kuaishou": Kuaishou, "youtube": YouTube, "skypixel": SkyPixel}[args.platform](client)
    try:
        if args.action == "account":
            page = None
            media = adapter.account(sessdata)
        elif args.action == "ranking":
            if not isinstance(adapter, Bilibili):
                raise DiscoveryError("UNSUPPORTED", "Ranking is only available for Bilibili.")
            page = adapter.ranking()
        elif args.action == "trends":
            page = adapter.trends()
        elif args.action == "suggest":
            page = adapter.suggest(args.query)
        elif args.action == "popular":
            page = adapter.popular(args.page)
        elif args.action == "search" and isinstance(adapter, YouTube):
            page = adapter.search(args.query, cursor=args.cursor, quality=args.filter)
        elif args.action == "search":
            page = adapter.search(args.query, args.page)
        elif args.action == "media":
            page = None
            media = adapter.media(args.id)
        else:
            page = adapter.creator(args.mid, args.page)
        result = {"ok": True, **page.to_dict()} if page is not None else {"ok": True, **media}
    except DiscoveryError as error:
        result = {"ok": False, "code": error.code, "message": error.message}
    except Exception as error:  # noqa: BLE001 - the host must always receive one JSON line.
        # A login check never echoes an error's text: it could carry the request.
        detail = "" if sessdata is not None else f": {str(error)[:200]}"
        result = {"ok": False, "code": "BAD_RESPONSE", "message": f"{type(error).__name__}{detail}"}
    # ASCII escapes also work under the Windows host's legacy stdout encoding.
    print(json.dumps(result, ensure_ascii=True, separators=(",", ":")), file=stdout or sys.stdout)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
