"""Pinned app-runtime helper for a provider-scoped in-memory cookie jar."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
from typing import Mapping

from .generic import SubprocessYtDlpRunner
from .materializer import _reject_links
from .pace import Pace, Paused, is_youtube
from .sessions import validated_session_headers
from .source_adapter import SourceError, SourceErrorCode



_SECRET_LINE = re.compile(r"cookie|authorization|token|sessdata|bili_jct", re.IGNORECASE)
_URL_QUERY = re.compile(r"(https?://[^\s?#'\"]+)[?#][^\s'\"]*")


def diagnostic_tail(stderr, limit: int = 1500) -> str:
    """The extractor's last stderr lines without URL queries or lines that mention credentials."""
    text = stderr.decode("utf-8", "replace") if isinstance(stderr, (bytes, bytearray)) else str(stderr or "")
    lines = [_URL_QUERY.sub(r"\1?<query>", line.strip()) for line in text.splitlines()
             if line.strip() and not _SECRET_LINE.search(line)]
    return " | ".join(lines)[-limit:]

class AuthenticatedYtDlpTransport:
    def __init__(self, *, runtime_root: str | Path, python: str | Path, helper: str | Path,
                 sdk_archive: str | Path, pins: Mapping[str, str], timeout_s: float = 180,
                 douyin_creator: str | Path | None = None, douyin_signer: str | Path | None = None,
                 extensions: Mapping | None = None, pace: Pace | None = None):
        self.root = Path(runtime_root)
        self.python, self.helper, self.sdk_archive = Path(python), Path(helper), Path(sdk_archive)
        self.paths = {"python": self.python, "helper": self.helper, "sdk_archive": self.sdk_archive}
        if (douyin_creator is None) != (douyin_signer is None):
            raise ValueError("both owned Douyin provider modules are required")
        if douyin_creator is not None:
            self.paths.update(douyin_creator=Path(douyin_creator), douyin_signer=Path(douyin_signer))
            if (self.paths["douyin_creator"] != self.helper.parent / "douyin/creator_native.py"
                    or self.paths["douyin_signer"] != self.helper.parent / "douyin/request_signature.py"):
                raise ValueError("Douyin modules must belong to the owned helper namespace")
        self.pins = dict(pins)
        # {"lib", "deno", "files": {bundle path: (sha256, size)}} from the verified inventory (ADR-0040).
        self.extensions = dict(extensions) if extensions is not None else None
        self.timeout_s = timeout_s
        self.pace = pace  # YouTube's turns and pauses (ADR-0079); None: not paced
        if not 0 < timeout_s <= 1800 or set(self.pins) != set(self.paths):
            raise ValueError("approved runtime/helper/SDK pins and bounded timeout are required")
        self.runner = SubprocessYtDlpRunner()
        self._verify()

    def _verify(self):
        try:
            if not self.root.is_absolute() or not self.root.is_dir():
                raise ValueError("invalid runtime")
            _reject_links(self.root)
            for key, path in self.paths.items():
                _reject_links(path)
                pin = self.pins[key]
                if not isinstance(pin, str) or not re.fullmatch(r"[0-9a-f]{64}", pin) or not path.is_absolute() or not path.is_file():
                    raise ValueError("missing producer pin")
                path.resolve().relative_to(self.root.resolve())
                before = path.stat()
                maximum = 1024 * 1024 if key in {"helper", "douyin_creator", "douyin_signer"} else 256 * 1024 * 1024
                if not 0 < before.st_size <= maximum:
                    raise ValueError("producer exceeds size budget")
                digest, count = hashlib.sha256(), 0
                with path.open("rb") as stream:
                    for chunk in iter(lambda: stream.read(64 * 1024), b""):
                        count += len(chunk)
                        if count > maximum:
                            raise ValueError("producer grew")
                        digest.update(chunk)
                after = path.stat()
                if digest.hexdigest() != pin or (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
                    raise ValueError("producer mismatch")
            if self.extensions is not None:
                self._verify_extensions()
        except Exception as error:
            raise SourceError(SourceErrorCode.UNSUPPORTED, "authenticated extractor runtime verification failed", action="repair_runtime") from error

    def _verify_extensions(self):
        """Each pinned file unchanged, and no file beside them that the extractor could import or run."""
        files = self.extensions["files"]
        expected = {(self.root / name).resolve() for name in files}
        for folder in (Path(self.extensions["lib"]), Path(self.extensions["deno"]).parent):
            _reject_links(folder)
            folder.resolve().relative_to(self.root.resolve())
            for path in folder.rglob("*"):
                _reject_links(path)
                if path.is_file() and path.resolve() not in expected:
                    raise ValueError("unpinned file beside the extractor extensions")
        for name, (pin, size) in files.items():
            path = self.root / name
            _reject_links(path)
            if not path.is_file() or path.stat().st_size != size:
                raise ValueError("extension file changed")
            digest = hashlib.sha256()
            with path.open("rb") as stream:
                for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                    digest.update(chunk)
            if digest.hexdigest() != pin:
                raise ValueError("extension file changed")

    def inspect_url(self, url: str, *, provider_id: str, headers: Mapping[str, str] | None = None):
        request = {"schema_version": 1, "provider_id": provider_id, "url": url,
                   "headers": validated_session_headers(headers, provider=provider_id) if headers else {}}
        return self._invoke(request, provider_id=provider_id)

    def health_check(self, *, expected_sdk_version: str):
        result = self._invoke({"schema_version": 1, "operation": "health_check"})
        try:
            if (result.get("schema_version") != 1 or result.get("sdk_version") != expected_sdk_version
                or result.get("isolated") is not True or result.get("no_site") is not True
                or Path(result["python_executable"]).resolve() != self.python.resolve()):
                raise ValueError("native producer health mismatch")
        except (KeyError, TypeError, ValueError):
            raise SourceError(SourceErrorCode.UNSUPPORTED, "source runtime health identity mismatch", action="repair_runtime") from None
        return result

    def enumerate_url(self, url: str, *, provider_id: str, offset: int, page_size: int,
                      headers: Mapping[str, str] | None = None):
        if type(offset) is not int or not 0 <= offset < 10000 or type(page_size) is not int or not 1 <= page_size <= 100:
            raise SourceError(SourceErrorCode.INVALID_INPUT, "invalid channel page bounds", provider_id=provider_id)
        return self._invoke({"schema_version": 1, "operation": "enumerate", "provider_id": provider_id,
            "url": url, "offset": offset, "page_size": page_size,
            "headers": validated_session_headers(headers, provider=provider_id) if headers else {}}, provider_id=provider_id)

    def _invoke(self, request: dict, *, provider_id: str | None = None):
        self._verify()
        pace = self.pace if self.pace is not None and is_youtube(str(request.get("url") or "")) else None
        if pace is not None:
            try:
                pace.wait_turn()
            except Paused as pause:
                error = SourceError(SourceErrorCode.RATE_LIMITED, "YouTube refused earlier and is being left alone for now",
                                    provider_id=provider_id, retryable=False, action="retry_later")
                error.add_note(str(pause))
                raise error from None
        payload = json.dumps(request, ensure_ascii=True).encode("utf-8")
        code, stdout, stderr = self.runner.run_with_input(
            [str(self.python), "-I", "-S", "-B", str(self.helper), str(self.sdk_archive),
             *((str(self.extensions["lib"]), str(self.extensions["deno"])) if self.extensions is not None else ())],
            timeout_s=self.timeout_s, stdin_bytes=payload,
        )
        if pace is not None:
            if code == 3:
                pace.refused()
            elif not code:
                pace.answered()
        if code:
            # 8: the helper's egress guard refused a non-public peer (#884): not retryable, the link itself is refused.
            # 9: a configured network proxy is in use and the helper refused before any request (#884 interim). The
            # link is fine, so it gets its own code: the desktop picks its message from the code alone.
            codes = {2: SourceErrorCode.AUTH_REQUIRED, 3: SourceErrorCode.RATE_LIMITED,
                     4: SourceErrorCode.NOT_FOUND, 5: SourceErrorCode.SOURCE_CHANGED, 7: SourceErrorCode.UNSUPPORTED,
                     8: SourceErrorCode.INVALID_INPUT, 9: SourceErrorCode.PROXY_UNSUPPORTED}
            error_code = codes.get(code, SourceErrorCode.NETWORK)
            if code == 9:
                error = SourceError(error_code, "a configured network proxy is in use; DubFlow cannot validate the address "
                    "the proxy connects to, so proxied source access is refused until the proxy is turned off (#884)",
                    provider_id=provider_id, retryable=False, action="disable_proxy")
            else:
                error = SourceError(error_code, "authenticated provider inspection failed", provider_id=provider_id,
                    retryable=code == 6 or code == 3 and pace is None, action="authenticate" if code == 2 else "retry_with_changed_conditions" if code in {3, 6} else None)
            detail = diagnostic_tail(stderr)
            if detail:
                # Only the worker's local error log (and the user's report) sees this note, never the wire.
                error.add_note(f"extractor exit {code}: {detail}")
            raise error
        try:
            value = json.loads(stdout)
            if not isinstance(value, dict):
                raise ValueError("invalid metadata")
            return value
        except (ValueError, TypeError) as error:
            raise SourceError(SourceErrorCode.SOURCE_CHANGED, "authenticated extractor returned invalid metadata", provider_id=provider_id) from error

    def enumerate_douyin_page(self, url: str, *, position: int, page_size: int,
                             headers: Mapping[str, str] | None = None):
        if (type(position) is not int or not 0 <= position <= 2**63 - 1
                or type(page_size) is not int or not 1 <= page_size <= 20):
            raise SourceError(SourceErrorCode.INVALID_INPUT, "invalid Douyin creator page bounds", provider_id="douyin")
        if not {"douyin_creator", "douyin_signer"}.issubset(self.paths):
            raise SourceError(SourceErrorCode.UNSUPPORTED, "owned Douyin creator backend is not installed", provider_id="douyin")
        return self._invoke({"schema_version": 1, "operation": "douyin_creator", "provider_id": "douyin",
            "url": url, "position": position, "page_size": page_size,
            "headers": validated_session_headers(headers, provider="douyin") if headers else {},
            "douyin_modules": {"creator": self.pins["douyin_creator"], "signature": self.pins["douyin_signer"]}}, provider_id="douyin")
