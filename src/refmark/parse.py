"""Pull the pieces refmark needs out of one reference string."""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

DOI_RE = re.compile(r"\b(10\.\d{4,9}/[^\s\"<>]+)", re.I)
URL_RE = re.compile(r"https?://[^\s<>\"]+", re.I)
YEAR = r"(1[5-9]\d{2}|20\d{2})"
YEAR_RE = re.compile(rf"(?<![\d–-]){YEAR}[a-z]?(?![\d–-])")  # skips ranges like 1850–1920
PAREN_YEAR_RE = re.compile(rf"\({YEAR}[a-z]?(?:,[^)]*)?\)")
CHICAGO_YEAR_RE = re.compile(rf"(?:^|\.\s){YEAR}[a-z]?\.\s")  # "Smith, John. 2019. Title."
ARXIV_RE = re.compile(r"arxiv(?:\.org)?[:\s/.,]*(?:(?:abs|pdf)/)?(\d{4}\.\d{4,5}|[a-z-]+(?:\.[A-Z]{2})?/\d{7})(?:v\d+)?", re.I)
# "(visited on 04/24/2025)", "accessed 31 October 2026", "retrieved 2026-10-31": only with a date after it
ACCESSED_RE = re.compile(r"\(?\b(?:visited|accessed|retrieved|last accessed|abgerufen am|consulted)(?: on)?:?\s*"
                         r"(?:\d{1,2}[./]\d{1,2}[./]\d{4}|\d{4}-\d{2}-\d{2}|\d{1,2}\.? [A-Za-z]+\.? \d{4}"
                         r"|[A-Za-z]+\.? \d{1,2},? \d{4})\)?", re.I)
QUOTED_RE = re.compile(r"[\"“”«]([^\"“”«»]{8,}?)[,.]?[\"“”»]")
# IEEE/MLA close the title with punctuation inside the quotes: "Title with "inner" words,"
QUOTED_TITLE_RE = re.compile(r"[\"“«](.{8,}?)[,.][\"”»](?=\s|$)")


# British Harvard: (2019) 'Title', Journal — the opening quote follows a space or bracket, the closing one is
# followed by a comma or full stop (so "Children's" is never taken for a quote)
SINGLE_QUOTED_RE = re.compile(r"(?:(?<=\s)|(?<=\())[‘'](.{8,}?)[’'](?=[,.]\s)")


def find_quoted(text: str) -> re.Match | None:
    return QUOTED_TITLE_RE.search(text) or QUOTED_RE.search(text) or SINGLE_QUOTED_RE.search(text)
NUMBER_PREFIX_RE = re.compile(r"^\s*(\[\d+\]|\(\d+\)|\d+\.(?=\s)|\d+\)|[-•*+])\s*")


def read_text_file(path) -> str:
    """A text, LaTeX or BibTeX file: UTF-8 (with or without BOM), else Windows-1252 / Latin-1, as older .bib and
    .tex files (inputenc latin1) are written."""
    data = open(path, "rb").read()
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):  # Notepad "Unicode"
        return data.decode("utf-16", errors="replace")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")
# a period after these does not end a sentence
PARTICLES = {"van", "von", "der", "den", "de", "del", "della", "di", "da", "du", "le", "la", "al", "el", "ibn",
             "bin", "ben", "st", "dos", "das", "ter", "ten"}
ABBREV = {"u.s", "u.k", "st", "vs", "dr", "e.g", "i.e", "mr", "mrs", "ms", "no", "vol", "al", "jr", "sr",
          "inc", "ltd", "co", "fig", "eds", "ed", "pp", "jan", "feb", "mar", "apr", "jun", "jul", "aug", "sep",
          "sept", "oct", "nov", "dec"}
# "In: ...", "In Proceedings", "In NeurIPS", "12(3): 45" start a venue; "In search of lost time", "3D faces" do not
VENUE_START = re.compile(r"^(in(?::|\s+(?:proc\w*|advances|(?-i:[A-Z]{2,})|\d|the \d))|proc\b|proceedings\b|"
                         r"journal\b|j\.|trans\b|ieee\b|acm\b|arxiv\b|vol\b|pp\b|\d+\s*(?:[(:;,]|$))", re.I)
CJK = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af]{2,}")


@dataclass
class Reference:
    raw: str
    index: int = 0
    doi: str | None = None
    arxiv: str | None = None
    url: str | None = None
    year: int | None = None
    title: str | None = None
    extra: dict = field(default_factory=dict)


def normalize(text: str) -> str:
    """Lowercase, strip accents and punctuation; used for all fuzzy comparisons."""
    text = re.sub(r"<[^>]+>", "", text)  # Crossref titles carry <i>, <sup>: "a<sup>13</sup>C" is "a13C"
    text = re.sub(r"['’`]", "", text)  # O'Brien == OBrien; apostrophes never separate words in titles
    # an apostrophe lost in copy-paste or a bad encoding: "Stanford?s", "don?t"
    text = re.sub(r"(?<=[A-Za-z])\?(?=(?:s|t|re|ll|ve|d|m)\b)", "", text)
    text = unicodedata.normalize("NFKD", text.replace("ı", "i"))  # Turkish dotless i: "YILMAZ" and "Yılmaz"
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = re.sub(r"[^\w\s]", " ", text.lower())
    return re.sub(r"\s+", " ", text).strip()


def clean_doi(doi: str) -> str | None:
    """A DOI as sent to the indexes: cut at a query, fragment or session parameter, and only if it is one."""
    doi = re.split(r"[\s?#&]|;(?:jsessionid|sid|session|token)", doi.strip(), maxsplit=1, flags=re.I)[0].rstrip(".,};")
    if "@" in doi or "/.." in doi or "../" in doi:
        return None  # an e-mail address or a path trick is not a DOI and is never sent
    return doi.lower() if re.fullmatch(r"10\.\d{4,9}/\S{1,200}", doi) else None


def _find_doi(text: str) -> str | None:
    m = DOI_RE.search(text)
    if not m:
        return None
    doi = clean_doi(m.group(1)) or ""  # "…/10.1234/abc?token=…", ";jsessionid=…": not part of the DOI
    # drop trailing punctuation but keep balanced parens: 10.1016/S0140-6736(97)11096-0 is a real DOI
    while doi:
        if doi[-1] in ".,;]}>":
            doi = doi[:-1]
        elif doi[-1] == ")" and doi.count(")") > doi.count("("):
            doi = doi[:-1]
        else:
            break
    return doi.lower()


def sentences(text: str) -> list[str]:
    """Split on '. ' but not after initials ('A. Vaswani') or abbreviations ('U.S. policy')."""
    # "Do widgets matter? Policy Review, 4, 1-5." ends the title at "?"; "Is it safe? A study of X." does not
    parts = re.split(r"(?<=\.)\s+|(?<=[?!])\s+(?=[A-Z][^.?!]*\d)", text)
    out: list[str] = []
    for p in parts:
        if out:
            prev = out[-1]
            toks = prev.rstrip(".").split()
            last = toks[-1] if toks else ""
            before = toks[-2] if len(toks) > 1 else ""
            # A single capital before ". " is an initial. It only continues the sentence when a surname
            # follows ("A. Vaswani,", "I. Polosukhin."); "Smith, J. A. Deep learning ..." ends the author block.
            nxt = p.split()
            surname_next = bool(nxt) and (re.fullmatch(r"[A-Z][\w'’-]*[,.]", nxt[0]) is not None
                                          or nxt[0].lower() in PARTICLES  # "A. van der Vaart."
                                          or (len(nxt) > 2 and nxt[1].lower() in ("and", "&")  # "J. Smith and K. Doe"
                                              and nxt[2][:1].isupper())  # not "Smith J, Doe B. Heat and rats."
                                          or (nxt[0].lower() == "et" and len(nxt) > 1 and nxt[1].lower().startswith("al")))
            third = toks[-3] if len(toks) > 2 else ""
            initial = re.fullmatch(r"[A-Z]", last) and surname_next and (
                not before or before.endswith(",") or before.lower() in ("and", "&")
                or re.fullmatch(r"[A-Z]\.(?:-?[A-Z]\.)*", before)
                # a middle initial in a full name: "..., Daniel S. Weld, and Luke Zettlemoyer."
                or (re.fullmatch(r"[A-Z][a-z]+", before) is not None
                    and (not third or third.endswith(",") or third.lower() in ("and", "&"))))
            # "et al." ends the author block when a capitalised title follows: "J. Kos, et al. Opt: ..."
            et_al_end = last.lower() == "al" and before.lower() == "et" and bool(nxt) and nxt[0][:1].isupper()
            # "U.S." inside a title continues it; "Hinton G.E." (dotted initials after a surname) ends the authors
            dotted = re.fullmatch(r"(?:[A-Z]\.)+[A-Z]", last) and (surname_next or not re.fullmatch(r"[A-Z][\w'’-]+,?", before))
            caps_al = last == "AL" and before.lower() != "et"  # "Caplan AL." is a name with initials, not "et al."
            if initial or (last.lower().strip("(") in ABBREV and not et_al_end and not caps_al) or dotted:
                out[-1] = f"{prev} {p}"
                continue
        out.append(p)
    return [s.strip() for s in out if s.strip()]


def _authorish(seg: str) -> bool:
    """'Vaswani, N', 'LeCun Y, Bengio Y, Hinton G', 'A. Vaswani, N. Shazeer, and I. Polosukhin'."""
    toks = seg.replace("&", ",").split()
    if not toks:
        return False
    if re.fullmatch(r"[^\W\d_][\w'’-]+\s+(?:[^\W\d_]\.\s?){1,3}", seg.strip()):
        return True  # GOST: "Петров П.П."
    if ":" in seg:
        return False  # "AI, ML, and DL: A survey" is a title; author blocks have no colon
    if re.fullmatch(r"(?:(?:[A-Z]\.\s?)+)?(?:[\w'’-]+\s+){0,2}[\w'’-]+\s+et\s+al\.?,?", seg.strip()):
        return True  # "J. Devlin et al.", "Tom B. Brown et al."
    initials = sum(bool(re.fullmatch(r"[A-Z]{1,3}[.,]*|[A-Z]\.(?:-?[A-Z]\.)*,?", t)) for t in toks)
    return seg.count(",") >= 1 and initials / len(toks) >= 0.25


def _clean_title(t: str) -> str:
    t = re.split(r"\s*(?:\[[A-Z]+(?:/[A-Z]+)?\])?\s*//", t)[0] if "//" in t and "://" not in t else t  # GOST: "Title // Journal. 2019."
    # "(A. Goldhammer, Trans.)", "(Vol. 1)", "(3rd ed.)", "[Doctoral dissertation, MIT]" are not title words
    t = re.sub(r"\s*\[[A-Za-z][^\[\]]{2,60}\]\s*$", "", t.strip(" ,.;:"))  # APA "[Data set]", "[Computer software]"
    t = re.sub(r"\s*[(\[](?:[^()\[\]]*\b(?:Trans|Eds?|Vol|ed|edn|dissertation|thesis)\b\.?[^()\[\]]*)[)\]]\s*$", "",
               t.strip(" ,.;:"), flags=re.I)
    t = re.sub(r"\s*\[(?:[A-Z]{1,2})(?:/[A-Z]+)?\]\s*$", "", t.strip(" ,.;:"))  # GB/T 7714 type mark: "Title[J]"
    t = t.strip(" ,.;:")
    if t.startswith("?") and t.endswith("?"):  # quote marks lost in copy-paste: "?Title?"
        t = t[1:-1].strip(" ,.;:")
    # an apostrophe lost the same way: "don?t", "Stanford?s" (the title is also what is searched for)
    return re.sub(r"(?<=[A-Za-z])\?(?=(?:s|t|re|ll|ve|d|m)\b)", "'", t)


def _lncs_title(text: str) -> str | None:
    """Springer LNCS: "Smith, J., Doe, A.: A study of things. J. Comput. 12(3) (2020)" (no regex backtracking:
    the author block is checked by plain string tests)."""
    colon = text.find(":", 0, 300)
    if colon < 0:
        return None
    head = text[:colon].rstrip()
    if not re.fullmatch(r"[\w'’ ,.&-]+", head) or not re.search(r",\s*[A-Z]\.$", head):
        return None
    return text[colon + 1:].strip() or None


def _guess_title(text: str, year_match: re.Match | None) -> str | None:
    if m := re.match(r"^(?:[A-Z]\.\s?)+[\w'’-]+(?:\s+[\w'’-]+)?\s+et\s+al\.?,\s*(.+)$", text):
        return _clean_title(re.split(r",\s+(?=[A-Z])", m.group(1), maxsplit=1)[0])  # "A. Smith et al., Title, J. X"
    if rest := _lncs_title(text):
        title = _clean_title(sentences(rest)[0])
        if len(title.split()) >= 2 or (len(title) >= 4 and title[:1].isupper()):
            return title
    q = find_quoted(text)
    if q and not year_match:  # IEEE, MLA, Chicago put titles in quotes; APA titles may merely contain quotes
        return _clean_title(q.group(1))
    if year_match:
        sq = SINGLE_QUOTED_RE.search(text, year_match.end())
        if sq and sq.start() - year_match.end() <= 3:  # Harvard: (2019) 'Title', Journal
            return _clean_title(sq.group(1))
        # APA / Harvard / Chicago author-date: Authors (2017). Title. Journal ...
        after = re.sub(r"^[a-z]?\)?[.,:]?\s*", "", text[year_match.end():])
        aq = find_quoted(after)
        if aq and aq.start() <= 1:  # Chicago author-date: Smith, John. 2010. "Title." Journal
            return _clean_title(aq.group(1))
        first = sentences(after)[0] if after.strip() else ""
        if first.count("(") > first.count(")") and (close := after.find(")", len(first))) > 0:
            first = after[:close + 1]  # "(A. Goldhammer, Trans.)" holds a period that is not a sentence end
        # Harvard without a period after the title: "(2021) Fatigue of binders, Construction and Building Materials, 300"
        if (cut := re.search(r",\s+(?=[A-Z][^,]{2,90},\s*(?:\d|vol\b|pp\b))|,\s+(?=[A-Z][\w .&]{2,90}\s\d{1,4}\s*[;:(])", first)):
            first = first[:cut.start()]
        title = _clean_title(first)
        if len(title.split()) >= 2 or (len(title) >= 4 and title[:1].isupper() and not VENUE_START.match(title)
                                       and len(sentences(after)) > 1):
            return title  # a one-word book title ("Orientalism.") is still the title
    if q:
        return _clean_title(q.group(1))
    # unquoted styles (BibTeX plain, Vancouver): first sentence after the author block that is not a venue
    segs = sentences(URL_RE.sub(" ", DOI_RE.sub(" ", text)))
    if len(segs) < 2:
        return None  # one comma-separated run: no reliable title boundary
    place_pub = re.compile(r"^[A-Z][\w .'-]{1,40}:\s*[A-Z][^:]{1,80}?,?\s*(?:1[5-9]|20)\d{2}\.?$")
    for i, seg in enumerate(segs):
        nxt = segs[i + 1].strip() if i + 1 < len(segs) else ""
        if i == 0 and place_pub.match(nxt) and (m := re.match(
                r"^[^,]+,\s+[A-Z][a-z]+(?:\s+[A-Z][a-z]+)?\.?\s+(?:[A-Z]\.\s+)?([A-Z].{2,})$", seg.strip())):
            return _clean_title(m.group(1))  # "Said, Edward W. Orientalism." then "New York: Pantheon, 1978."
        if i == 0 and _authorish(seg):
            continue
        if place_pub.match(seg.strip()):
            continue  # "New York: Pantheon Books, 1978": where and by whom a book was published
        if (len(seg.split()) == 1 and i > 0 and i + 1 < len(segs) and place_pub.match(segs[i + 1].strip())
                and not _authorish(seg)):
            return _clean_title(seg)  # a one-word book title: "Orientalism."
        if _authorish(seg) or VENUE_START.match(seg) or (len(seg.split()) < 2 and not CJK.search(seg)):
            continue
        if i == 0 and len(segs) > 1:
            continue  # first sentence is the author block even when it does not look like one
        return _clean_title(seg)
    return None


def _year(text: str, masked: str) -> tuple[int | None, re.Match | None]:
    """Return (year, match that ends right before the title, if the style has one)."""
    paren = PAREN_YEAR_RE.search(masked)
    if paren:
        # "(1998)" inside an unquoted title is not the year when the entry ends with a bare year
        follows_punct = masked[paren.end():paren.end() + 1] in (".", ",", ":", "")
        tail = YEAR_RE.search(masked[-15:])
        if follows_punct or not tail or paren.start() < 0.4 * len(masked):
            return int(paren.group(1)), paren
    chi = CHICAGO_YEAR_RE.search(masked)
    if chi and chi.start() < 0.75 * len(masked):  # long author lists push the year far right
        return int(chi.group(1)), chi
    # a page or article number is not a year: "Materials, 2020, 13(8): 1876", "pp. 1998-2005", "vol. 2004"
    years = [m for m in YEAR_RE.finditer(masked)
             if not re.search(r"(?::|\bpp?\.|\bvol\.|\bno\.|\bart\.)\s*$", masked[max(0, m.start() - 6):m.start()], re.I)]
    if not years:
        return None, None
    # Vancouver / GB/T: "Materials 2020, 13(8), 1876" or "2020;5:1-10": the year comes right before the volume
    for m in years:
        if re.match(r"\s*[;,]\s*\d+\s*(?:\(|[,:;])", masked[m.end():]):
            return int(m.group(1)), None
    # bare years: the publication year sits after the title (IEEE, MLA, Vancouver), so the last one
    return int(years[-1].group(1)), None


def _space_after_period(text: str) -> str:
    """'Andrew Y. Ng.Dynamic pooling' -> 'Ng. Dynamic pooling' (a lost space), but not inside links or DOIs."""
    keep = [m.span() for r in (URL_RE, DOI_RE) for m in r.finditer(text)]
    return re.sub(r"(?<=[A-Za-z][a-z])\.(?=[A-Z][a-z]{2})",
                  lambda m: "." if any(a <= m.start() < b for a, b in keep) else ". ", text)


def parse_reference(raw: str, index: int = 0) -> Reference:
    # real entries are under 700 characters; parsing only the first 1000 keeps every pattern fast
    text = _space_after_period(NUMBER_PREFIX_RE.sub("", raw.strip()[:1000]))
    # Google Scholar's Harvard export for conference papers: "Ioffe, S. and Szegedy, C., 2015, June. Title."
    text = re.sub(r"\b((?:1[5-9]|20)\d{2}),\s*(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.(?=\s)",
                  r"\1.", text)
    ref = Reference(raw=raw.strip(), index=index)
    ref.doi = _find_doi(text)
    a = ARXIV_RE.search(text)
    ref.arxiv = a.group(1) if a else None
    u = URL_RE.search(text)
    if u and "doi.org" not in u.group(0).lower():
        ref.url = u.group(0).rstrip(".,;)")
    # blank out quoted titles, DOIs and URLs (same length keeps positions valid) before looking for the year
    q = find_quoted(text)
    masked = text if not q else text[:q.start()] + " " * (q.end() - q.start()) + text[q.end():]
    masked = DOI_RE.sub(lambda m: " " * len(m.group(0)), masked)
    masked = URL_RE.sub(lambda m: " " * len(m.group(0)), masked)
    masked = ARXIV_RE.sub(lambda m: " " * len(m.group(0)), masked)
    masked = ACCESSED_RE.sub(lambda m: " " * len(m.group(0)), masked)  # "(visited on 04/24/2025)" is not the year
    # a trailing note "[Digests 9th Annual Conf. ..., 1982]" does not hold the year when one comes before it
    if YEAR_RE.search(re.sub(r"\[[^\]]*\]\s*\.?\s*$", "", masked)):
        masked = re.sub(r"\[[^\]]*\]\s*\.?\s*$", lambda m: " " * len(m.group(0)), masked)
    # PubMed "Epub 2018 Dec 1" and Vancouver "[cited 2023 Mar 4]" are not the publication year
    masked = re.sub(r"\bEpub\b[^.;]*|\[(?:cited|accessed)[^\]]*\]", lambda m: " " * len(m.group(0)), masked, flags=re.I)
    ref.year, ym = _year(text, masked)
    if ref.year is None:  # "(2105)" or "(1492)" is outside the years we accept, but it is the cited year
        odd = re.search(r"\((\d{4})[a-z]?\)", masked)
        ref.year = int(odd.group(1)) if odd else None
    # "(in press)", "(n.d.)": no year, but the title follows them exactly as it follows "(2019)."
    ref.title = _guess_title(text, ym or re.search(r"\((?:in press|forthcoming|n\.\s?d\.)\)", masked, re.I))
    return ref


EDITION_RE = re.compile(r"\b(\d+(st|nd|rd|th)?|first|second|third|fourth|fifth|sixth|revised)\s+(ed|edn|edition)\b")


GREEK_NAMES = dict(zip("αβγδεκλμπσωΔΩ", "alpha beta gamma delta epsilon kappa lambda mu pi sigma omega delta omega".split()))
ROMAN = {"ii": "2", "iii": "3", "iv": "4", "vi": "6", "vii": "7", "viii": "8", "ix": "9"}


def _title_tokens(t: str) -> list[str]:
    # "(6th ed.)" vs ", 6th edition" must not decide a match; "U.S." is "US", "β" is "beta", "Part II" is "Part 2"
    t = re.sub(r"\b([A-Za-z])\.(?=[A-Za-z]\.)", r"\1", t).replace("&", " and ")  # "Pride & Prejudice"
    t = "".join(f" {GREEK_NAMES[c]} " if c in GREEK_NAMES else c for c in t)
    return [_canon(ROMAN.get(w, w)) for w in EDITION_RE.sub(" ", normalize(t)).split()]  # colour = color


def title_similarity(a: str, b: str) -> float:
    """Token-level F1 between two titles (0..1); "knowledgebase" and "Knowledge-Base" are the same word."""
    return max(_token_f1(a, b), _token_f1(_join_hyphens(a), _join_hyphens(b)))


def _join_hyphens(t: str) -> str:
    return re.sub(r"(?<=\w)-(?=\w)", "", t)


def _token_f1(a: str, b: str) -> float:
    ta, tb = _title_tokens(a), _title_tokens(b)
    if not ta or not tb:
        return 0.0
    common = 0
    pool = list(tb)
    for w in ta:
        if w in pool:
            pool.remove(w)
            common += 1
    if common == 0:
        return 0.0
    p, r = common / len(ta), common / len(tb)
    return 2 * p * r / (p + r)


TITLE_STOP = {"a", "an", "the", "of", "and", "in", "on", "for", "to", "with", "by", "at", "from", "as", "via", "its",
              "their", "is", "are", "or", "into", "using"}
NEGATION = {"not", "no", "non", "without", "never", "nor", "neither", "cannot"}


def title_altered(cited: str, indexed: str) -> bool:
    """A near-identical title with a word added, swapped or negated ("does not reduce" for "does reduce",
    "heart failure" for "kidney failure", "Rethinking X" for "X") is another claim, not the indexed paper.
    Dropped words, spelling variants ("colour"/"color"), plurals and numbers are tolerated."""
    from collections import Counter

    # judged with hyphens joined and split: "rubber-modified" may be written "rubber modified"
    return _altered(cited, indexed, Counter) and _altered(_join_hyphens(cited), _join_hyphens(indexed), Counter)


def _altered(cited: str, indexed: str, Counter) -> bool:
    from difflib import SequenceMatcher

    ca, cb = Counter(_title_tokens(cited)), Counter(_title_tokens(indexed))
    only_cited, only_indexed = list((ca - cb).elements()), list((cb - ca).elements())
    if set(only_cited + only_indexed) & NEGATION:
        return True
    nums_c = {w for w in only_cited if w.isdigit()}
    nums_i = {w for w in only_indexed if w.isdigit()}
    if nums_c and nums_i:
        return True  # "10 mg" for "80 mg", "type 1" for "type 2"
    extra = [w for w in only_cited if w not in TITLE_STOP and not w.isdigit()]
    pool = [w for w in only_indexed if w not in TITLE_STOP]

    def twin(w: str, v: str) -> bool:
        """The same word in another spelling or form: colour/color, models/model, modelling/modeling. Not a
        different word that looks alike: hypotension/hypertension, stimulation/simulation, safe/unsafe."""
        if _canon(w) == _canon(v):
            return True
        short, long_ = sorted((w, v), key=len)
        if long_.startswith(short) and len(short) >= 4 and len(long_) - len(short) <= 3:
            return True  # plural or suffix
        return (min(len(w), len(v)) >= 7 and w[:4] == v[:4] and w[-3:] == v[-3:]
                and SequenceMatcher(None, w, v).ratio() >= 0.9)  # a typo inside a long word
    for w in list(extra):
        match = next((v for v in pool if twin(w, v)), None)
        if match is not None:
            extra.remove(w)
            pool.remove(match)
    return bool(extra)


def _canon(word: str) -> str:
    """British and American spellings to one form."""
    w = re.sub(r"(?<=\w)our(?=s?$|ed$|ing$|al$)", "or", word)
    for pat, rep in ((r"is(e|ed|es|ing|ation|ations)$", r"iz\1"), (r"ys(e|ed|es|ing)$", r"yz\1"), (r"tre(s?)$", r"ter\1"),
                     (r"ogue(s?)$", r"og\1"), (r"yre(s?)$", r"ire\1"), (r"ae", "e"), (r"oe", "e"), (r"ll", "l"),
                     (r"ium$", "um"), (r"ies$", "y"), (r"(?<=[^s])s$", "")):
        w = re.sub(pat, rep, w)
    return w


def title_in_text(title: str, text: str) -> bool:
    nt, nx = normalize(title), normalize(text)
    return bool(nt) and len(nt) >= 8 and f" {nt} " in f" {nx} "


def subtitle_match(cited: str, indexed: str) -> bool:
    """The citation dropped the indexed subtitle: 'Deep learning' vs indexed 'Deep learning: a review'.

    One direction only: a citation that *adds* text after a real title is how fabricated titles
    are built ('Challenges of X: <invented second half>'). Only a real separator counts.
    """
    def flat(s: str) -> str:
        return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", s)).strip().casefold()
    short, long_ = flat(cited), flat(indexed)
    if len(short) >= len(long_):
        return False
    if len(normalize(short).split()) < 3 or not long_.startswith(short.rstrip(".?!")):
        return False
    rest = long_[len(short.rstrip(".?!")):].lstrip()
    return rest[:1] in (":", "-", "–", "—", "?", ".", "(")
