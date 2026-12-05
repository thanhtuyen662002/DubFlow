"""Cloud voice keys for agents (Issue #1146, ADR-0066).

The agent never holds a key: the keys stay in Windows Credential Manager and reach only the app's own processes. To
choose a voice service and key before a job, an agent asks ``get_voice_credits``: the MCP server leaves an inbox
request of kind ``voice_credits``; the open app asks each saved key's credits (masked keys only) and writes the answer
to ``inbox/results/<id>.json``. The tool waits a short while for it, else returns the request id to ask again.

``job_voice`` checks an agent's ``voice_service`` / ``voice_key`` for one job against the profile's cloud voice, so a
request the app would refuse is refused before anything is queued.
"""
from __future__ import annotations

import json
import re
import secrets
import time
from pathlib import Path
from typing import Any, Callable

from engine.dubflow.docu.project import DocuError, write_json
from engine.dubflow.mcp import profiles

SCHEMA_VERSION = 1
ID = re.compile(r"^mcp-[0-9a-z-]{8,64}$")
VOICE_SERVICES = ("profile", "vibi", "elevenlabs", "built_in")
MAX_KEY = 10  # ai_keys.rs MAX_VOICE_KEYS
MAX_CHARACTERS = 10_000_000
WAIT_SECONDS = 30.0

VOICE_SERVICE_ARG = {"type": "string", "enum": list(VOICE_SERVICES),
                     "description": "Where this job's voice comes from: profile (default) follows the profile's cloud voice "
                                    "switch; vibi or elevenlabs reads the profile's cloud voice through that service (an "
                                    "ElevenLabs voice can be read through either; MiniMax only through vibi); built_in uses "
                                    "the voices on this computer. See get_voice_credits"}
VOICE_KEY_ARG = {"type": "integer", "minimum": 1, "maximum": MAX_KEY,
                 "description": "The saved key (number from get_voice_credits) that starts the job. Leave out to let DubFlow "
                                "pick the first key whose credits cover the whole job"}

TOOLS = [
    {"name": "get_voice_credits",
     "description": "The cloud voice keys the user saved (Vibi.pro, ElevenLabs): each key's number, masked tail, credits left "
                    "and reset date, the profile's cloud voice and key choice, and, with characters (or text), the credits that "
                    "job would need in that voice and which keys cover it. Keys never leave DubFlow; the open app answers. Use it "
                    "to pick voice_service and voice_key for queue_dubbing_job, or check credits before a long job. DubFlow "
                    "itself also starts each job with the first key that covers it.",
     "inputSchema": {"type": "object", "additionalProperties": False, "required": [], "properties": {
         "profile": {"type": "string", "description": "Profile id or name (list_profiles); default the active profile"},
         "characters": {"type": "integer", "minimum": 0, "maximum": MAX_CHARACTERS,
                        "description": "Characters the job will read (a script's length, or the subtitles' text)"},
         "text": {"type": "string", "maxLength": 200_000, "description": "Or the text itself: its length is counted"},
         "request": {"type": "string", "description": "A request id an earlier call returned while the app was busy"}}},
     "annotations": {"readOnlyHint": True}},
]


def _inbox(data_root: Path) -> Path:
    return data_root / "control" / "inbox"


def _read(path: Path) -> dict[str, Any] | None:
    try:
        if path.stat().st_size > 64 * 1024:
            return None
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def _answer(inbox: Path, job_id: str) -> dict[str, Any] | None:
    """The app's answer to a credits request, or its refusal; None while it waits."""
    if (inbox / "rejected" / f"{job_id}.json").is_file():
        try:
            reason = (inbox / "rejected" / f"{job_id}.json.reason.txt").read_text(encoding="utf-8").strip()[:400]
        except OSError:
            reason = ""
        return {"request": job_id, "request_state": "REJECTED", "message": reason or "Ứng dụng không nhận yêu cầu này"}
    answer = _read(inbox / "results" / f"{job_id}.json")
    if answer is None:
        return None
    if answer.get("state") != "ANSWERED":
        return {"request": job_id, "request_state": "FAILED", "message": str(answer.get("message") or "")[:400]}
    return {"request": job_id, "request_state": "ANSWERED", **{key: answer.get(key) for key in ("message", "voice", "use", "key_choice", "credits")}}


def voice_credits(args: dict[str, Any], *, data_root: Path, wait: float = WAIT_SECONDS, now: Callable[[], float] = time.time,
                  sleep: Callable[[float], None] = time.sleep, token: Callable[[], str] = lambda: secrets.token_hex(4)) -> dict[str, Any]:
    inbox = _inbox(data_root)
    if args.get("request"):
        job_id = str(args["request"])
        if not ID.fullmatch(job_id):
            raise DocuError("request phải là mã mcp-… mà get_voice_credits trả về")
        found = _answer(inbox, job_id)
        if found is not None:
            return found
        if (inbox / f"{job_id}.json").is_file():
            return {"request": job_id, "request_state": "WAITING_FOR_APP", "message": "Chờ DubFlow nhận yêu cầu: hãy mở ứng dụng DubFlow"}
        if (inbox / "accepted" / f"{job_id}.json").is_file():
            return {"request": job_id, "request_state": "IN_APP", "message": "DubFlow đang hỏi số credit của các khóa"}
        raise DocuError("Không có yêu cầu hỏi credit này")
    characters = args.get("characters")
    if characters is None and isinstance(args.get("text"), str):
        characters = len(args["text"].strip())
    characters = 0 if characters is None else characters
    if type(characters) is not int or not 0 <= characters <= MAX_CHARACTERS:
        raise DocuError(f"characters phải là số nguyên từ 0 đến {MAX_CHARACTERS}")
    profile = profiles.resolve(profiles.profiles_dir(data_root), args["profile"]) if args.get("profile") else None
    job_id = f"mcp-{time.strftime('%Y%m%d-%H%M%S', time.gmtime(now()))}-{token()}"
    write_json(inbox / f"{job_id}.json", {"schema_version": SCHEMA_VERSION, "kind": "voice_credits", "id": job_id,
                                          "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now())),
                                          "characters": characters, **({"profile": profile["id"]} if profile else {})})
    deadline = now() + wait
    while True:
        found = _answer(inbox, job_id)
        if found is not None:
            return {**found, "characters": characters}
        if now() >= deadline:
            state = "WAITING_FOR_APP" if (inbox / f"{job_id}.json").is_file() else "IN_APP"
            return {"request": job_id, "request_state": state, "characters": characters,
                    "message": "DubFlow chưa trả lời (ứng dụng phải đang mở); gọi lại get_voice_credits với request này"}
        sleep(0.5)


def job_voice(args: dict[str, Any], *, data_root: Path, profile: dict[str, Any] | None) -> dict[str, Any]:
    """An agent's ``voice_service`` / ``voice_key`` for one job, as inbox options, checked against the profile's cloud
    voice (the profile the job runs with, else the active one)."""
    service, key = args.get("voice_service"), args.get("voice_key")
    if service is None and key is None:
        return {}
    if service is not None and service not in VOICE_SERVICES:
        raise DocuError("voice_service phải là profile, vibi, elevenlabs hoặc built_in")
    if key is not None and (type(key) is not int or not 1 <= key <= MAX_KEY):
        raise DocuError(f"voice_key phải là số thứ tự khóa từ 1 đến {MAX_KEY} (xem get_voice_credits)")
    if service == "built_in":
        if key is not None:
            raise DocuError("voice_key chỉ dùng với giọng cloud (voice_service vibi, elevenlabs hoặc profile)")
        return {"voice_service": "built_in"}
    if profile is None:
        try:
            profile = profiles.resolve(profiles.profiles_dir(data_root), None)
        except DocuError:
            profile = None
    setting = profiles.BY_NAME["cloud_voice"]
    choice = profiles.decode(setting, profile["settings"].get(setting.key)) if profile else setting.default
    voice = choice.get("settings") if isinstance(choice, dict) else None
    if not isinstance(voice, dict):
        raise DocuError("Hồ sơ này chưa chọn giọng cloud (cloud_voice); chọn giọng trong Cài đặt › Giọng đọc hoặc dùng "
                        "update_profile_settings, hoặc bỏ voice_service/voice_key")
    if service == "elevenlabs" and voice.get("provider") != "elevenlabs":
        raise DocuError("Giọng MiniMax của hồ sơ chỉ đọc được qua Vibi.pro; dùng voice_service vibi")
    if service in (None, "profile") and not (isinstance(choice.get("use"), dict) and choice["use"].get("dubbing")):
        raise DocuError("Hồ sơ đang tắt giọng cloud cho lồng tiếng; dùng voice_service vibi hoặc elevenlabs để bật cho video này")
    return {"voice_service": service if service in ("vibi", "elevenlabs") else None, "voice_key": key}
