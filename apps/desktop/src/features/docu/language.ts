/**
 * Documentary narration's language (#1175), the same rule as engine/dubflow/docu/script.py: the cloud voice's own
 * language_code when it names a Latin-script language other than English, the text's own for an ElevenLabs Multilingual
 * model (it takes no language code), else English (Kokoro, and a Vietnamese, Chinese or unknown code, as before).
 */

/** code "" is whichever Latin-script language the text is in; name is Vietnamese, for messages. */
export type NarrationLanguage = { code: string; english: string; name: string };

/** ISO 639-1 code as ElevenLabs takes it, English name as MiniMax takes it (script.py LATIN_LANGUAGES). */
export const LATIN_LANGUAGES: readonly NarrationLanguage[] = [
  { code: "en", english: "English", name: "tiếng Anh" }, { code: "de", english: "German", name: "tiếng Đức" },
  { code: "fr", english: "French", name: "tiếng Pháp" }, { code: "es", english: "Spanish", name: "tiếng Tây Ban Nha" },
  { code: "it", english: "Italian", name: "tiếng Ý" }, { code: "pt", english: "Portuguese", name: "tiếng Bồ Đào Nha" },
  { code: "nl", english: "Dutch", name: "tiếng Hà Lan" }, { code: "pl", english: "Polish", name: "tiếng Ba Lan" },
  { code: "cs", english: "Czech", name: "tiếng Séc" }, { code: "sk", english: "Slovak", name: "tiếng Slovakia" },
  { code: "ro", english: "Romanian", name: "tiếng Romania" }, { code: "hu", english: "Hungarian", name: "tiếng Hungary" },
  { code: "hr", english: "Croatian", name: "tiếng Croatia" }, { code: "sv", english: "Swedish", name: "tiếng Thụy Điển" },
  { code: "da", english: "Danish", name: "tiếng Đan Mạch" }, { code: "no", english: "Norwegian", name: "tiếng Na Uy" },
  { code: "fi", english: "Finnish", name: "tiếng Phần Lan" }, { code: "tr", english: "Turkish", name: "tiếng Thổ Nhĩ Kỳ" },
  { code: "id", english: "Indonesian", name: "tiếng Indonesia" }, { code: "ms", english: "Malay", name: "tiếng Mã Lai" },
];

export const ENGLISH: NarrationLanguage = LATIN_LANGUAGES[0]!;
export const ANY_LATIN: NarrationLanguage = { code: "", english: "", name: "tiếng Anh hoặc một tiếng viết bằng chữ Latinh (Đức, Pháp…)" };

/** ElevenLabs models that take no language_code: they read the text's own language. */
export const AUTO_LANGUAGE_MODELS: readonly string[] = ["eleven_multilingual_v2", "eleven_multilingual_v1"];

/** The Latin-script language a language_code names ("de", "de-DE", "German"), or null. */
export function latinLanguage(code: unknown): NarrationLanguage | null {
  const wanted = typeof code === "string" ? code.trim().replace(/\s+/g, " ").toLowerCase() : "";
  const base = wanted.split("-")[0];
  return LATIN_LANGUAGES.find(language => language.code === wanted || language.code === base || language.english.toLowerCase() === wanted) ?? null;
}

/** The language a voice narrates in (script.py narration_language). */
export function narrationLanguage(code: unknown, model: unknown = ""): NarrationLanguage {
  const named = latinLanguage(code);
  if (named && named.code !== ENGLISH.code) return named;
  return typeof model === "string" && AUTO_LANGUAGE_MODELS.includes(model) ? ANY_LATIN : ENGLISH;
}

/** A letter of a Latin-script language: ASCII, Latin-1, Latin Extended-A/B, but not a Vietnamese tone letter (Latin
 * Extended Additional, ơ, ư). */
const latin = (char: string): boolean => char <= "\u007f" || (char >= "\u00c0" && char <= "\u024f" && !"ƠơƯư".includes(char));

/** At least 95 % of the letters are the language's: plain a–z for English, any Latin letter for another Latin-script
 * language. Either way Vietnamese and Chinese fail. */
export function fitsLanguage(text: string, language: NarrationLanguage = ENGLISH): boolean {
  const letters = text.normalize("NFC").match(/\p{L}/gu) ?? [];
  if (!letters.length) return true;
  const own = letters.filter(char => language.code === ENGLISH.code ? char <= "\u007f" : latin(char)).length;
  return own / letters.length >= 0.95;
}
