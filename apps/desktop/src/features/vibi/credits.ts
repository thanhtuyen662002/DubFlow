/**
 * An agent's question about the cloud voice keys (Issue #1146, ADR-0066, MCP `get_voice_credits`): the MCP server
 * leaves an inbox request of kind `voice_credits`; the app asks the host (`voice_credits`, masked keys only) and answers
 * through `inbox_report`. No key ever reaches the agent.
 */
import { settingsFor, type VibiChoice } from "./model.ts";

export type CreditsRequest = { id: string; profile: string | null; characters: number };

const MAX_CHARACTERS = 10_000_000;

/** take_inbox's credits questions (inbox.rs already checked them), checked again. */
export function parseCreditsRequests(value: unknown): CreditsRequest[] {
  if (!Array.isArray(value)) return [];
  return value.filter((item): item is Record<string, unknown> => Boolean(item) && typeof item === "object" && (item as Record<string, unknown>).kind === "voice_credits")
    .filter((item) => typeof item.id === "string" && /^mcp-[0-9a-z-]{8,64}$/.test(item.id))
    .map((item) => ({
      id: item.id as string,
      profile: typeof item.profile === "string" && /^p-[0-9a-f]{8}$/.test(item.profile) ? item.profile : null,
      characters: Number.isInteger(item.characters) && (item.characters as number) >= 0 && (item.characters as number) <= MAX_CHARACTERS
        ? item.characters as number : 0,
    }));
}

/** What `voice_credits` is asked: the profile's cloud voice as the dubbing sends it (the model sets the credit rate). */
export function creditsArgs(choice: VibiChoice, characters: number): { settings: Record<string, unknown> | null; characters: number } {
  return { settings: choice.settings ? settingsFor(choice.settings, "dubbing") : null, characters };
}

/** The answer for `inbox_report`: the profile's voice, where it is used, its key choice and every key's credits. */
export function creditsReport(choice: VibiChoice, credits: unknown): Record<string, unknown> {
  const voice = choice.settings ? {
    name: choice.settings.voice_name || choice.settings.voice_id, provider: choice.settings.provider,
    service: choice.settings.service ?? "vibi", model_id: choice.settings.model_id,
  } : null;
  const message = voice ? `Giọng ${voice.name} (${voice.provider === "elevenlabs" ? "ElevenLabs" : "MiniMax"}), cách chọn khóa: ${choice.key_choice}`
    : "Hồ sơ này chưa chọn giọng cloud; vẫn liệt kê số credit của các khóa đã lưu";
  return { state: "ANSWERED", message, voice, use: choice.use, key_choice: choice.key_choice,
    credits: credits && typeof credits === "object" && !Array.isArray(credits) ? credits : {} };
}
