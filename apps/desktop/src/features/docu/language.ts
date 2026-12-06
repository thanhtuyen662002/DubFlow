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
export const GERMAN: NarrationLanguage = LATIN_LANGUAGES[1]!;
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

/** A film's own language (#1183, ADR-0069): spec.json's "language", "de" for a German film; English when absent. */
export type FilmLanguage = "en" | "de";
export const FILM_LANGUAGES: Readonly<Record<FilmLanguage, string>> = { en: "Tiếng Anh", de: "Tiếng Đức" };

export function filmLanguage(spec: unknown): FilmLanguage {
  return spec && typeof spec === "object" && (spec as { language?: unknown }).language === "de" ? "de" : "en";
}

/** The narration language a film asks for (script.py film_language). */
export function filmNarration(film: FilmLanguage): NarrationLanguage {
  return film === "de" ? GERMAN : ENGLISH;
}

const ENGLISH_WORDS = new Set("the and of is are were with that this which from into their they have has had been would could not but for at by on it to its".split(" "));
const GERMAN_WORDS = new Set(("der die das und ist sind war waren mit ein eine einen einem einer nicht sich zu von den dem des "
  + "auf im für als auch wie bei nach wird wurde noch nur über").split(" "));

/** English written where German was asked for (script.py looks_english): both are plain Latin letters, so fitsLanguage
 * cannot tell them apart; English function words outnumbering German ones can. "One World Trade Center" stays German. */
export function looksEnglish(text: string): boolean {
  const words = text.toLowerCase().match(/[a-zäöüß]+/g) ?? [];
  const english = words.filter(word => ENGLISH_WORDS.has(word)).length;
  const german = words.filter(word => GERMAN_WORDS.has(word)).length;
  return english >= 3 && english > 2 * german;
}

/** Narration a film can speak: its own language's letters and, for a German film, not English. */
export function fitsFilm(text: string, film: FilmLanguage): boolean {
  return film === "de" ? fitsLanguage(text, GERMAN) && !looksEnglish(text) : fitsLanguage(text, ENGLISH);
}

/** Kokoro on this PC speaks English only: a German film needs a cloud voice (the engine refuses with the same words,
 * engine/dubflow/docu/__main__.py GERMAN_NEEDS_CLOUD). */
export const GERMAN_NEEDS_CLOUD = "Phim tiếng Đức cần giọng đọc đám mây đọc được tiếng Đức (ElevenLabs hoặc Vibi.pro, language_code de); "
  + "giọng Kokoro trên máy chỉ đọc tiếng Anh";

/** A cloud voice's settings as a film narrates with them: a German film is read in German whatever the voice's own
 * language_code (de for ElevenLabs, German for MiniMax), an English one as the voice says (#1175). */
export function filmVoice(settings: Record<string, unknown>, film: FilmLanguage): Record<string, unknown> {
  if (film === "en") return settings;
  return { ...settings, language_code: settings.provider === "minimax" ? GERMAN.english : GERMAN.code };
}

/** Words a minute a narrator speaks (intake.py WORDS_PER_MINUTE): German runs longer words, so fewer of them. */
export const WORDS_PER_MINUTE: Readonly<Record<FilmLanguage, number>> = { en: 150, de: 122 };
