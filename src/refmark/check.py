"""Decide a verdict for each reference.

Rules (borrowed from what works in refchecker / halref, documented in docs/how-it-works.md):
  * title match:  candidate title appears verbatim (normalised) in the entry, or token-F1 >= 0.85
  * authors:      at least 60 % of the candidate's first 3 surnames appear in the entry
  * year:         +-1 is tolerated (online-first vs print); more is a mismatch
  * NOT_FOUND never means "fake": books, theses and web pages are often not indexed.
"""
from __future__ import annotations

import re
import unicodedata
from datetime import date
from difflib import SequenceMatcher
from dataclasses import dataclass, field
from concurrent.futures import ThreadPoolExecutor

from .parse import (NUMBER_PREFIX_RE, find_quoted, PARTICLES, Reference, normalize, subtitle_match, title_altered, title_similarity)
from .sources import RETRACTION_TYPES, Client, LookupError_, Work

TITLE_OK = 0.85
SUGGEST = 0.6
AUTHOR_OK = 0.6

VERIFIED, MISMATCH, RETRACTED, NOT_FOUND, UNCHECKED, WEB, STANDARD = (
    "VERIFIED", "MISMATCH", "RETRACTED", "NOT_FOUND", "UNCHECKED", "WEB", "STANDARD")
PROBLEMS = (MISMATCH, RETRACTED, NOT_FOUND)

# technical standards are cited by code, live outside paper indexes and have committee "authors"
STANDARD_RE = re.compile(
    r"^\s*(?:\[\d+\]\s*)?(AASHTO|ASTM|ISO|IEC|IEEE Std|ANSI|BS|EN|DIN|NF|JIS|GB/?T?|JTG|JTJ|CJJ|GOST|ГОСТ|"
    r"SNiP|СНиП|API|NIST|ASME|AWS|ACI|AS/NZS|CEN|ETSI|ITU-T|RFC)\b[\s\-:]*[A-Z]?\d", re.I)


def is_standard(raw: str) -> bool:
    # a code later in the entry ("Smith (2019). Compliance with ISO 14040-2006 ...") is a paper about the standard
    parts = re.split(r"\(\s*(?:1[5-9]|20)\d{2}[a-z]?\s*\)", raw, maxsplit=1)
    if len(parts) == 2 and re.search(r",\s*[A-Z]\.", parts[0]):  # a person's paper, not an organisation's code
        raw = parts[0]
    return (bool(STANDARD_RE.match(raw)) or bool(re.search(r"\b(JTG|GB/T|ISO|ASTM|AASHTO)\s*[A-Z]?\d+[-–]\d{4}\b", raw))
            # "American Society ..., ASTM D 7175: Standard Test Method ..."
            or bool(re.search(r"\b(AASHTO|ASTM|ISO|EN|BS|DIN|JTG|GB/T)\s*[A-Z]{0,2}\s?\d{1,5}[\w.-]*:?\s+Standard\b", raw)))


@dataclass
class Result:
    ref: Reference
    verdict: str
    reasons: list[str] = field(default_factory=list)
    match: Work | None = None
    score: float = 0.0
    issues: list[str] = field(default_factory=list)  # problems that do not change the verdict (duplicate, uncited)
    fixes: list[dict] = field(default_factory=list)  # {"old", "new", "why"}: offered as Word tracked changes

    def to_dict(self) -> dict:
        return {"index": self.ref.index, "reference": self.ref.raw, "verdict": self.verdict,
                "reasons": self.reasons, "issues": self.issues, "fixes": self.fixes, "score": round(self.score, 3),
                "match": self.match.to_dict() if self.match else None}


RETRACTED_PREFIX = re.compile(r"^\s*(retracted( article)?|withdrawn|retraction)\s*[:.\-]\s*", re.I)


def title_score(ref: Reference, work: Work) -> float:
    if not work.title:
        return 0.0
    work = Work(**{**work.to_dict(), "title": RETRACTED_PREFIX.sub("", work.title)})
    if ref.title:
        s = title_similarity(ref.title, work.title)
        if subtitle_match(ref.title, work.title):  # "Title" vs "Title: Subtitle", with a real separator
            s = max(s, 0.9)
        elif s >= TITLE_OK and title_altered(ref.title, work.title):
            s = TITLE_OK - 0.01  # one word added, swapped or negated: a different claim
        quoted = find_quoted(ref.raw)
        clean_quote = quoted is not None and normalize(quoted.group(1)) == normalize(ref.title)
        if (s < TITLE_OK and not clean_quote and len(normalize(work.title).split()) >= 4
                and _bounded_title_in(work.title, ref.raw, strict=True)):
            s = 1.0  # the title was misread (odd quotes, run-on author list) but the full title is in the entry
        return s
    # no parsed title: only an exact run of >= 4 words that ends at punctuation counts as a match
    # ("Deep learning in nature." yes, "Deep learning in nature for quantum tarot" no); a scattered
    # bag of words could be assembled by a fabricated title, so it can only suggest
    if len(normalize(work.title).split()) >= 4 and _bounded_title_in(work.title, ref.raw):
        return 1.0
    nt = normalize(work.title).split()
    nx = set(normalize(ref.raw).split())
    return min(TITLE_OK - 0.01, sum(w in nx for w in nt) / len(nt)) if nt else 0.0


def _fold(t: str) -> str:
    t = unicodedata.normalize("NFKD", re.sub(r"<[^>]+>", "", t))
    return "".join(c for c in t if not unicodedata.combining(c)).casefold()


def _bounded_title_in(title: str, raw: str, strict: bool = False) -> bool:
    """The whole title, with punctuation (or the start/end) on both sides. `strict` refuses a colon or dash
    after it, since "<real title>: <invented second half>" is how fabricated titles are built."""
    words = re.findall(r"\w+", _fold(title))
    if not words:
        return False
    # strict: a comma only right before a closing quote ('"Title," Journal'), never before more words
    # strict: a comma only right before a closing quote ('"Title," Journal'), a bracket only for a version
    end = (r"(?:[.;\"”»)?!]|,\s*[\"”»]|\((?:version|v\d|edition|data ?set|software|preprint))" if strict
           else r"[,.;:\"”»)?!]")
    # both ends must sit at punctuation, so words added before or after a real title do not match
    pat = (r"(?:^|[,.;:?\"“”‘’«(\]])\s*" + r"[\W_]+".join(map(re.escape, words))
           + rf"(?=\s*{end}|\s*$)")
    return re.search(pat, _fold(raw)) is not None


def lead_author(raw: str) -> str | None:
    """First surname-like word of the entry: 'LeCun, Y.' -> lecun, 'A. Vaswani, ...' -> vaswani, 'OpenAI.' -> openai."""
    head = re.split(r"[(\"“]|\b(1[5-9]|20)\d{2}\b", NUMBER_PREFIX_RE.sub("", raw), maxsplit=1)[0]
    for w in re.findall(r"[^\W\d_][\w'’-]*\.?", head):
        bare = w.rstrip(".")
        if len(bare) > 1 and not (w.endswith(".") and len(w) <= 3) and bare.lower() not in PARTICLES:
            return normalize(bare)
    return None


def _cited_author_count(raw: str) -> int:
    """Names in the author block: 'LeCun, Y., Li, X., & Wu, Z.' -> 3; 'A. Vaswani, N. Shazeer' -> 2; 'OpenAI.' -> 1."""
    # "Vaswani, A. et al. Attention ... 2017": the author block ends at "et al." when the year comes last
    head = re.split(r"[(\"“]|\b(1[5-9]|20)\d{2}\b|\bet\s+al\b", NUMBER_PREFIX_RE.sub("", raw), maxsplit=1)[0]
    segs = re.split(r",|&|\band\b|;", head, flags=re.I)
    count = 0
    for seg in segs:
        toks = [t for t in seg.split() if t]
        # a segment counts when it holds a word that is not an initial ("Y.", "J.-P.", "GE")
        if any(not re.fullmatch(r"(?:[A-Z][.-]?){1,3}\.?|[A-Z]\.(?:-?[A-Z]\.)*", t) and t[:1].isupper()
               for t in toks):
            count += 1
    return count


def author_score(ref: Reference, work: Work) -> float | None:
    s = _author_score(ref, work.authors, work.title)
    if (work.given and (s is None or s < AUTHOR_OK) and len(work.given) == len(work.authors)
            and all(normalize(g) for g in work.given[:3])):
        # some Crossref deposits store given and family names swapped (common with Chinese names)
        s2 = _author_score(ref, work.given, work.title)
        if s2 is not None and (s is None or s2 > s):
            s = s2
    return s


COLLAB = re.compile(r"\b(collaboration|consortium|working group|study group)\b", re.I)
ORG_WORDS = re.compile(r"\b(administration|association|ministry|institute|organi[sz]ation|agency|department|"
                       r"federal|commission|committee|authority|corporation|foundation|consortium)\b", re.I)
# words that are also surnames (Paul Bank, Ann Council): an organisation only in a longer name ("World Bank Group")
ORG_WEAK = re.compile(r"\b(bank|group|team|office|bureau|society|council)\b", re.I)


def author_block(ref: Reference) -> str:
    """The author part of the entry: before the title if it was found, else before the first year or quote.
    Names are only looked for here, never in the title or venue ("Journal of Smith and Brown Studies")."""
    raw = NUMBER_PREFIX_RE.sub("", ref.raw)
    at = raw.find(ref.title) if ref.title else -1
    return raw[:at] if at > 0 else re.split(r"[\"“]|\b(?:1[5-9]|20)\d{2}\b", raw, maxsplit=1)[0]


def _author_score(ref: Reference, authors: list[str], title: str = "") -> float | None:
    head = re.split(r"[(\"“.]", NUMBER_PREFIX_RE.sub("", ref.raw), maxsplit=1)[0]
    words = head.split()
    cjk = r"[\u3040-\u30ff\u4e00-\u9fff\uac00-\ud7af]"
    if re.search(cjk, head) and not re.search(cjk, title or "") and title and authors \
            and not any(re.search(cjk, a) for a in authors):
        return None  # "王伟" cannot be compared with "Wei Wang" without a transliteration table
    if re.search(cjk, head) or COLLAB.search(head):
        return None  # "张三" against "San Zhang", "ATLAS Collaboration" against its members: no comparison
    if ("," not in head and "&" not in head
            and (ORG_WORDS.search(head) or (ORG_WEAK.search(head) and len(words) >= 3))):
        # "World Health Organization" for a report its staff wrote: nothing to compare. A paper with
        # several authors is not an organisation's report, so an organisation cited for it is wrong.
        return None if len([a for a in authors if normalize(a)]) <= 1 else 0.0
    # a group author named in the title ("Qwen" on "Qwen2.5 Technical Report") is a label, not a person
    first_word = (normalize(title).split() or [""])[0]
    authors = [a for a in authors if normalize(a)
               and not re.fullmatch(re.escape(normalize(a)) + r"\d*", first_word)] or authors
    names = [normalize(a) for a in authors[:3] if normalize(a)]
    if not names:
        return None
    lead = lead_author(ref.raw)
    first = normalize(authors[0]).split() if authors else []
    # "IEEE" for "Institute of Electrical and Electronics Engineers"
    acronym = "".join(w[0] for w in first if w not in ("of", "and", "the", "for", "on", "in"))
    if lead and len(acronym) >= 3 and lead == acronym:
        return 1.0
    # "Smith et al." or a single group/first author ("OpenAI.") cites only the first author: that one must match.
    # With more names before "et al." those are compared too ("Vaswani, A., Fake, B., et al.").
    mla = re.match(r"^\s*(?:\[\d+\]\s*)?[^,]+,\s*[^\W\d_][\w'’-]+,?\s+et\s+al", ref.raw)  # "Smith, John, et al."
    if lead and lead in first and (_cited_author_count(ref.raw) <= 1 or mla):
        return 1.0
    # "Goran Duck et al.": the given name comes first, so the surname is the second word before "et al."
    before = re.match(r"\s*(?:\[\d+\]\s*)?((?:[^\W\d_][\w'’.-]*\s+){1,3}?)et al\b", ref.raw)
    if before and first and set(first) <= set(normalize(before.group(1)).split()):
        return 1.0
    block = author_block(ref)
    texts = {" " + v + " " for v in _spellings(block)}
    texts |= {t.replace(" ", "") for t in texts}  # "Almansoori" for "Al-Mansoori"
    tokens = {t for v in texts for t in v.split()}

    def found(n: str) -> bool:
        for v in _spellings(n):
            parts = [p for p in v.split() if len(p) > 1 and p not in PARTICLES]
            if any(f" {p} " in t for p in parts for t in texts) or "".join(v.split()) in "".join(texts):
                return True
            # one transliteration letter apart: Mikhailov / Mikhaylov
            if any(_translit_twin(p, t) for p in parts for t in tokens):
                return True
        return False
    score = sum(found(n) for n in names) / len(names)
    # the first author is the name a citation gets right; one not among ANY indexed author is a different paper
    pool = {t for a in authors for v in _spellings(a) for t in [*v.split(), v.replace(" ", "")]}
    seg = re.split(r",|&|\band\b|;|\bet al\b", author_block(ref), maxsplit=1)[0]  # "Smith, J." or "Matteo Smith"
    lead_words = [t for v in _spellings(seg) for t in v.split() if len(t) > 1 and t not in PARTICLES]  # "Li", "Xu"
    lead_words += ["".join(v.split()) for v in _spellings(re.sub(r"\b[A-Z]\.\s*", "", seg))]  # "Al-Mansoori"
    if (lead_words and len(authors) >= 2
            and not any(t in pool or any(_translit_twin(t, p) for p in pool) for t in lead_words)):
        return 0.0
    # the first author named first: "Jones, B., & Lee, C." for a paper by Smith, Jones and Lee drops the lead
    first_keys = {t for v in _spellings(authors[0]) for t in [*v.split(), v.replace(" ", "")]} if authors else set()
    if (lead_words and len(authors) >= 2 and _cited_author_count(ref.raw) >= 2 and not re.search(r"\bet\s+al\b", ref.raw)
            and not any(t in first_keys or any(_translit_twin(t, p) for p in first_keys) for t in lead_words)):
        return 0.0
    return score


NAME_EXTRA = PARTICLES | {"and", "et", "al", "eds", "ed", "jr", "sr", "ii", "iii", "iv"}


TRANSLIT = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss", "ø": "oe", "å": "aa", "æ": "ae",
                          "Ä": "Ae", "Ö": "Oe", "Ü": "Ue", "Ø": "Oe", "Å": "Aa", "Æ": "Ae"})


CYRILLIC = str.maketrans({c: v for c, v in zip(
    "абвгдеёжзийклмнопрстуфхцчшщъыьэюяіїєґ",
    ["a", "b", "v", "g", "d", "e", "e", "zh", "z", "i", "y", "k", "l", "m", "n", "o", "p", "r", "s", "t", "u", "f",
     "kh", "ts", "ch", "sh", "shch", "", "y", "", "e", "yu", "ya", "i", "yi", "ye", "g"])})


def _translit_twin(a: str, b: str) -> bool:
    """One surname in two transliterations ("mihailov" / "mikhaylov", "shazir" / "shazeer"), not two surnames
    that look alike ("anderson" / "henderson", "zhong" / "zhang"): long, same start, at most two edits apart."""
    if len(a) < 6 or len(b) < 6 or a[:2] != b[:2] or abs(len(a) - len(b)) > 2:
        return False
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1] <= 2


def _spellings(name: str) -> set[str]:
    """'Müller' -> {'muller', 'mueller'}, 'Михайлов' -> {'михаилов', 'mikhaylov'}: a name can be written in
    another script or transliteration."""
    low = name.lower()
    return {normalize(name), normalize(name.translate(TRANSLIT)), normalize(low.translate(CYRILLIC))}


def unknown_authors(ref: Reference, work: Work) -> list[str]:
    """Cited surnames that are not among the indexed authors: "S. Zhang, ..., Y. Jiang, J. Kos, et al." for a
    paper without a Jiang or a Kos. Only for initial-style author lists (no given names to confuse with
    surnames) and complete index records; otherwise []."""
    if work.source == "openlibrary" or len(work.authors) < 2:
        return []  # book records list main authors only; a one-author record is often a truncated deposit
    raw = NUMBER_PREFIX_RE.sub("", ref.raw)
    at = raw.find(ref.title) if ref.title else -1
    head = raw[:at] if at > 0 else re.split(r"[(\"“]|\b(1[5-9]|20)\d{2}\b", raw, maxsplit=1)[0]
    segs = [g for g in re.split(r",|&|\band\b|;", head, flags=re.I) if g.strip()]
    words = re.findall(r"[^\W\d_][\w'’-]*\.?", head)
    names = [w for w in words if not (w.endswith(".") and len(w.rstrip(".")) <= 2) and not re.fullmatch(r"[A-Z]{1,3}", w)
             and normalize(w.rstrip(".")) not in NAME_EXTRA and len(w.rstrip(".")) > 1]
    initials = sum(bool(re.fullmatch(r"(?:[A-Z][.-]?){1,3}\.?|[A-Z]\.(?:-?[A-Z]\.)*", w.strip(",;")))
                   for w in head.split())
    if names and initials == 0 and len(segs) >= 2:
        # full given names ("Alice Smith, Bob Brown"): compare the last word of each name, the surname
        names = [seg.split()[-1] for seg in segs if len(seg.split()) >= 2 and seg.split()[-1][:1].isupper()]
        if not names:
            return []
    elif not names or initials < len(names) or len(names) > len(segs):
        return []  # one segment with given names written out: they would look like unknown surnames
    pool = {t for a in [*work.authors, *work.given] for v in _spellings(a) for t in [*v.split(), v.replace(" ", "")]}

    def known(token: str) -> bool:  # "Smedskjær" vs "Smedskjaer": transliteration is not a different person
        if re.search(r"[^\x00-\x7f]", token):
            return True  # a script refmark cannot transliterate (Greek, Chinese): no evidence either way
        return token in pool or any(_translit_twin(token, p) for p in pool)
    unknown = [w.rstrip(".") for w in names
               if not any(all(known(t) for t in v.split()) or known(v.replace(" ", ""))
                          for v in _spellings(w.rstrip(".")))]
    # in a long list one unknown name is often a name change or a spelling; invented co-authors come in numbers.
    # In a list of up to three, every name counts ("Smith, Jones, Zhao" for Smith, Jones and Lee).
    return unknown if len(unknown) >= 2 or (unknown and len(names) <= 3) else []


VENUE_STOP = {"proceedings", "conference", "international", "journal", "annual", "meeting", "workshop", "symposium",
              "transactions", "letters", "review", "reviews", "volume", "part", "series", "edition", "national",
              "studies", "research", "science", "sciences"}
# preprint servers and repositories: OpenAlex often names one as the "venue" of a journal paper
PREPRINT_VENUES = re.compile(r"ssrn|arxiv|biorxiv|medrxiv|research square|preprints|zenodo|figshare|techrxiv|osf|"
                             r"\bhal\b|europe pmc|pubmed|pure \(|dspace|repositor|\bcore\b|semantic scholar|eprints|"
                             r"institutional|university library|digital commons|scholarworks", re.I)


def venue_differs(ref: Reference, work: Work) -> str | None:
    """The citation names a journal that shares no word with the indexed venue: "GROBID ... International
    Journal on Document Analysis and Recognition" for a paper in Lecture Notes in Computer Science."""
    if not work.venue or PREPRINT_VENUES.search(work.venue) or work.source not in ("crossref", "openalex"):
        return None
    if re.search(r"[^\x00-\x7f\u00c0-\u024f]", work.venue):
        return None  # "中国公路学报" for "Chinese Journal of Highway": a translated name, not another journal
    rest = ref.raw.replace(ref.title, " ") if ref.title else ref.raw  # "... handwritten letters" in a title is no venue
    if not re.search(r"\b(journal|transactions|letters|annals|bulletin)\b|\b(?-i:Nature|Science|Lancet|Cell)\b"
                     r"|^(?!.*\b(?:proceedings|conference|in:|lecture notes|workshop|symposium))"
                     r"(?:.*\b\d+\s*\(\d+\)|.*\bvol\.\s*\d|.*\d{4};\s*\d+|.*\b\d+,\s*\d+\s*[-–]\s*\d+)", rest, re.I | re.S):  # "IEEE Access, 5(3)": a named venue with a volume
        return None  # only a citation that names a journal makes a claim to check
    vt = [t for t in normalize(work.venue).split() if len(t) >= 4 and t not in VENUE_STOP]
    if not vt:  # "Science", "Research": only stop words; compare them rather than skip the check
        vt = [t for t in normalize(work.venue).split() if len(t) >= 4]
    if not vt:
        return None
    words = normalize(rest).split()  # the title is taken out: a title word is no venue
    after = ref.raw[ref.raw.find(ref.title) + len(ref.title):] if ref.title and ref.title in ref.raw else rest
    if len(vt) == 1 and (m := re.search(rf"(?i:\b{re.escape(vt[0])})\s+([A-Z][a-z]{{3,}})", after)) \
            and normalize(m.group(1)) not in normalize(work.venue).split():
        return f'the entry names a journal, but the index lists this paper in "{work.venue}"'  # "Nature Materials" vs "Nature"
    acronym = "".join(w[0] for w in re.findall(r"[A-Za-z]+", work.venue)
                      if w.lower() not in ("of", "the", "on", "in", "for", "and", "to", "de", "la", "des", "der"))
    # a shared 4-letter start counts, so "J. Mach. Learn. Res." is not read as a different journal
    acr = acronym.lower()
    shared = sum(any((len(w) >= 4 and w[:4] == t[:4]) or (len(w) >= 2 and t.startswith(w)) for w in words)  # "Am J Med"
                 for t in vt)  # "Nat Med" is "Nature Medicine"; "Lancet Psychiatry" is not "J Geriatr Psychiatry"
    if shared >= min(2, len(vt)) or (len(acr) >= 3 and any(w in (acr, acr[:4]) for w in words)):
        return None
    return f'the entry names a journal, but the index lists this paper in "{work.venue}"'


NICKNAMES = {"ricky": "richard", "rich": "richard", "teddy": "edward", "vicky": "victoria", "betty": "elizabeth",
             "bobby": "robert", "dave": "david", "dan": "daniel", "danny": "daniel",
             "chris": "christopher", "matt": "matthew", "sam": "samuel",
             "mike": "michael", "bill": "william", "will": "william", "bob": "robert", "rob": "robert",
             "jim": "james", "jimmy": "james", "tom": "thomas", "dick": "richard", "rick": "richard",
             "liz": "elizabeth", "beth": "elizabeth", "kate": "katherine", "katie": "katherine", "jack": "john",
             "ted": "edward", "ned": "edward", "peggy": "margaret", "maggie": "margaret", "sasha": "alexander",
             "misha": "mikhail", "kolya": "nikolai", "dima": "dmitry", "lena": "elena", "pat": "patrick",
             "tony": "anthony", "andy": "andrew", "drew": "andrew", "nick": "nicholas", "steve": "stephen",
             "larry": "lawrence", "harry": "henry", "hank": "henry", "chuck": "charles", "charlie": "charles"}


def first_name_differs(ref: Reference, work: Work) -> str | None:
    """'Sunil Reddy' cited for a paper by Siva Reddy: only when the citation writes the first name out."""
    if not work.given or not work.authors:
        return None
    m = re.match(r"\s*(?:\[\d+\]\s*)?([A-Z][a-z]{2,})\s+(?:[A-Z]\.?\s+)?([A-Z][\w'’-]+)\b", ref.raw)
    if not m or normalize(m.group(2)) != normalize(work.authors[0]):
        return None
    if any(normalize(m.group(1)) == (normalize(t).split() or [""])[0] for t in (ref.title or "", work.title)):
        return None  # the entry starts with the title ("Revisiting Smith ..."), not with a name
    cited, given = normalize(m.group(1)), (normalize(work.given[0]).split() or [""])[0]
    if len(given) < 3 or cited.startswith(given) or given.startswith(cited):
        return None  # an initial or a short form ("Alex" for "Alexander")
    if SequenceMatcher(None, cited, given).ratio() >= 0.6 or NICKNAMES.get(cited) == given:
        return None  # a spelling, transliteration ("Sergey" and "Sergei") or nickname ("Mike" and "Michael")
    return f"the first author is {work.given[0].strip()} {work.authors[0]} in the index, cited as {m.group(1)} {m.group(2)}"


def _compare(ref: Reference, work: Work) -> list[str]:
    problems = []
    # an index record without authors (or year) cannot confirm them: say so instead of verifying
    if not work.authors:
        problems.append("the index record lists no authors, so they could not be checked")
    if ref.year and not work.year:
        problems.append("the index record has no year, so it could not be checked")
    a = author_score(ref, work)
    if a is not None and a < AUTHOR_OK:
        who = ", ".join(work.authors[:3])
        problems.append(f"authors differ (index lists: {who})")
    elif extra := unknown_authors(ref, work):
        problems.append(f"{', '.join(extra)} {'is' if len(extra) == 1 else 'are'} not among the "
                        f"{len(work.authors)} authors of this paper in the index")
    for other in (venue_differs(ref, work), first_name_differs(ref, work)):
        if other:
            problems.append(other)
    later_edition = (work.source == "openlibrary" and ref.year and work.year
                     and work.year < ref.year <= date.today().year + 1)  # a later edition, never a future one
    if (ref.year and work.year and not later_edition
            and all(abs(ref.year - y) > 1 for y in [work.year, *work.other_years])):
        problems.append(f"year {ref.year} cited, index says {work.year}")
    return problems


def _best(ref: Reference, works: list[Work]) -> tuple[Work | None, float]:
    best, score = None, 0.0
    for w in works:
        s = title_score(ref, w)
        if s > score:
            best, score = w, s
    return best, score


def check_reference(ref: Reference, client: Client, check_urls: bool = False) -> Result:
    try:
        return _check(ref, client, check_urls)
    except LookupError_ as e:
        offline = "URLError" in str(e) or "timed out" in str(e)
        return Result(ref, UNCHECKED, ["could not reach the indexes (no internet connection?); try again later"
                                       if offline else f"lookup failed, try again later ({e})"])
    except (TypeError, AttributeError, ValueError, KeyError) as e:  # an index (or the cache) sent malformed data
        return Result(ref, UNCHECKED, [f"an index returned data refmark could not read ({type(e).__name__}); "
                                       "run again with --no-cache"])


SOURCE_NAMES = {"crossref": "Crossref", "datacite": "DataCite", "openalex": "OpenAlex", "arxiv": "arXiv",
                "openlibrary": "Open Library", "semanticscholar": "Semantic Scholar"}


def _notices(work: Work) -> tuple[list[str], list[str]]:
    """Crossref update notices -> (notes, issues). An expression of concern is an issue, a correction a note."""
    notes, issues = [], []
    for kind, doi in work.updates:
        link = f": https://doi.org/{doi}" if doi else ""
        if kind in RETRACTION_TYPES:
            notes.append(f"{kind} notice{link}")
        elif kind == "expression_of_concern":
            issues.append(f"the publisher issued an expression of concern about this paper{link}")
        elif kind in ("correction", "erratum", "corrigendum", "addendum"):
            notes.append(f"a {kind} was published{link}; cite it too if your point depends on the corrected part")
    return notes, issues


def _soft(ref: Reference, work: Work, problems: list[str]) -> list[str]:
    """Differences that are worth a look but do not make the entry wrong: a dataset's version year or
    organisation author, a thesis whose results were also published (another year)."""
    soft: list[str] = []  # a wrong journal stays a mismatch: invented references often borrow a famous one
    if work.source == "datacite" or re.search(r"\[data ?set\]|\[data\]", ref.raw, re.I):
        org = len(work.authors) <= 1 or any(ORG_WORDS.search(a) for a in work.authors)
        soft += [p for p in problems if p.startswith("year ") or (org and p.startswith("authors differ"))]
    if re.search(r"\b(?:doctoral|master'?s|ph\.?\s?d\.?|bachelor'?s)\s+(?:thesis|dissertation|diss\.)|"
                 r"\[(?:doctoral|master)", ref.raw, re.I):
        soft += [p for p in problems if p.startswith("year ")]
    return list(dict.fromkeys(soft))


def _finish(ref: Reference, work: Work, score: float, extra: list[str] | None = None) -> Result:
    problems = _compare(ref, work)
    soft = _soft(ref, work, problems)
    problems = [p for p in problems if p not in soft]
    reasons = (extra or []) + problems
    notes, issues = _notices(work)
    if work.retracted:
        notes = [n for n in notes if n.split()[0] in RETRACTION_TYPES]  # correction advice is moot once retracted
        return Result(ref, RETRACTED, ["the paper has been retracted"] + notes + reasons, work, score, issues)
    if problems:
        res = Result(ref, MISMATCH, reasons + notes, work, score, issues)
        if len(problems) == 1 and problems[0].startswith("year ") and ref.year and work.year:
            # the only difference is the year: offering the indexed one is safe
            res.fixes.append({"old": str(ref.year), "new": str(work.year), "why": "year from the index record"})
        return res
    note = [f"found in {SOURCE_NAMES.get(work.source, work.source)}"]
    fixes = []
    if work.doi:
        note[0] += f": https://doi.org/{work.doi}"
        if not ref.doi and not ref.arxiv and not work.doi.startswith("10.48550/"):  # arXiv DOIs: preprint, not the cited version
            note.append("the entry has no DOI; add the one above if your citation style asks for DOIs")
            fixes.append({"old": "", "new": f"https://doi.org/{work.doi}", "why": "DOI from the index record"})
    if not ref.year:
        note.append(f"the citation gives no year (index: {work.year or 'n.d.'})")
    preprint = (work.doi or "").startswith("10.48550/") or bool(PREPRINT_VENUES.search(work.venue or ""))
    if preprint and not ref.arxiv and re.search(r"\b(proceedings|journal|transactions|conference)\b", ref.raw, re.I):
        note.append("found only as a preprint, but the entry cites a journal or proceedings: check that the "
                    "published version exists")
    return Result(ref, VERIFIED, (extra or []) + note + notes, work, score, issues + soft, fixes)


# an entry that names a journal, proceedings or paper venue, or links a PDF, cites a paper, not a web page
PAPER_CUES = re.compile(r"\b(journal|proceedings|conference|transactions|neurips|nips|icml|iclr|acl|emnlp|cvpr|ieee|"
                        r"acm|arxiv|vol\.|pp\.)|\.pdf\b", re.I)


def _blind_to(ref: Reference, flawed: tuple[Work, float] | None, w: Work) -> bool:
    """A record without a venue or given names cannot clear a venue or first-name problem another source found
    (an arXiv record has neither); real conflicts, like a journal version listed elsewhere, still clear it."""
    if flawed is None:
        return False
    f = flawed[0]
    venue, first = venue_differs(ref, f), first_name_differs(ref, f)
    if any(p not in (venue, first) for p in _compare(ref, f)):
        return False
    given = (normalize(w.given[0]).split() or [""])[0] if w.given else ""
    no_venue = not w.venue or PREPRINT_VENUES.search(w.venue) or w.source not in ("crossref", "openalex")
    return bool((venue and no_venue) or (first and len(given) < 3))


def _right_doi(ref: Reference, client: Client, wrong: str) -> str | None:
    """The DOI of the paper the entry describes, when its written DOI points elsewhere: a clean Crossref match."""
    if not ref.title:
        return None
    try:
        for w in client.crossref_search(re.sub(re.escape(wrong), " ", ref.raw, flags=re.I)):
            if w.doi and w.doi != wrong and title_score(ref, w) >= TITLE_OK and not _compare(ref, w):
                return w.doi
    except LookupError_:
        return None
    return None


def _check(ref: Reference, client: Client, check_urls: bool) -> Result:
    if is_standard(ref.raw) and not ref.doi:
        return Result(ref, STANDARD, ["technical standard: not in paper indexes; check the code and edition "
                                      "year against the publisher's catalogue"])
    doi = ref.doi or (f"10.48550/arxiv.{ref.arxiv}" if ref.arxiv else None)
    if doi:
        # Crossref first: no daily budget, and it carries Retraction Watch notices. OpenAlex covers
        # DataCite DOIs (arXiv, Zenodo) that Crossref does not.
        work = client.crossref_doi(doi) or client.datacite_doi(doi) or client.openalex_doi(doi)
        if work and ref.arxiv and ref.year and work.year and ref.year != work.year and hasattr(client, "arxiv_by_id"):
            a = client.arxiv_by_id(ref.arxiv)  # a later arXiv version is cited with its own year
            if a:
                work.other_years = sorted({*work.other_years, *a.other_years, *([a.year] if a.year else [])})
        if work:
            s = title_score(ref, work)
            if s >= TITLE_OK:
                return _finish(ref, work, s)
            if not ref.title:
                return Result(ref, MISMATCH, [f'could not read the title in this entry; the DOI {doi} belongs to '
                                              f'"{work.title}", compare by hand'], work, s)
            if work.retracted:  # the cited DOI is a retracted paper: say so even if the title is abbreviated
                return Result(ref, RETRACTED, ["the paper behind this DOI has been retracted",
                                               f'indexed title: "{work.title}"']
                              + [n for n in _notices(work)[0] if n.split()[0] in RETRACTION_TYPES], work, s)
            cited_words = set(normalize(ref.title).split())
            if (s >= SUGGEST and cited_words and cited_words <= set(normalize(work.title).split())
                    and not _compare(ref, work)):
                # "Deep residual learning" for "Deep residual learning for image recognition": a shortened title
                return _finish(ref, work, s, [f'the title is shortened; the index gives "{work.title}"'])
            res = Result(ref, MISMATCH, [f'the DOI {doi} belongs to a different paper: "{work.title}"'], work, s)
            right = _right_doi(ref, client, doi)
            if right:
                res.reasons.append(f"correct DOI is probably {right}")
                res.fixes.append({"old": doi, "new": right, "why": "DOI of the paper the entry describes"})
            return res
        doi_note = [f"DOI {doi} does not resolve in Crossref, DataCite or OpenAlex"]
    else:
        doi_note = []

    # Walk the sources in order. Indexes hold duplicates (re-deposits, preprint + journal version), so a
    # title match with wrong year/authors is only kept as a fallback while later sources may hold a clean one.
    searches = [lambda: client.crossref_search(ref.raw),
                lambda: client.openalex_search(ref.title or ref.raw)]
    if ref.title and hasattr(client, "s2_search"):
        searches.append(lambda: client.s2_search(ref.title))  # only with a key: CS and medicine coverage
    if ref.title:
        searches.append(lambda: client.arxiv_search(ref.title))  # NeurIPS/ICLR papers often have no Crossref DOI
        searches.append(lambda: client.openlibrary_search(ref.title))  # books are mostly missing from paper indexes
    best, score, flawed = None, 0.0, None
    for search in searches:
        for w in search():
            s = title_score(ref, w)
            if s >= TITLE_OK:
                if not _compare(ref, w) and not _blind_to(ref, flawed, w):
                    best, score, flawed = w, s, None
                    break
                if flawed is None or s > flawed[1]:
                    flawed = (w, s)
            elif s > score:
                best, score = w, s
        if best is not None and score >= TITLE_OK:
            break
    if flawed is not None:
        best, score = flawed

    web_hint = []
    if (best and score >= TITLE_OK and ref.url and not doi and _cited_author_count(ref.raw) <= 1
            and not PAPER_CUES.search(ref.raw) and _compare(ref, best)):
        # a web page by one person or an organisation often shares its title with an indexed paper or dataset
        # by others: the page is the source, so the indexed record is a hint, not proof the citation is wrong
        web_hint = [f'an indexed record has this title but other details ({"; ".join(_compare(ref, best))})']
        best, score = None, 0.0
    if best and score >= TITLE_OK:
        res = _finish(ref, best, score, doi_note)
        skipped = [n for n, off in (("OpenAlex", getattr(client, "openalex_off", False)),
                                    ("arXiv", getattr(client, "arxiv_off", False))) if off]
        if res.verdict == MISMATCH and skipped:  # a clean record may sit in the source that did not answer
            res.reasons.append(f"{' and '.join(skipped)} could not be searched in this run and may hold a matching "
                               "record; run again later to be sure")
        if doi_note and res.verdict == VERIFIED:
            res.verdict = MISMATCH  # the paper exists, but the DOI written in the reference is wrong
            if best.doi:
                res.reasons.append(f"correct DOI is probably {best.doi}")
                if ref.doi:
                    res.fixes.append({"old": ref.doi, "new": best.doi, "why": "DOI of the paper the entry describes"})
        return res

    if ref.url and not doi:
        if not check_urls:  # opening links tells their owners your IP; only on request
            return Result(ref, WEB, web_hint + ["web source: link not opened (run with --check-urls to test it)"],
                          None, score)
        alive = client.url_alive(ref.url)
        if alive is True:
            return Result(ref, WEB, web_hint + ["web source: link works, content not checked"], None, score)
        if alive is False:
            return Result(ref, NOT_FOUND, web_hint + ["web source: link is dead (4xx/5xx)"], None, score)
        return Result(ref, UNCHECKED, ["web source: link could not be reached or points to a private address"],
                      None, score)

    skipped = [name for name, off in (("OpenAlex", getattr(client, "openalex_off", False)),
                                      ("arXiv", getattr(client, "arxiv_off", False)),
                                      ("Open Library", getattr(client, "openlibrary_off", False))) if off]
    looked = [n for n in ("Crossref", "DataCite", "OpenAlex", "Semantic Scholar", "arXiv", "Open Library")
              if n not in skipped and (n != "Semantic Scholar" or not getattr(client, "s2_off", True))]
    reasons = doi_note + [f"not found in {', '.join(looked[:-1])} or {looked[-1]}; check by hand "
                          "(books, theses, reports and non-English sources are often not indexed)"]
    if skipped:
        reasons.append(f"{' and '.join(skipped)} could not be searched in this run; run again later to be sure")
    if best and score >= SUGGEST:
        reasons.append(f'closest match: "{best.title}" ({best.year or "n.d."})')
    return Result(ref, NOT_FOUND, reasons, best if score >= SUGGEST else None, score)


def check_all(refs: list[Reference], client: Client, workers: int = 4, check_urls: bool = False,
              progress=None) -> list[Result]:
    results: list[Result | None] = [None] * len(refs)

    def run(i: int) -> None:
        results[i] = check_reference(refs[i], client, check_urls)
        if progress:
            progress(results[i])

    with ThreadPoolExecutor(max_workers=max(1, workers)) as ex:
        list(ex.map(run, range(len(refs))))
    client.save_cache()
    return results  # type: ignore[return-value]
