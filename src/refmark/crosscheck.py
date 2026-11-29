"""Checks that need the whole document, not one reference: in-text citations against the list, and duplicates.

Everything here runs locally. Body text is read only to find citations and never leaves the computer.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .parse import NUMBER_PREFIX_RE, PARTICLES, YEAR_RE, normalize, title_similarity

# [3], [3, 7], [3-5], [3–5, 9], [1, §3.2]
NUM_CITE = re.compile(r"(?<![\w\]])\[(\d{1,3}(?:\s*[-–,]\s*\d{1,3})*)(?:,?\s*(?:§|p\.|pp\.|sec\.|ch\.|eq\.)[^\]]{0,20})?\]", re.I)
NUM_RANGE = re.compile(r"\[(\d{1,3})\]\s*[-–]\s*\[(\d{1,3})\]")  # IEEE "[1]–[3]"
LIST_NUM = re.compile(r"^\s*(?:\[(\d{1,3})\]|(\d{1,3})[.)]\s)")
YR = r"(?:1[5-9]\d{2}|20\d{2})[a-z]?|n\.\s?d\.|in press|forthcoming"  # the last three have no year
YEARS = rf"(?:{YR})(?:\s*,\s*(?:{YR}|[a-z]\b))*"
# upper- and lower-case letters of Latin, Greek and Cyrillic scripts: "Öztürk", "Şahin", "Åström", "Иванов"
UP = "".join(c for c in map(chr, range(0x41, 0x530)) if c.isalpha() and c.isupper())
LO = "".join(c for c in map(chr, range(0x61, 0x530)) if c.isalpha() and c.islower())
# one way to match each name (a lookahead for the lower-case letter, then the whole word), so long lists of
# capitalised words ("China, India, Brazil, ...") cannot make the matcher backtrack exponentially
NAME = rf"[{UP}](?=[\w'’-]*[{LO}])[\w'’-]*\b|[{UP}]{{2,8}}\b"
NAME_START = rf"(?:see\s+|e\.g\.,?\s+|cf\.\s+)?(?:[a-z]+\s+){{0,2}}(?:[{UP}][\w'’-]*[{LO}]|[{UP}]{{2,8}}\b)"
PAREN = re.compile(r"\(([^()]{4,400})\)")
# "(Wang et al., 2024, Table 9)", "(Smith, 2019, p. 4)": a locator may follow the year
# a locator is never a year, so it cannot compete with the year list for ", 2019, 2020"
LOCATOR = (r"(?:\s*[,:]\s*(?:(?:pp?\.|chap\.|ch\.|tables?|figs?\.?|figures?|eqs?\.?|sections?|sec\.|§)\s*)?"
           r"(?!(?:1[5-9]|20)\d{2}[a-z]?\b)[\w.–-]+)*")
PAREN_ITEM = re.compile(rf"^(?P<names>.*?[^\W\d_].*?)[,\s]+(?P<years>{YEARS}){LOCATOR}\s*$", re.I)
# items are split on ";" and also on a comma right after a year: "(Liu et al., 2021, Yang et al., 2015)"
ITEM_SPLIT = re.compile(rf"\s*;\s*|(?:(?<=\d)|(?<=\d[a-z])),\s+(?=(?:{NAME_START}))")
LEAD_IN = re.compile(r"^(?:\s*(?:see also|see|e\.g\.,?|i\.e\.,?|cf\.|for example,?|for a review,? see|as in|and|"
                     r"adapted from|after|[a-z][a-z ]{0,30}:)[:,]?\s+)+", re.I)
# a person-style author list: "Smith", "Smith & Lee", "Smith, Lee, and Wu", "Van der Berg et al."
_P = rf"(?:(?:{'|'.join(sorted(PARTICLES))})\s+)*(?-i:{NAME})"
NARRATIVE = re.compile(rf"\b(?P<names>(?-i:{NAME})(?:\s*,\s*{_P})*(?:\s*,?\s+(?:and|&)\s+{_P}|\s+et\s+al\.?)?)\s+"
                       rf"\((?P<years>{YEARS}){LOCATOR}\)", re.I)
PERSONS = re.compile(rf"^{_P}(?:\s+et\s+al\.?|(?:\s*,\s*{_P})*(?:\s*,?\s*(?:&|and)\s+{_P})?)$", re.I)
NOT_NAMES = {"table", "tables", "figure", "figures", "fig", "figs", "eq", "equation", "section", "chapter", "appendix",
             "page", "step", "phase", "model", "version", "january", "february", "march", "april", "may", "june",
             "july", "august", "september", "october", "november", "december", "spring", "summer", "autumn",
             "fall", "winter", "since", "until", "from", "in", "by", "the", "this", "that", "year", "years",
             "jan", "feb", "mar", "apr", "jun", "jul", "aug", "sep", "sept", "oct", "nov", "dec", "monday", "tuesday",
             "wednesday", "thursday", "friday", "saturday", "sunday", "mon", "tue", "wed", "thu", "fri", "sat", "sun"}
MAX_RANGE = 30  # [1-500] is not a citation range
FOLD = str.maketrans({"ø": "o", "Ø": "O", "ł": "l", "Ł": "L", "đ": "d", "Đ": "D", "æ": "ae", "Æ": "Ae", "ß": "ss",
                      "ı": "i"})


def fnorm(text: str) -> str:
    """normalize() that also folds letters NFKD keeps (ø, ł, đ) and German umlaut spellings (ue -> u), so
    "(Mueller, 2019)", "(Muller, 2019)" and "Müller, H. (2019)" meet. Applied to both sides of every match."""
    return re.sub(r"(?<=[a-z])(ue|oe|ae)", lambda m: m.group(0)[0], normalize(text.translate(FOLD)))


@dataclass
class Cite:
    text: str        # as written: "[3–5]", "(LeCun et al., 2015)"
    para: int        # index into the body paragraph list
    targets: list[int] = field(default_factory=list)  # positions in the results list
    missing: str | None = None  # why nothing matched
    anchor: str = ""  # the literal text in the paragraph, for placing the Word comment


@dataclass
class CiteReport:
    style: str | None = None  # "numeric", "author-year" or None (not recognised: nothing reported)
    cites: list[Cite] = field(default_factory=list)
    uncited: list[int] = field(default_factory=list)

    @property
    def missing(self) -> list[Cite]:
        return [c for c in self.cites if c.missing]


def _numbers(spec: str, limit: int = MAX_RANGE) -> list[int]:
    out: list[int] = []
    for part in re.split(r"\s*,\s*", spec):
        ends = [int(x) for x in re.split(r"\s*[-–]\s*", part)]
        if 0 in ends:
            return []  # "[0, 1]" is an interval, not citations
        if len(ends) == 2:
            if not 0 < ends[1] - ends[0] <= max(limit, MAX_RANGE):
                return []  # "[1-500]" in a 40-entry list, "[5-3]": an interval, not citations
            out += range(ends[0], ends[1] + 1)
        else:
            out += ends
    return out


def _surname(names: str) -> str | None:
    """First author's surname in '(see Van der Berg et al., 2019)' -> berg; None for '(Table 2, 2019)'."""
    names = LEAD_IN.sub("", names.strip())
    for tok in re.findall(r"[^\W\d_][\w'’-]*", names):
        if tok.lower() in PARTICLES:
            continue
        if not re.fullmatch(NAME, tok) or tok.lower() in NOT_NAMES:
            return None
        tok = re.sub(r"['’]s$", "", tok)  # "Smith's (2019) work"
        return fnorm(tok).replace(" ", "") or None  # "Smith-Jones" -> smithjones, as the entry's lead key
    return None


def _years(spec: str) -> list[str]:
    out, last = [], None
    for y in re.split(r"\s*,\s*", spec):
        if re.fullmatch(r"[a-z]", y) and last:  # "2019a, b"
            y = last[:4] + y
        out.append("n.d." if y[:1].isalpha() else y)  # n.d., in press, forthcoming
        last = y
    return out


def _head_tokens(raw: str) -> set[str]:
    """Words of the author block (before the year or title)."""
    head = re.split(r"[\"“]|\b(?:1[5-9]|20)\d{2}\b|\bn\.\s?d\.", NUMBER_PREFIX_RE.sub("", raw), maxsplit=1)[0]
    return set(fnorm(head).split())


def _year_key(ref) -> str:
    return str(ref.year) if ref.year else "n.d."


def check_citations(body: list[str], results) -> CiteReport:
    """Match in-text citations in the body paragraphs to the reference list.

    Reported only when the style is recognised, meaning at least half of the list is cited in it;
    otherwise the citation format is something refmark does not read and every finding would be noise.
    """
    refs = [r.ref for r in results]
    if not refs:
        return CiteReport()
    numbered = {}
    for i, ref in enumerate(refs):
        m = LIST_NUM.match(ref.raw)
        if m:
            numbered[int(m.group(1) or m.group(2))] = i
    reports = []
    if len(numbered) >= 0.6 * len(refs):
        rep = CiteReport("numeric")
        for pi, text in enumerate(body):
            spans = [(m.group(0), f"{m.group(1)}-{m.group(2)}") for m in NUM_RANGE.finditer(text)]
            masked = NUM_RANGE.sub(lambda m: " " * len(m.group(0)), text)
            spans += [(m.group(0), m.group(1)) for m in NUM_CITE.finditer(masked)]
            for literal, spec in spans:
                at = masked.find(literal) if literal in masked else text.find(literal)
                if re.search(r"\b(?:table|tab\.|figure|fig\.|eq\.|equation|section|sec\.|appendix|chapter|step)\s*$",
                             text[max(0, at - 12):at], re.I):
                    continue  # "Table [7]", "Eq. [3]": a label, not a citation
                nums = _numbers(spec, max(numbered))
                if not nums or max(nums) > max(numbered) + 3:
                    continue  # "[2, 25]", "[1, 100]" in a 10-entry list: an interval or data, not citations
                c = Cite(literal, pi, anchor=literal)
                c.targets = [numbered[n] for n in nums if n in numbered]
                gone = [str(n) for n in nums if n not in numbered]
                if gone:
                    c.missing = f"no entry numbered {', '.join(gone)} in the reference list"
                rep.cites.append(c)
        reports.append(rep)

    heads = [_head_tokens(r.raw) for r in refs]
    leads = [_lead_keys(r.raw) for r in refs]
    # fallback: the name and year anywhere in the entry ("..., secondary source: Wikipedia (2026).")
    # the name and year anywhere outside the title: "..., secondary source: Wikipedia (2026)."
    words = [set(fnorm(r.raw.replace(r.title, " ") if r.title else r.raw).split()) for r in refs]
    years_in = [{m.group(1) for m in YEAR_RE.finditer(r.raw)} | {_year_key(r)} for r in refs]
    # "2020a" in the list: a citation with a letter must carry the same letter
    suffix = [(re.search(rf"\b{r.year}([a-z])\b", r.raw) or [None, ""])[1] if r.year else "" for r in refs]
    rep = CiteReport("author-year")
    for pi, text in enumerate(body):
        text = text[:8000]  # a crafted run of "Smith, Smith, ..." must not stall the scan
        found = []  # (text, literal, surname, years, strict)
        for m in PAREN.finditer(text):
            for part in ITEM_SPLIT.split(m.group(1)):
                im = PAREN_ITEM.match(part.strip())
                if im:
                    # only a clean author list is reported when missing; "(Department of Geography,
                    # Annual Report, 2026)" or "(data from Wang et al., 2024)" may still match an entry
                    strict = bool(PERSONS.match(LEAD_IN.sub("", im.group("names").strip()).rstrip(" ,")))
                    found.append((f"({part.strip()})", part.strip(), _surname(im.group("names")),
                                  _years(im.group("years")), strict))
        for m in NARRATIVE.finditer(text):
            # a lone capitalised word before a year in brackets may be ordinary prose ("Recently (2020)"):
            # it counts as a citation, but is not reported as missing
            strict = bool(re.search(r"\bet\s+al|\band\b|&|,", m.group("names")))
            found.append((m.group(0), m.group(0), _surname(m.group("names")), _years(m.group("years")), strict))
        for raw, literal, name, years, strict in found:
            if not name:
                continue
            for y in years:
                c = Cite(raw, pi, anchor=literal)
                def letter_ok(i: int) -> bool:  # "2020c" never matches 2020a, nor a plain 2020 beside lettered ones
                    if not y[4:]:
                        return True
                    if suffix[i]:
                        return y[4:] == suffix[i]
                    return not any(suffix[j] and _year_key(refs[j]) == y[:4] and _is_lead(name, leads[j])
                                   for j in range(len(refs)))
                c.targets = ([i for i, r in enumerate(refs) if _is_lead(name, leads[i]) and _year_key(r) == y[:4]
                              and letter_ok(i)]
                             or [i for i in range(len(refs)) if name in words[i] and name not in heads[i]
                                 and y[:4] in years_in[i] and letter_ok(i)])
                if not c.targets and strict:
                    others = sorted({_year_key(r) for i, r in enumerate(refs) if _is_lead(name, leads[i])})
                    c.missing = (f"the list has this author only for {', '.join(others)}" if others
                                 else "no matching entry in the reference list")
                if c.targets or c.missing:
                    rep.cites.append(c)
    reports.append(rep)

    reports.append(_notes_report(body, refs, heads))
    best = max(reports, key=lambda r: len({t for c in r.cites for t in c.targets}))
    cited = {t for c in best.cites for t in c.targets}
    # standards are cited by code ("ASTM D7175"), in many spellings: they neither count nor get reported
    papers = [i for i, r in enumerate(results) if r.verdict != "STANDARD"]
    if not papers or len(cited & set(papers)) < 0.5 * len(papers):
        return CiteReport()
    # last chance before calling an entry uncited: its first author's name and year close together anywhere
    # in the body (tables, "Zhao et al., 2023" without brackets)
    flat = " ".join(fnorm(t) for t in body)

    def mentioned(i: int) -> bool:
        name = next((w for w in fnorm(NUMBER_PREFIX_RE.sub("", refs[i].raw)).split()
                     if len(w) > 1 and w not in PARTICLES), None)
        y = _year_key(refs[i])
        when = y if y != "n.d." else r"(?:n d|in press|forthcoming)"
        if name and re.search(rf"\b{re.escape(name)}s?\b.{{0,60}}\b{when}", flat):  # "Smith's (2019)"
            return True
        # an organisation cited by its acronym: "(NWS data, 2025)" for "National Weather Service"
        caps = re.findall(r"\b[A-Z]", re.split(r"[,.(]", NUMBER_PREFIX_RE.sub("", refs[i].raw), maxsplit=1)[0])
        return len(caps) >= 3 and re.search(rf"\b{''.join(caps).lower()}\b", flat) is not None
    best.uncited = [i for i in papers if i not in cited and (best.style == "numeric" or not mentioned(i))]
    # one citation can name the same entry twice ("(Smith, 2019, 2019a)"): report each missing text once
    seen, keep = set(), []
    for c in best.cites:
        key = (c.para, c.text, c.missing)
        if c.missing and key in seen:
            continue
        seen.add(key)
        keep.append(c)
    best.cites = keep
    return best


def _lead_keys(raw: str) -> set[str]:
    """Spellings of the FIRST author's surname: 'Smith-Jones, A.' -> {smithjones}; 'Van der Berg, A.' -> {berg};
    'Mandar Joshi, ...' -> {mandar, joshi}. A citation names the first author, never a co-author."""
    head = re.split(r"[(\"“]|\b(?:1[5-9]|20)\d{2}\b", NUMBER_PREFIX_RE.sub("", raw), maxsplit=1)[0]
    seg = re.split(r",|&|\band\b|;|\bet al\b", head, maxsplit=1)[0]
    toks = [t for t in re.findall(r"[^\W\d_][\w'’-]*", seg) if t.lower() not in PARTICLES and len(t.strip("-")) > 1]
    keys = {fnorm(t).replace(" ", "") for t in toks}
    caps = [t for t in re.findall(r"[^\W\d_][\w'’-]*", seg) if t.lower() not in ("of", "for", "and", "the", "on", "in")]
    if len(caps) >= 3 and all(t[:1].isupper() for t in caps):  # "World Health Organization" is cited as (WHO, 2020)
        keys.add("".join(t[0] for t in caps).lower())
    return {k for k in keys if k} | ({fnorm(" ".join(toks)).replace(" ", "")} if 1 < len(toks) <= 3 else set())


PREFIXES = {"al", "el", "de", "di", "da", "le", "la", "van", "von", "ibn", "bin", "o", "mc", "mac", "abu"}


def _is_lead(name: str, keys: set[str]) -> bool:
    return any(k == name or (k.endswith(name) and k[:-len(name)] in PREFIXES) for k in keys)


def _first_author(raw: str) -> str:
    """'Smith, J. (2020)' and 'J. Smith, "..."' -> smith (the first surname-like word of the author block)."""
    head = re.split(r"[(\"“]|\b(?:1[5-9]|20)\d{2}\b", NUMBER_PREFIX_RE.sub("", raw), maxsplit=1)[0]
    words = [w for w in normalize(head).split() if len(w) > 1 and w not in PARTICLES]
    return words[0] if words else ""


def _volume_marks(raw: str) -> list[str]:
    """Volume and edition marks of a book: "(Vol. 2)", "(3rd ed.)" tell two entries apart."""
    return [m.group(0).lower().replace(" ", "") for m in
            re.finditer(r"\bvol(?:ume)?\.?\s*\w+|\b\d+(?:st|nd|rd|th)\s*ed", raw, re.I)]


def _part_marks(title: str) -> list[str]:
    return [w for w in normalize(title).split() if w.isdigit() or re.fullmatch(r"[ivx]{1,4}", w)]


TITLE_SKIP = {"the", "a", "an", "of", "and", "in", "on", "for", "to", "with", "by", "at", "from", "as", "its"}


def _notes_report(body: list[str], refs, heads) -> CiteReport:
    """Chicago notes-bibliography: a note names the work in full ("John Smith, Title of Work (Penguin, 2019), 23").
    An entry is cited by a paragraph or note that holds its first author's surname and the first three content
    words of its title. Missing citations cannot be told apart from ordinary prose here, so none are reported."""
    rep = CiteReport("notes")
    texts = [fnorm(t) for t in body]
    for i, ref in enumerate(refs):
        words = [w for w in fnorm(ref.title or "").split() if w not in TITLE_SKIP][:3]
        name = fnorm(_first_author(ref.raw))  # the first surname, not an arbitrary word of the author block
        if len(words) < 2 or len(name) < 2:  # "Doe" folds to "do"
            continue
        for pi, text in enumerate(texts):
            toks = set(text.split())
            if name in toks and all(w in toks for w in words):
                rep.cites.append(Cite(f"note citing [{ref.index}]", pi, [i], anchor=""))
                break
    return rep


def find_duplicates(results) -> dict[int, int]:
    """Later entry -> earlier entry it repeats (same DOI, or same title and year). Only entries that share a DOI
    or a year and first author are compared, so a 1000-entry list stays fast."""
    dup: dict[int, int] = {}
    doi = [r.ref.doi or (r.match.doi if r.match and r.verdict == "VERIFIED" else None) for r in results]
    words = [len(normalize(r.ref.title).split()) if r.ref.title else 0 for r in results]
    lead = [(r.ref.year, _first_author(r.ref.raw)) for r in results]
    by_doi: dict = {}
    by_lead: dict = {}
    for j, b in enumerate(results):
        # at most 20 earlier entries per bucket: a list of thousands of near-identical titles stays fast
        for i in [*by_doi.get(doi[j], [])[-20:], *by_lead.get(lead[j], [])[-20:]] if doi[j] or lead[j][0] else []:
            a = results[i]
            # a DOI copied onto the wrong paper is already a mismatch, not a repeat: titles must agree too
            same_doi = bool(doi[i] and doi[i] == doi[j] and (not (a.ref.title and b.ref.title)
                                                            or title_similarity(a.ref.title, b.ref.title) >= 0.6))
            same_title = (a.ref.title and b.ref.title and lead[i] == lead[j] and a.ref.year
                          and words[i] >= 3
                          and title_similarity(a.ref.title, b.ref.title) >= 0.95
                          and _part_marks(a.ref.title) == _part_marks(b.ref.title)  # "Part I" vs "Part II"
                          and _volume_marks(a.ref.raw) == _volume_marks(b.ref.raw))  # "(Vol. 1)" vs "(Vol. 2)"
            if same_doi or same_title:
                dup[j] = i
                break
        if doi[j]:
            by_doi.setdefault(doi[j], []).append(j)
        by_lead.setdefault(lead[j], []).append(j)
    return dup
