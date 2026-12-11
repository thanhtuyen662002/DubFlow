"""What each source shows, for the scenes that do not cite it (ADR-0064).

The script's writer ties scenes to sources with ``matched_source_refs``. Footage a scene does not cite fills the rest
of its slot; before this module any source could fill it, so a scene about Dalian's island showed Kansai airport and a
scene about the detector showed another experiment. The narration is English and the sources are Chinese, so the
words never meet directly: the citations are the bridge.

* **Names.** A name is a word the script capitalises in mid-sentence (Kansai, Dalian, Zhoushuizi), or an acronym (JUNO,
  DUNE), less generic place words (Bay, Sea, Airport…). A scene's names come from its narration and visual tags.
* **A source's own subject.** The names that the scenes citing a source share (at least half of them) and that are
  rare elsewhere in the script (``LIFT`` times more common among them than in the film) are that source's specific
  names: Kansai for a Kansai airport video cited by the Kansai scenes. A source cited across the film has none: it
  shows the film's main subject.
* **Titles.** A source whose title shares words with the most cited sources' titles (character pairs, weighted by how
  rare they are among the titles) is footage of the main subject whatever its citations say, so a Dalian video cited
  by the scenes that compare Dalian with Kansai stays Dalian.
* **The main subject.** The names in the first sentence of the project's topic (Dalian, Jinzhou; JUNO, Jiangmen) are
  the film's own subject and never another source's. A source cited mostly by scenes that also name the main subject
  is main footage shown in a comparison.
* **Classes.** For a scene and a source of another subject: ``ON`` when the scene names it, else ``OFF``: that footage
  is used only when nothing else is left. A scene that cites such a source without naming it (a Kansai video cited for
  "waves gnaw at the seawalls" in a Dalian scene) loses that citation. Footage of the main subject is ``NEUTRAL``
  everywhere and ranked by how close the scene's words are to the words of the scenes that cite it (``similarity``).
* **By hand.** ``set_source_subject`` names a source's subject (a video of another bridge that no scene cites) or
  makes it main footage; that wins over the citations.
* **People.** A scene asks for a person when its visual tags do (an interview, a portrait, a scientist at work).

Everything is a pure function of the script and the titles: the same inputs always give the same classes.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import math
import re
from typing import Any, Iterable, Sequence

ON, NEUTRAL, OFF = 0, 1, 2
SHARE = 0.5
LIFT = 2.0
TITLE_SAME = 0.2
MAIN_SHARE = 0.6
GENERIC = frozenset("""
china chinese bay sea ocean river lake mountain mountains hill hills island islands airport airports bridge bridges tunnel tunnels dam
station port harbor harbour strait gulf coast province city county district region valley desert plateau peninsula
north south east west northeast northwest southeast southwest northern southern eastern western central
january february march april may june july august september october november december
monday tuesday wednesday thursday friday saturday sunday typhoon earthquake phase act part
the a an and but yet because so worse to it its this that these those there here then now today
in on at of for from by with as if when while once since after before every each one two three
""".split())
_WORD = re.compile(r"[A-Za-z][A-Za-z'’-]*[A-Za-z]|[A-Za-z]")
_SENTENCE = re.compile(r"(?<=[.!?:;])\s+|\n+")
_CJK = re.compile(r"[㐀-鿿]")
STOP = frozenset("""
a about above after again against all almost also although always am among an and any are around as at back be became
because been before being below between both but by can could did do does doing down during each even ever every few
first for from further had has have having he her here hers him his how however i if in into is it its itself just
last least less like made make many may more most much must my near nearly never new no nor not now of off often on
once one only or other our out over own per same she should since so some still such than that the their them then
there these they this those through to too under until up upon very was we were what when where which while who whom
why will with within without would yet you your worse feet foot miles mile tons ton percent years year about
""".split())
PERSON = re.compile(r"\b(interview\w*|portrait|presenter|host|anchor|spokes\w*|scientists?|researchers?|professors?|experts?|"
                    r"face|faces|talking|speaking|speech|narrator|reporter|journalist|engineers?|workers?|technicians?|crew)\b",
                    re.I)
# Tags that ask for one person filling the picture (ADR-0076): only these scenes may show a presenter or an interviewee.
# Workers, engineers or a crew (``PERSON``) may show faces in the picture, never a talking head.
HEADS = re.compile(r"\b(interview\w*|portrait|presenter|host|anchor|spokes\w*|face|faces|talking|speaking|speech|narrator|"
                   r"reporter|journalist)\b", re.I)


def sentences(text: str) -> list[str]:
    return [part for part in _SENTENCE.split(text or "") if part.strip()]


def name_vocabulary(texts: Iterable[str]) -> frozenset[str]:
    """Words the texts capitalise in mid-sentence and never write in lower case, and acronyms, casefolded."""
    capital: set[str] = set()
    lower: set[str] = set()
    for text in texts:
        for sentence in sentences(text):
            words = _WORD.findall(sentence)
            for position, word in enumerate(words):
                plain = word.replace("’", "'").split("'")[0]
                if not plain:
                    continue
                key = plain.casefold()
                if plain.isupper() and len(plain) >= 2:
                    capital.add(key)
                elif plain[0].isupper():
                    if position > 0:
                        capital.add(key)
                else:
                    lower.add(key)
    return frozenset(word for word in capital - lower if word not in GENERIC and len(word) >= 2)


def names_in(text: str, vocabulary: frozenset[str]) -> frozenset[str]:
    return frozenset(key for key in (word.replace("’", "'").split("'")[0].casefold() for word in _WORD.findall(text or ""))
                     if key in vocabulary)


def content_words(text: str) -> dict[str, int]:
    """Lower-case content words of an English text, cut to their first five letters, with counts."""
    found: dict[str, int] = {}
    for word in _WORD.findall((text or "").casefold()):
        if len(word) < 3 or word in STOP:
            continue
        stem = word[:5]
        found[stem] = found.get(stem, 0) + 1
    return found


def _cosine(a: dict[str, float], b: dict[str, float]) -> float:
    if not a or not b:
        return 0.0
    dot = sum(value * b.get(key, 0.0) for key, value in a.items())
    norm = math.sqrt(sum(v * v for v in a.values())) * math.sqrt(sum(v * v for v in b.values()))
    return dot / norm if norm else 0.0


def title_terms(title: str) -> set[str]:
    """Pairs of Chinese characters and whole Latin words of a title, its comparable parts."""
    text = (title or "").casefold()
    chars = [ch for ch in text if _CJK.match(ch)]
    pairs = {a + b for a, b in zip(chars, chars[1:])}
    words = {word for word in re.findall(r"[a-z0-9]{3,}", text)}
    return pairs | words


def title_similarity(titles: dict[str, str]) -> dict[tuple[str, str], float]:
    """Cosine similarity of every two titles, each term weighted by how rare it is among the titles."""
    terms = {key: title_terms(value) for key, value in titles.items()}
    count = max(1, len(terms))
    frequency: dict[str, int] = {}
    for found in terms.values():
        for term in found:
            frequency[term] = frequency.get(term, 0) + 1
    weights = {key: {term: math.log(1 + count / frequency[term]) for term in found} for key, found in terms.items()}
    return {(a, b): _cosine(weights[a], weights[b]) for a in weights for b in weights if a != b}


@dataclass(frozen=True)
class SceneText:
    scene_id: str
    narration: str
    tags: tuple[str, ...] = ()
    cites: tuple[str, ...] = ()


@dataclass
class Subjects:
    """Per source: its specific names (empty: the film's main subject); per scene: names and classes."""
    names: dict[str, frozenset[str]] = field(default_factory=dict)
    scene_names: dict[str, frozenset[str]] = field(default_factory=dict)
    similarity: dict[tuple[str, str], int] = field(default_factory=dict)
    people: dict[str, bool] = field(default_factory=dict)
    heads: dict[str, bool] = field(default_factory=dict)
    main: tuple[str, ...] = ()
    main_names: frozenset[str] = frozenset()

    def subject(self, scene_id: str, source_id: str) -> int:
        own = self.names.get(source_id) or frozenset()
        if not own:
            return NEUTRAL
        return ON if own & self.scene_names.get(scene_id, frozenset()) else OFF

    def to_dict(self) -> dict[str, Any]:
        return {"main_sources": list(self.main), "main_names": sorted(self.main_names),
                "sources": {key: sorted(value) for key, value in sorted(self.names.items()) if value}}


def analyse(scenes: Sequence[SceneText], titles: dict[str, str], *, topic: str = "",
            hand: dict[str, Sequence[str]] | None = None) -> Subjects:
    """Names, specific subjects and similarity for every scene and source (see the module notes). ``topic``: the
    project's topic, whose first sentence names the film's main subject; ``hand``: names set by hand per source (an
    empty list: the main subject)."""
    vocabulary = name_vocabulary([scene.narration for scene in scenes] + [topic])
    opening = sentences(topic)[:1]
    main_names = names_in(opening[0], vocabulary) if opening else frozenset()
    result = Subjects(main_names=main_names)
    for scene in scenes:
        result.scene_names[scene.scene_id] = names_in(scene.narration + " " + " ".join(scene.tags), vocabulary)
        result.people[scene.scene_id] = any(PERSON.search(tag) for tag in scene.tags)
        result.heads[scene.scene_id] = any(HEADS.search(tag) for tag in scene.tags)
    total = max(1, len(scenes))
    frequency: dict[str, int] = {}
    for found in result.scene_names.values():
        for name in found:
            frequency[name] = frequency.get(name, 0) + 1
    citers: dict[str, list[str]] = {}
    for scene in scenes:
        for source_id in dict.fromkeys(scene.cites):
            citers.setdefault(source_id, []).append(scene.scene_id)
    # The film's main subject: the most cited sources, together holding MAIN_SHARE of the citations.
    ranked = sorted(citers, key=lambda key: (-len(citers[key]), key))
    pairs = sum(len(value) for value in citers.values())
    main: list[str] = []
    held = 0
    for source_id in ranked:
        if pairs and held >= MAIN_SHARE * pairs:
            break
        main.append(source_id)
        held += len(citers[source_id])
    result.main = tuple(main)
    similar = title_similarity(titles)
    for source_id in sorted(set(titles) | set(citers)):
        scenes_of = citers.get(source_id, [])
        own: set[str] = set()
        if scenes_of:
            counts: dict[str, int] = {}
            for scene_id in scenes_of:
                for name in result.scene_names[scene_id]:
                    counts[name] = counts.get(name, 0) + 1
            for name, count in counts.items():
                share = count / len(scenes_of)
                lift = share / (frequency[name] / total)
                if share >= SHARE and lift >= LIFT and (count >= 2 or len(scenes_of) <= 2):
                    own.add(name)
        own -= main_names
        if own and scenes_of:
            # Cited mostly by scenes that name the main subject too: main footage shown in a comparison.
            naming = sum(1 for scene_id in scenes_of if result.scene_names[scene_id] & main_names)
            if naming >= SHARE * len(scenes_of):
                own = set()
        if own and source_id not in main and any(similar.get((source_id, other), 0.0) >= TITLE_SAME for other in main):
            own = set()  # its title says it shows the main subject
        if own and source_id in main:
            own = set()
        result.names[source_id] = frozenset(own)
    for source_id, chosen in (hand or {}).items():
        result.names[source_id] = frozenset(str(name).casefold() for name in chosen if str(name).strip())
    # How close each scene's words are to the words of the scenes citing each source (0-10).
    words = {scene.scene_id: content_words(scene.narration + " " + " ".join(scene.tags)) for scene in scenes}
    document: dict[str, int] = {}
    for found in words.values():
        for stem in found:
            document[stem] = document.get(stem, 0) + 1
    idf = {stem: math.log(1 + total / count) for stem, count in document.items()}
    weighted = {key: {stem: count * idf[stem] for stem, count in found.items()} for key, found in words.items()}
    profiles: dict[str, dict[str, float]] = {}
    for source_id, scenes_of in citers.items():
        profile: dict[str, float] = {}
        for scene_id in scenes_of:
            for stem, value in weighted[scene_id].items():
                profile[stem] = profile.get(stem, 0.0) + value
        profiles[source_id] = profile
    for scene in scenes:
        for source_id, profile in profiles.items():
            value = _cosine(weighted[scene.scene_id], profile)
            if value > 0:
                result.similarity[(scene.scene_id, source_id)] = int(round(10 * value))
    return result


def from_script(script: dict[str, Any], titles: dict[str, str], topic: str = "",
                hand: dict[str, Sequence[str]] | None = None) -> Subjects:
    scenes = []
    for chapter in script.get("chapters", []):
        for scene in chapter.get("scenes", []):
            cites = tuple(str(ref.get("source_id")) for ref in scene.get("matched_source_refs") or [] if isinstance(ref, dict))
            tags = tuple(tag for tag in scene.get("visual_search_tags") or [] if isinstance(tag, str))
            scenes.append(SceneText(str(scene.get("scene_id")), str(scene.get("narration_text") or ""), tags, cites))
    return analyse(scenes, titles, topic=topic, hand=hand)
