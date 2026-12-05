"""ElevenLabs voices straight from ElevenLabs, with the user's own ElevenLabs key.

The same voices, settings and audio cache as the Vibi.pro voices (``vibi.py``), but the calls go to
``https://api.elevenlabs.io`` (https://elevenlabs.io/docs/api-reference):

* ``xi-api-key`` on every call;
* speech is synchronous: ``POST /v1/text-to-speech/{voice_id}?output_format=mp3_44100_128`` answers with the MP3;
* ``language_code`` enforces the language on models that take it, not on Multilingual v2 (which has no Vietnamese);
* a voice from the shared library may first have to be added to the account
  (``POST /v1/voices/add/{public_owner_id}/{voice_id}``). ``speak`` does that once when ElevenLabs refuses the voice
  and its owner is known, then reads with the voice it was given;
* errors come as ``{"detail": {"code", "message", ...}}``: 401 key, 402 credits, 403 access, 404 voice, 429 limits.

``ElevenLabsClient`` answers the same calls as ``VibiClient`` (``me``, ``models``, ``voices``, ``speak``,
``download``), so ``VibiSpeaker``, the dubbing engine and the desktop's calls drive either one.
"""
from __future__ import annotations

import json
import re
import time
from typing import Any, Callable, Mapping
import urllib.error
import urllib.parse
import urllib.request

from .vibi import (FALLBACK_MODELS, MAX_AUDIO_BYTES, MAX_JSON_BYTES, MAX_TEXT, REQUEST_TIMEOUT, RETRIES, VibiError, VoiceSettings,
                   _eleven_voice, _https, _text_of, credit_rate)

BASE_URL = "https://api.elevenlabs.io"
KEY_PAGE = "https://elevenlabs.io/app/settings/api-keys"
KEY_ENV = "DUBFLOW_ELEVENLABS_KEY"
OUTPUT_FORMAT = "mp3_44100_128"
SOURCES = ("shared", "default", "mine")
# Models that take no language_code (https://elevenlabs.io/docs/api-reference/text-to-speech/convert).
NO_LANGUAGE_CODE = frozenset({"eleven_multilingual_v2", "eleven_multilingual_v1", "eleven_monolingual_v1"})
LIST_PAGES = 5
_ID = re.compile(r"[A-Za-z0-9]{1,128}")


def _detail(body: bytes) -> tuple[str, str]:
    try:
        value = json.loads(body.decode("utf-8", "replace"))
    except ValueError:
        return "", ""
    detail = value.get("detail") if isinstance(value, dict) else None
    if isinstance(detail, str):
        return "", " ".join(detail.split())[:200]
    if not isinstance(detail, dict):
        return "", ""
    code = str(detail.get("code") or detail.get("status") or "")[:60]
    return code, " ".join(str(detail.get("message") or "").split())[:200]


def http_error(status: int, body: bytes) -> VibiError:
    code, text = _detail(body)
    said = f": {text}" if text else ""
    if status == 402 or "quota" in code or code == "insufficient_credits":
        return VibiError("NO_CREDITS", "Tài khoản ElevenLabs đã hết credit của kỳ này; hãy nạp thêm hoặc chờ kỳ mới rồi thử lại")
    if status == 401:
        return VibiError("KEY_INVALID", "Khóa ElevenLabs không đúng hoặc đã bị thu hồi; hãy dán lại khóa trong Cài đặt › Giọng đọc")
    if status == 403:
        if code == "voice_access_denied":
            return VibiError("VOICE_DENIED", f"ElevenLabs không cho tài khoản này dùng giọng này{said}")
        if code in ("subscription_required", "feature_not_available"):
            return VibiError("PLAN", "Gói ElevenLabs hiện tại không dùng được việc này qua API (gói miễn phí không dùng được giọng "
                                     f"Thư viện); hãy chọn giọng Mặc định hoặc nâng gói{said}")
        return VibiError("FORBIDDEN", "Khóa ElevenLabs không có quyền cho việc này; khi tạo khóa hãy cho phép Text to Speech, "
                                      f"Voices và User{said}")
    if status == 404:
        return VibiError("NOT_FOUND", f"ElevenLabs không tìm thấy giọng hoặc mục này{said}")
    if status == 429:
        return VibiError("RATE_LIMITED", "ElevenLabs đang giới hạn số yêu cầu cùng lúc; thử lại sau ít phút", retryable=True)
    if status >= 500:
        return VibiError("SERVER", f"Máy chủ ElevenLabs đang lỗi ({status}); thử lại sau", retryable=True)
    return VibiError("REQUEST", f"ElevenLabs từ chối yêu cầu ({status}){said}")


def checked_key(key: str) -> str:
    key = (key or "").strip()
    if not key:
        raise VibiError("KEY_MISSING", "Chưa có khóa ElevenLabs; hãy dán khóa trong Cài đặt › Giọng đọc")
    if len(key) > 512 or not all(33 <= ord(char) < 127 for char in key):
        raise VibiError("KEY_INVALID", "Khóa ElevenLabs không đúng dạng; hãy dán lại nguyên khóa")
    return key


class ElevenLabsClient:
    def __init__(self, key: str, *, base_url: str = BASE_URL, opener: Callable[..., Any] | None = None,
                 sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.monotonic) -> None:
        self.key = checked_key(key)
        self.base_url = base_url.rstrip("/")
        self.opener = opener or urllib.request.urlopen
        self.sleep = sleep
        self.clock = clock
        # Library voices added to the account in this run: library id -> the id ElevenLabs gave it.
        self._added: dict[str, str] = {}

    def _open(self, request: urllib.request.Request, limit: int) -> bytes:
        last: VibiError | None = None
        for attempt in range(RETRIES):
            try:
                with self.opener(request, timeout=REQUEST_TIMEOUT) as response:
                    payload = response.read(limit + 1)
                if len(payload) > limit:
                    raise VibiError("TOO_LARGE", "ElevenLabs trả về dữ liệu quá lớn")
                return payload
            except urllib.error.HTTPError as error:
                last = http_error(error.code, error.read(64 * 1024) if hasattr(error, "read") else b"")
            except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as error:
                if isinstance(error, VibiError):
                    raise
                last = VibiError("NETWORK", f"Không kết nối được ElevenLabs ({type(error).__name__}); hãy kiểm tra mạng", retryable=True)
            if not last.retryable:
                raise last
            self.sleep(min(8.0, 1.5 * 2 ** attempt))
        assert last is not None
        raise last

    def _request(self, method: str, path: str, params: Mapping[str, Any] | None, body: Any, accept: str) -> urllib.request.Request:
        pairs = []
        for key, value in (params or {}).items():
            if value is None or value == "" or value == []:
                continue
            for item in value if isinstance(value, (list, tuple)) else (value,):
                pairs.append((key, str(item).lower() if isinstance(item, bool) else str(item)))
        query = "?" + urllib.parse.urlencode(pairs) if pairs else ""
        data = None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
        return urllib.request.Request(self.base_url + path + query, data=data, method=method,
                                      headers={"xi-api-key": self.key, "Accept": accept, "User-Agent": "DubFlow",
                                               **({"Content-Type": "application/json"} if data else {})})

    def call(self, method: str, path: str, params: Mapping[str, Any] | None = None, body: Any = None) -> Any:
        payload = self._open(self._request(method, path, params, body, "application/json"), MAX_JSON_BYTES)
        try:
            return json.loads(payload.decode("utf-8")) if payload.strip() else {}
        except ValueError as error:
            raise VibiError("BAD_RESPONSE", "ElevenLabs trả về dữ liệu không đọc được") from error

    # -- account, models, voices -------------------------------------------------

    def me(self) -> dict[str, Any]:
        """The credits left this period. A key without the User permission still speaks: its balance is unknown."""
        try:
            value = self.call("GET", "/v1/user/subscription")
        except VibiError as error:
            if error.code == "FORBIDDEN":
                return {"email": "", "name": "", "credit_balance": None}
            raise
        if not isinstance(value, dict):
            raise VibiError("BAD_RESPONSE", "ElevenLabs trả về dữ liệu không đọc được")
        used, limit = value.get("character_count"), value.get("character_limit")
        numbers = all(isinstance(item, int) and not isinstance(item, bool) for item in (used, limit))
        reset = value.get("next_character_count_reset_unix")
        return {"email": "", "name": _text_of(value.get("tier"), 40),
                "credit_balance": max(0, limit - used) if numbers else None, "limit": limit if numbers else None,
                "resets_at": reset if isinstance(reset, int) and not isinstance(reset, bool) and reset > 0 else None}

    def models(self, provider: str) -> list[dict[str, Any]]:
        if provider != "elevenlabs":
            raise VibiError("SETTINGS_INVALID", "ElevenLabs chỉ có giọng ElevenLabs")
        value = self.call("GET", "/v1/models")
        models = []
        for item in value if isinstance(value, list) else []:
            if not isinstance(item, dict) or type(item.get("model_id")) is not str or item.get("can_do_text_to_speech") is False:
                continue
            models.append({"model_id": item["model_id"][:80], "name": _text_of(item.get("name"), 80) or item["model_id"][:80],
                           "description": _text_of(item.get("description"), 200),
                           "can_use_style": item.get("can_use_style", True) is not False,
                           "can_use_speaker_boost": item.get("can_use_speaker_boost", True) is not False,
                           "languages": [_text_of(lang.get("language_id"), 20) for lang in item.get("languages") or []
                                         if isinstance(lang, dict)][:80],
                           **({"credit_rate": rate} if (rate := credit_rate(item)) is not None else {})})
        return models or [dict(model) for model in FALLBACK_MODELS["elevenlabs"]]

    def voices(self, provider: str, source: str, *, page: int = 0, page_size: int = 30, search: str = "",
               gender: str = "", language: str = "", accent: str = "", age: str = "", use_case: str = "",
               sort: str = "") -> dict[str, Any]:
        """One page of voices in VibiClient's shape; ``page`` counts from 0."""
        if provider != "elevenlabs" or source not in SOURCES:
            raise VibiError("SETTINGS_INVALID", "Nguồn giọng không hợp lệ")
        page = max(0, int(page))
        page_size = max(1, min(100, int(page_size)))
        search = " ".join(str(search).split())[:100]
        if source == "shared":
            value = self.call("GET", "/v1/shared-voices", {
                "page_size": page_size, "page": page, "search": search, "gender": gender.lower(), "age": age, "accent": accent,
                "language": language, "use_cases": [use_case] if use_case else None, "sort": sort or "trending"})
            items = value.get("voices", []) if isinstance(value, dict) else []
            voices = [{**_eleven_voice(item), "owner_id": _owner(item)} for item in items if isinstance(item, dict) and item.get("voice_id")]
            total = value.get("total_count") if isinstance(value, dict) and isinstance(value.get("total_count"), int) else None
            return {"voices": voices, "has_more": bool(value.get("has_more")) if isinstance(value, dict) else False,
                    "total": total or None}
        # The account's voices: its default (premade) voices, or the ones it owns or added from the library.
        voices = self._account_voices("default" if source == "default" else "non-default", search)
        if gender:
            voices = [voice for voice in voices if voice["gender"].lower() == gender.lower()]
        if accent:
            voices = [voice for voice in voices if accent.lower() in voice["accent"].lower()]
        return {"voices": voices[page * page_size:(page + 1) * page_size], "has_more": len(voices) > (page + 1) * page_size,
                "total": len(voices)}

    def _account_voices(self, voice_type: str, search: str) -> list[dict[str, Any]]:
        voices: list[dict[str, Any]] = []
        token = ""
        for _ in range(LIST_PAGES):
            value = self.call("GET", "/v2/voices", {"page_size": 100, "voice_type": voice_type, "search": search,
                                                    "next_page_token": token, "include_total_count": False})
            items = value.get("voices", []) if isinstance(value, dict) else []
            voices.extend(_account_voice(item) for item in items if isinstance(item, dict) and item.get("voice_id"))
            token = value.get("next_page_token") if isinstance(value, dict) else None
            if not (isinstance(value, dict) and value.get("has_more") and isinstance(token, str) and token):
                break
        return voices

    def add_voice(self, owner_id: str, voice_id: str, name: str) -> str:
        """A library voice added to the account; the voice id to read with."""
        if not _ID.fullmatch(owner_id or "") or not _ID.fullmatch(voice_id or ""):
            raise VibiError("SETTINGS_INVALID", "Giọng Thư viện không hợp lệ")
        value = self.call("POST", f"/v1/voices/add/{owner_id}/{voice_id}", body={"new_name": (name or voice_id)[:100]})
        added = value.get("voice_id") if isinstance(value, dict) else None
        if type(added) is not str or not _ID.fullmatch(added):
            raise VibiError("BAD_RESPONSE", "ElevenLabs không trả về mã giọng đã thêm")
        return added

    # -- speech --------------------------------------------------------------------

    def speak(self, settings: VoiceSettings, text: str, *, cancelled: Callable[[], bool] | None = None) -> bytes:
        """The MP3 of ``text`` in ``settings``' voice."""
        text = text.strip()
        if not text:
            raise VibiError("TEXT_EMPTY", "Câu đọc trống")
        if len(text) > MAX_TEXT:
            raise VibiError("TEXT_TOO_LONG", f"Câu đọc dài quá {MAX_TEXT} ký tự")
        if cancelled is not None and cancelled():
            raise VibiError("CANCELLED", "Đã hủy")
        body = {"text": text, "model_id": settings.model_id, "voice_settings": settings.voice_settings()}
        if settings.model_id not in NO_LANGUAGE_CODE and re.fullmatch(r"[a-z]{2}", settings.language_code):
            body["language_code"] = settings.language_code
        voice = self._added.get(settings.voice_id, settings.voice_id)
        try:
            return self._speech(voice, body)
        except VibiError as error:
            # A library voice the account has not added yet: add it once, then read with it.
            if error.code not in ("NOT_FOUND", "VOICE_DENIED") or not settings.owner_id or voice != settings.voice_id:
                raise
            added = self.add_voice(settings.owner_id, settings.voice_id, settings.voice_name)
            self._added[settings.voice_id] = added
            return self._speech(added, body)

    def _speech(self, voice: str, body: dict[str, Any]) -> bytes:
        path = f"/v1/text-to-speech/{urllib.parse.quote(voice, safe='')}"
        audio = self._open(self._request("POST", path, {"output_format": OUTPUT_FORMAT}, body, "audio/mpeg"), MAX_AUDIO_BYTES)
        if len(audio) < 64:
            raise VibiError("BAD_RESPONSE", "File giọng đọc trống")
        return audio

    def download(self, url: str) -> bytes:
        """A preview ElevenLabs named (HTTPS only; the key goes only to ElevenLabs' own API host)."""
        parts = urllib.parse.urlsplit(url)
        if parts.scheme != "https" or not parts.hostname:
            raise VibiError("BAD_RESPONSE", "Địa chỉ file giọng đọc không an toàn")
        own = parts.hostname == urllib.parse.urlsplit(self.base_url).hostname
        request = urllib.request.Request(url, headers={"User-Agent": "DubFlow", **({"xi-api-key": self.key} if own else {})})
        payload = self._open(request, MAX_AUDIO_BYTES)
        if len(payload) < 64:
            raise VibiError("BAD_RESPONSE", "File giọng đọc trống")
        return payload


def _owner(item: Mapping[str, Any]) -> str:
    owner = _text_of(item.get("public_owner_id"), 128)
    return owner if _ID.fullmatch(owner) else ""


def _account_voice(item: Mapping[str, Any]) -> dict[str, Any]:
    labels = item.get("labels") if isinstance(item.get("labels"), dict) else {}
    languages = sorted({_text_of(entry.get("language"), 20) for entry in item.get("verified_languages") or []
                        if isinstance(entry, dict) and entry.get("language")})
    category = _text_of(item.get("category"), 20)
    tags = [tag for tag in (_text_of(labels.get("descriptive") or labels.get("description"), 40),
                            _text_of(labels.get("use_case") or labels.get("use case"), 40).replace("_", " "),
                            {"cloned": "Nhân bản", "professional": "Nhân bản chuyên nghiệp", "generated": "Tự tạo"}.get(category, "")) if tag]
    return {"provider": "elevenlabs", "voice_id": _text_of(item.get("voice_id"), 128), "name": _text_of(item.get("name"), 120) or "Giọng",
            "gender": _text_of(labels.get("gender"), 20), "age": _text_of(labels.get("age"), 20).replace("_", " "),
            "accent": _text_of(labels.get("accent"), 40), "language": _text_of(labels.get("language"), 20), "languages": languages[:12],
            "description": _text_of(item.get("description"), 300), "preview_url": _https(item.get("preview_url")), "image_url": "",
            "tags": tags, "popularity": None}


__all__ = ["BASE_URL", "ElevenLabsClient", "KEY_ENV", "KEY_PAGE", "SOURCES", "http_error"]
