# ADR-0061: Settings profiles per project or channel

Status: Accepted. Issue #1044.

## Context

The owner uses DubFlow for several projects and channels. Each channel wants its own choices, for example:

- the job defaults (dubbing, voice, subtitles, cover, mastering);
- the results folder;
- the subtitle and cover look;
- the AI provider and glossaries;
- the cloud voice;
- the accent colour.

Today there is a single set of these choices. It lives in the webview's local storage, in a WebView2 profile that
belongs to one app version (`<data root>\control\webview2\<hex(version)>`). The MCP server, a separate process, can
neither read nor change it. The queue reads each choice when a video starts, so a video added for one channel could run
with another channel's choices.

## Decision

1. **A host store of named profiles**:
   - Location: `<data root>\control\profiles\`.
   - `index.json` is `{schema_version: 1, active, order}`.
   - Each profile is `p-<8 hex>.json`: `{schema_version: 1, id, name, note, created_at, updated_at, revision, updated_by,
     settings}`.
   - `settings` maps local-storage keys to their stored strings, so every existing parser reads a profile unchanged.
   - Writes are atomic (a `.partial` file, then a rename).
   - Writes are compare-and-swap on `revision`.
   - A deleted profile moves to `profiles\deleted\`, so a mistake can be undone.
   - Limits: 50 profiles; a name of 1–60 characters, unique regardless of case; 64 keys at most, each `dubflow.*`;
     256 KiB a value, 2 MiB of settings.
   - The note is the project's working memory (cách làm: how its videos are made, what to avoid), so it has no
     practical limit: up to 1 MiB of text, many lines (#1058, which lifted the first 300-character cap). A profile file is
     at most 5 MiB; a write that would not fit is refused, so every file on disk can be read back.
   - The note is not part of `revision`: changing it never makes the app re-apply settings or reload.
2. **What a profile holds**:
   - The channel's choices: the keys listed in `apps/desktop/src/features/profiles/keys.ts` (job defaults, auto start,
     results and download folders, subtitle and cover style, AI provider, options and context, sensitive words,
     glossaries, cloud voice, export loudness, motion, YouTube filter, Chinese titles, product backgrounds, audio folder,
     accent).
   - Shared by every profile:
     - API keys (Credential Manager);
     - the machine's choices (CPU only, performance, auto clean);
     - the queue, recent files, display names, caches and panel layout.
3. **The webview works on the active profile through local storage**:
   - A boot entry (`boot.ts`) applies the host's active profile to local storage before `main.ts` runs, and the app
     remembers which revision it applied.
   - A write to a profile key is saved to the host after a short pause, with the revision it was based on.
   - On a conflict (an agent changed the profile meanwhile), the host's values are kept, except for the keys this window
     changed.
   - Every few seconds, with the inbox, the app looks for a profile an agent changed or activated. It applies the
     profile at once, so new videos use it, and offers to reload so every screen shows it. That poll reads only
     `index.json` and the active profile, not every profile, so long notes cost nothing.
   - Switching profiles in the app saves, activates, applies and reloads.
   - On the first start with this version, the current settings become the profile "Hồ sơ chính", so nothing is lost.
4. **A queue job remembers its profile**:
   - Every video added gets `profileId`: the active profile, or the profile an agent named.
   - When it starts, it reads its own profile's choices: results folder, subtitle and cover style, cloud voice,
     sensitive words, glossaries, AI provider, options and context. It does so whichever profile is active at that
     moment.
   - A job of a deleted profile runs with the active one.
   - Jobs from before this change have no profile and use the active one.
5. **MCP has full access**:
   - `engine/dubflow/mcp/profiles.py` reads and writes the same store. It offers `list_profiles`, `get_profile`,
     `describe_settings`, `update_profile_settings`, `create_profile`, `rename_profile`, `update_profile_note`,
     `delete_profile` and `set_active_profile`.
   - `get_profile` returns the whole note, and the server's instructions tell an agent to read it before working for a
     channel. `list_profiles` shows only its first 300 characters, with `note_chars`. `update_profile_note` replaces the
     note or appends a paragraph, so the agent keeps the project's memory current.
   - Each setting has a friendly name, a JSON Schema and a description.
   - `update_profile_settings` checks values against their schema before writing. It also takes `raw` writes of any
     profile key, for anything the catalogue does not describe.
   - `queue_dubbing_job` takes `profile`. The host accepts a `profile` id in a dubbing request, and the job takes that
     profile's defaults and choices.

## Consequences

- Profiles survive updates, since the store is outside the per-version WebView2 profile.
- An agent can prepare a channel's profile, queue videos for it and switch the app to it, with or without the app
  open. While the app is open, a change appears within seconds.
- API keys are not per profile. A channel that needs another ElevenLabs account still rotates through the shared list
  (ADR-0060, #1042).
- Two writers (the app and the MCP server) share the store. Compare-and-swap catches a stale write, but there is no
  lock: two writes that land within the same few milliseconds can still race, and the later one wins.
