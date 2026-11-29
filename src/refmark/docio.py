"""Find the reference list in a .docx / text file and write verdicts back as Word comments."""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from .parse import find_quoted, DOI_RE, URL_RE, YEAR_RE, Reference, normalize, parse_reference

HEADINGS = {
    "references", "reference list", "list of references", "bibliography", "works cited",
    "literature cited", "literature", "sources", "cited works", "citations", "references and notes",
    "参考文献", "参 考 文 献", "список литературы", "литература", "список использованных источников",
    # keys are normalize()d: accents stripped, but the dotless ı has no decomposition and stays
    "kaynakca", "kaynaklar", "literatur", "referanslar", "literaturliste", "список использованной литературы",
    "библиографический список", "библиография", "использованная литература", "список використаної літератури",
    "主要参考文献", "references and further reading", "sources cited", "bibliography and references", "referenzen", "quellenverzeichnis", "referenser", "daftar pustaka",
    "список літератури", "literatuurlijst", "pismiennictwo", "tai lieu tham khao", "selected bibliography",
    "reference list (apa)", "bibliographic references", "المراجع", "참고문헌", "מקורות", "notes and references", "references cited", "reference",
    "literaturverzeichnis", "bibliographie", "references bibliographiques", "referencias",
    "bibliografia", "referencias bibliograficas", "riferimenti bibliografici",
}
# sections that follow a reference list; matched only on short paragraphs (headings)
STOP = re.compile(r"^\W*(\d+(\.\d+)*\.?\s*)?(appendix|appendices|annex|supplementary|supporting information|"
                  r"acknowledg|about the author|author contribution|credit authorship|funding|financial support|"
                  r"data availability|code availability|availability of data|conflicts? of interest|"
                  r"competing interest|declaration|ethic|footnotes|endnotes|notes\b|biograph|vita\b|"
                  r"further reading|suggested reading|приложение|附录|致谢|ek\b|ekler)", re.I)
CAPTION = re.compile(r"^\s*(table|figure|fig\.|chart|note|notes|source|sources)\s*\d*[.:]", re.I)
MIN_LEN = 20
MAX_ENTRIES = 2000  # far above any real reference list
MAX_LEN = 700  # longer paragraphs are prose, not a single reference


def _dotless(t: str) -> str:
    return t.replace("ı", "i").replace("I", "i") if t else t


def _heading_key(text: str) -> str:
    t = re.sub(r"^\s*([ivxlc]+|\d+(\.\d+)*)[.)]?\s+", "", text.strip(), flags=re.I)
    t = re.sub(r"\s*\{[#.\-][^}]*\}\s*$", "", t).strip(" :：.")  # pandoc "# References {#refs}"
    return normalize(t) if not re.search(r"[一-鿿]", t) else t.replace(" ", "")


# headings that also title ordinary sections ("Sources", "Literature"): a list under them must look the part
WEAK_HEADINGS = {"literature", "sources", "citations", "reference", "notes and references", "references cited"}
STRICT_ENTRY = re.compile(r"\b10\.\d{4,9}/|https?://|\d+\s*\(\d+\)|\d+\s*[-–]\s*\d+|\bvol\.|\bpp?\.\s*\d|"
                          r"\b(?:journal|proceedings|conference|press|publisher|university|transactions|review)\b", re.I)


def is_heading_text(text: str) -> bool:
    if not text or len(text) > 60:
        return False
    k = _dotless(_heading_key(text))  # "KAYNAKÇA", "İÇİNDEKİLER": dotted and dotless i compare equal
    keys = {_dotless(h) for h in HEADINGS}
    return k in keys or k.replace(" ", "") in {h.replace(" ", "") for h in keys}


def looks_like_reference(text: str) -> bool:
    """A reference carries a year, DOI, link or 'n.d.' (or is a coded standard); sub-headings and prose do not.

    Prose with a stray number is the leak risk here: everything accepted is sent to the lookup APIs.
    """
    from .check import is_standard

    if (len(text) < MIN_LEN and not re.fullmatch(r"\s*(?:doi:\s*)?10\.\d{4,9}/\S+\s*", text, re.I)) or CAPTION.match(text):
        return False
    if len(text) > MAX_LEN and (len(text) > 3000 or not ENTRY_START.match(text)):
        return False  # a long paragraph is prose, unless it opens like an entry (a consortium author list)
    return bool(YEAR_RE.search(text) or DOI_RE.search(text) or URL_RE.search(text)
                or re.search(r"\bn\.\s?d\.|\(in press\)|\(forthcoming\)", text, re.I) or is_standard(text))


# how a reference entry starts: "[3]", "3.", "Smith, J.", "Smith J", "J. Smith", "Smith (2019)", "WHO. (2020)"
_CAP = "A-ZÀ-ÖØ-ÞĀ-ŽА-ЯЁ"  # capital letters of the scripts reference lists are written in
_N = r"[^\W\d_][\w'’‐-]*"  # a name, with ASCII or Unicode hyphens
_P = r"(?:(?:van|von|der|den|de|del|della|di|da|du|dos|das|la|le|ten|ter|al|el|bin|ibn)\s+)*"  # particles
_INIT = rf"[{_CAP}]\.(?:\s?-?[{_CAP}]\.)*"
# how a reference entry starts: "[3]", "3.", "Y. LeCun,", "Smith, J.", "Smith J", "van der Berg, A.",
# "Mandar Joshi, Eunsol Choi", "WHO. (2020)", "Ministry of Health (2011).", Chinese names
ENTRY_START = re.compile(
    rf"^\s*(?:\[\d+\]|\d{{1,4}}[.)]\s?(?=[^\W\d_])|[—–]{{1,4}}-*\.?\s|-{{3}}\.?\s"  # "———. 2021." same author
    rf"|(?:{_INIT}\s?){{1,3}}{_P}{_N}[,.]"
    rf"|{_P}{_N}(?:\s+{_N})?,?\s+(?:{_INIT}|[{_CAP}]{{1,3}}[,.\s]|[{_CAP}][a-zа-я]?\.|\(\d{{4}})"  # "Смит Дж., ..."
    rf"|{_P}{_N},\s+[{_CAP}]"
    rf"|{_N}\s+{_N},\s+{_N}\s+[{_CAP}]"
    rf"|[{_CAP}\d][\w&’' ./-]{{1,60}}\.\s+\(?(?:\d{{4}}|n\.\s?d\.|in press|forthcoming)"  # "3M Company.", "GB/T 14684-2011."
    rf"|(?:DIN|BS|EN|GB/T|ISO|ASTM|JIS|IEC)\s?[\w./-]+\s+\(\d{{4}}\)"  # "DIN 1045-1 (2008)."
    rf"|[{_CAP}][\w’'.-]*(?:,?\s+(?:[{_CAP}][\w’'.-]*|and|of|for|the|on|de|van|der|&)){{0,8}}\s\(\d{{4}}[a-z]?\)[.\s]"
    r"|[\u3040-\u30ff\u4e00-\u9fff\uac00-\ud7af]{2,8}\s*[,，.、])")


def trim_tail(entries: list, text=lambda e: e) -> list:
    """Drop paragraphs after the last one that starts like an entry: text that follows a list without a heading
    ("Interview notes: ... in 2021") must not be taken for a reference and sent."""
    while entries and not looks_like_entry(text(entries[-1])):
        entries = entries[:-1]
    return entries


# words of running prose; a reference is mostly names, title words, venue and numbers (real entries stay
# under a 0.22 share on 4900 tested, notes like "Revise chapter 3 before we send it" sit near 0.5)
PROSE_WORDS = set("the to before we our with this that is are was were be been will would should could i you they he "
                  "she it not have has had do does did after during while because so but if then than also there "
                  "their them us me my your its which who what when where why how".split())
PROSE_START = re.compile(r"^\s*(?:\d{1,3}[.)]\s*)?(?:see|we|our|please|note|interview|meeting|todo|remember|ask|send|"
                         r"revise|check|call|email|reminder|attached|thanks?)\b", re.I)


def is_prose(text: str) -> bool:
    words = re.findall(r"[a-z]+", text.lower())
    surname = re.match(r"\s*(?:\d{1,3}[.)]\s*)?[A-Z][a-z]+,\s+[A-Z]\.", text)  # "See, L. (2019)": a person named See
    return bool(PROSE_START.match(text) and not surname) or (len(words) >= 6 and sum(w in PROSE_WORDS for w in words) >= 0.3 * len(words))


def looks_like_entry(text: str) -> bool:
    """Stricter than looks_like_reference: also starts like a reference (or has a DOI or link). Used before the
    first entry of a list is accepted, so a stray "Sources" line followed by prose sends nothing."""
    from .check import is_standard

    if not looks_like_reference(text) or is_prose(text):
        return False
    if re.match(r"[A-Z][a-z]+(?:\s+[a-z]+){0,3}\s+\(\d{4}\):", text):
        return False  # "Reviewer comments (2024): ..." is a note, not an author and year
    m = re.match(r"\s*(?:\[\d+\]|\(\d{1,4}\)|\d{1,4}[.)](?!\d)|\d{1,4}(?=\s+[A-Z]))\s*", text)  # not "10.1000/x"  # [1] (1) 1. 1) "1 Smith"
    if m:  # a number alone does not make a reference: what follows must start like one too
        rest = text[m.end():]
        return bool(ENTRY_START.match(rest) or DOI_RE.search(rest) or URL_RE.search(rest) or find_quoted(rest)
                    or re.search(r"\bet al\b|\(\d{4}[a-z]?\)|[.,]\s*(?:1[5-9]|20)\d{2}[a-z]?[.;,)]?\s*$|\bvol\.|\bpp?\.", rest)
                    or is_standard(rest) or _organisation_entry(rest))
    return bool(DOI_RE.search(text) or URL_RE.search(text) or ENTRY_START.match(text) or is_standard(text)
                or _organisation_entry(text))


def _organisation_entry(text: str) -> bool:
    """"World Health Organization. Global report ... 2020." starts with a capitalised group name and a period."""
    return re.match(rf"[{_CAP}][^\W_&’' -]*(?:[ &’'-]+[^\W_]+){{0,7}}\.\s+[{_CAP}]", text) is not None  # "Team 2. KPRP"


def is_stop_line(lines: list[str], i: int) -> bool:
    """A closing-section heading in line-based text (PDF, plain text). Wrapped reference lines also start with
    such words ("Ethics of artificial intelligence in medicine. J. Foo, 12(3)."), so a heading must also be
    short, carry no volume or page numbers, not end in punctuation, and not run on into a lower-case line."""
    t = lines[i].strip().lstrip("#").strip()
    if lines[i].strip().startswith("#"):
        nxt = next((ln.strip() for ln in lines[i + 1:] if ln.strip()), "")
        return not (ENTRY_START.match(nxt) and not is_stop(t))  # "### Primary Sources" inside the list goes on
    if not is_stop(t) or len(t.split()) > 7 or t.endswith((".", ",", ";", ":")) or re.search(r"\d+\s*\(\d+\)|\d+\s*[-–]\s*\d+", t):
        return False
    nxt = next((ln.strip() for ln in lines[i + 1:] if ln.strip()), "")
    return not nxt[:1].islower()


def is_stop(text: str) -> bool:
    # "Ek, A. (2020). ..." and "12. Vita, R. et al. (2019)" are references by authors named Ek or Vita
    return len(text) < 100 and bool(STOP.match(text)) and not looks_like_reference(text)


MAX_GAP = 3  # this many non-reference paragraphs in a row end the list (keeps body text out of API queries)


@dataclass
class Located:
    ref: Reference
    paragraph: object | None  # docx paragraph, None for text input


def _looks_like_heading(p) -> bool:
    return _heading_level(p) is not None


def _heading_level(p) -> int | None:
    """0 for Title, n for "Heading n" (also the Chinese 标题 n), None for any other style."""
    try:
        name = (p.style.name if p.style is not None else "") or ""
    except (KeyError, ValueError, AttributeError):  # broken or deleted custom style
        return None
    if not (name.lower().startswith(("heading", "title")) or name.startswith("标题")):
        return None
    m = re.search(r"\d+", name)
    return int(m.group(0)) if m else (0 if name.lower().startswith("title") else 1)


def _list_label(doc, p, counters: dict) -> str | None:
    """The number Word draws for an auto-numbered paragraph ("1.", "[1]"), which is not in its text."""
    from docx.oxml.ns import qn
    num = p._p.find(f"{qn('w:pPr')}/{qn('w:numPr')}")
    try:
        style = p.style
        while (num is None or num.find(qn("w:numId")) is None) and style is not None:  # "List Number" style
            num = style.element.find(f"{qn('w:pPr')}/{qn('w:numPr')}")
            style = style.base_style
    except (AttributeError, KeyError, ValueError):
        pass
    if num is None or num.find(qn("w:numId")) is None:
        return None
    try:
        num_id = num.find(qn("w:numId")).get(qn("w:val"))
        ilvl = num.find(qn("w:ilvl")).get(qn("w:val")) if num.find(qn("w:ilvl")) is not None else "0"
        numbering = doc.part.numbering_part.element
        num_el = next(n for n in numbering.findall(qn("w:num")) if n.get(qn("w:numId")) == num_id)
        abstract = num_el.find(qn("w:abstractNumId")).get(qn("w:val"))
        override = next((o for o in num_el.findall(qn("w:lvlOverride")) if o.get(qn("w:ilvl")) == ilvl), None)
        lvl = next(lv for a in numbering.findall(qn("w:abstractNum")) if a.get(qn("w:abstractNumId")) == abstract
                   for lv in a.findall(qn("w:lvl")) if lv.get(qn("w:ilvl")) == ilvl)
        fmt = lvl.find(qn("w:numFmt")).get(qn("w:val"))
        text = lvl.find(qn("w:lvlText")).get(qn("w:val"))
        start = int(lvl.find(qn("w:start")).get(qn("w:val"))[:9]) if lvl.find(qn("w:start")) is not None else 1
        if override is not None and override.find(qn("w:startOverride")) is not None:  # "Restart at 3"
            start = int(override.find(qn("w:startOverride")).get(qn("w:val"))[:9])
    except (AttributeError, StopIteration, KeyError, NotImplementedError, ValueError, TypeError):
        return None
    if fmt != "decimal" or "%" not in text:
        return None  # bullets and lettered lists carry no reference number
    key = (num_id, ilvl)
    counters[key] = counters.get(key, start - 1) + 1
    for deeper in [k for k in counters if k[0] == num_id and int(k[1]) > int(ilvl)]:
        del counters[deeper]  # a new item at this level restarts the levels below it
    label = re.sub(r"%(\d)", lambda m: str(counters.get((num_id, str(int(m.group(1)) - 1)), 1)), text)
    return f"[{counters[key]}]" if re.fullmatch(r"\W*\d+\W*", label) else label  # "1", "(1)", "1:" -> [1]


def _all_paragraphs(doc) -> list:
    """Body paragraphs in reading order, including tables (two-column templates) and content controls
    (Word's own Bibliography block lives in a w:sdt that python-docx's iterators skip)."""
    from docx.oxml.ns import qn
    from docx.text.paragraph import Paragraph

    out = []
    parent = doc._body

    def walk(el):
        for child in el.iterchildren():
            if child.tag == qn("w:p"):
                out.append(Paragraph(child, parent))
            elif child.tag == qn("w:tbl"):
                for tr in child.findall(qn("w:tr")):
                    for tc in tr.findall(qn("w:tc")):
                        walk(tc)
            elif child.tag in (qn("w:customXml"), qn("w:smartTag")):
                walk(child)
            elif child.tag == qn("w:sdt"):
                content = child.find(qn("w:sdtContent"))
                if content is not None:
                    walk(content)

    walk(doc.element.body)
    return out


def find_references_docx(doc, start_text: str | None = None) -> tuple[list[Located], object | None]:
    paras = _all_paragraphs(doc)
    texts = [para_text(p).strip() for p in paras]
    starts = [i for i, t in enumerate(texts)
              if (t.lower().startswith(start_text.lower()) if start_text else is_heading_text(t))]
    if not starts:
        return [], None
    # the last heading that real entries follow (a table of contents also says "References", and a later
    # "Sources" line may head prose); if none qualifies, the last one, which then has to earn its entries
    # every heading that real entries follow: a thesis has one list per chapter (a table of contents also says
    # "References", and a later "Sources" line may head prose); if none qualifies, the last one, which then has
    # to earn its entries
    real = [i for i in starts if any(looks_like_entry(t) for t in [x for x in texts[i + 1:i + 8] if x][:3])]
    chosen = real if (real and not start_text) else [real[-1] if real else starts[-1]]

    def one(start: int, n0: int) -> tuple[list[Located], object | None]:
        heading = paras[start]
        head_level = _heading_level(heading)
        weak = _heading_key(texts[start]) in WEAK_HEADINGS
        out: list[Located] = []
        n, gap = n0, 0
        carry = cell_label = ""
        counters: dict = {}
        for p in paras[:start + 1]:
            _list_label(doc, p, counters)  # a body list sharing the numbering shifts the entries' numbers
        for p in paras[start + 1:]:
            label = _list_label(doc, p, counters)  # Word numbers every list paragraph, empty ones too
            t = para_text(p).strip()
            if not t:
                continue
            if re.fullmatch(r"\[\d{1,4}\]|\d{1,4}\.", t):  # a table layout: "[1]" in one cell, the entry in the next
                cell_label = t
                continue
            if cell_label:
                t, cell_label = f"{cell_label} {t}", ""
            level = _heading_level(p)
            top = head_level if head_level is not None else 1  # a bold "References" line: Heading 2+ are sub-headings
            if is_stop(t) or is_heading_text(t) or (level is not None and level <= top):
                break
            if len(out) >= MAX_ENTRIES:
                break  # a crafted list of thousands must not make refmark hammer the indexes
            if level is not None:
                continue  # a sub-heading inside the list ("Journal articles", "Preprints")
            if out and re.fullmatch(r"(?:https?://|doi:\s*|10\.\d{4,9}/)\S+", t, re.I):
                last = out[-1]  # the link or DOI of the entry above, put in a paragraph of its own
                out[-1] = Located(parse_reference(f"{last.ref.raw} {t}", last.ref.index), last.paragraph)
                continue
            # a typed bullet or letter before the entry ("• ", "a) ", "[S1] ") is layout, not part of it
            t = re.sub(r"^\s*(?:[•·▪◦‣∙*†‡§–-]|\(?[a-z]\)|[ivx]{1,4}\.|\[S?\d{1,3}(?:,\s*\d{1,3})*\])\s+(?=\S)",
                       lambda m: m.group(0) if re.match(r"\s*\[\d+\]", m.group(0)) else "", t)
            if label and not re.match(r"\s*(?:\[\d+\]|\d+[.)])\s", t):
                t = f"{label} {t}"  # Word auto-numbering: the number the reader sees, for [n] citations
            if carry:
                t, carry = f"{carry} {t}", ""
            if (out and not ENTRY_START.match(t) and not re.match(r"\s*(?:\[\d+\]|\d{1,4}[.)])\s", t)
                    and not is_prose(t) and len(t) < 300 and out[-1].paragraph is not None
                    and _continues(out[-1].ref.raw.rstrip(), t)):
                last = out[-1]  # the rest of an entry pasted from a PDF as its own paragraph: "Nature, 521, 436-444."
                out[-1] = Located(parse_reference(f"{last.ref.raw} {t}", last.ref.index), p)
                continue
            if _author_only(t):
                carry = t  # "LeCun, Y., Bengio, Y., & Hinton, G." on a line of its own: the year comes next
                continue
            refs: list[str] = []
            lead = ""
            for x in (x.strip() for x in re.split(r"[\n\v]+", t) if x.strip()):
                if lead:
                    x, lead = f"{lead} {x}", ""
                if not refs and _author_only(x):
                    lead = x  # "LeCun, Y., Bengio, Y., & Hinton, G." + Shift+Enter + "(2015). Deep learning ..."
                    continue
                if looks_like_entry(x) and (not refs or ENTRY_START.match(x)):
                    refs.append(x)  # entries separated by Shift+Enter
                elif refs and not is_prose(x):
                    refs[-1] += " " + x  # the rest of an entry wrapped with Shift+Enter (pasted from a PDF)
            if not refs:
                gap += 1
                if gap >= MAX_GAP:  # also before the first entry: prose under a stray heading is never sent
                    break
                continue
            gap = 0
            for part in refs:
                n += 1
                out.append(Located(parse_reference(part, n), p))
        out = trim_tail(out, lambda loc: loc.ref.raw)
        if weak and sum(bool(STRICT_ENTRY.search(loc.ref.raw)) for loc in out) < 3:
            return [], None  # "Sources" over a few paragraphs of prose: not a reference list, send nothing
        return out, heading

    located: list[Located] = []
    heading = None
    for start in chosen:
        part, h = one(start, len(located))
        if part:
            located += part
            heading = h
    return located, heading


def _author_only(t: str) -> bool:
    """A line holding only the authors of an entry, whose year and title follow on the next line."""
    return not YEAR_RE.search(t) and len(t) < 200 and bool(
        re.search(r"(?:,|&|\band)\s*$", t)
        or re.fullmatch(r"(?:\s*(?:&|and)?\s*[A-Z][\w'’-]+,\s*(?:[A-Z]\.\s*-?)+,?)+\s*", t))


def _continues(prev: str, t: str) -> bool:
    """`t` (its own paragraph) is the rest of the entry `prev`: a lower-case run-on, the end of an entry broken
    mid-sentence ("... (2015). Deep" + "learning. Nature, 521 ..."), or a volume and pages line."""
    if re.match(r"[A-Z][A-Za-z ]{1,25}:\s|(?:confidential|secret|internal|draft|todo|note)\b", t, re.I) \
            and not re.match(r"[A-Z][a-z]+(?:\s[A-Z][a-z]+)?:\s+[A-Z][^.]*\d", t):
        return False  # "Confidential: ..." under the list is a note, not the end of an entry
    if t[:1].islower():
        return True
    unfinished = not prev.endswith(".") and not re.search(r"(?:https?://\S+|10\.\d{4,9}/\S+|\d+\s*[-–]\s*\d+)$", prev)
    if unfinished and not YEAR_RE.search(t):
        return True
    return (len(t) < 120 and not YEAR_RE.search(t) and re.search(r"\d+\s*(?:\(\d+\))?\s*[,:]\s*\d+\s*[-–]\s*\d+", t)
            is not None)


def _text_heading(lines: list[str]) -> int | None:
    """Index of the reference heading in a text file: the last one that real entries follow, else the last."""
    starts = [i for i, line in enumerate(lines) if is_heading_text(line.strip().lstrip("#").strip())]
    if not starts:
        return None
    return next((i for i in reversed(starts)
                 if any(looks_like_entry(x.strip()) for x in [y for y in lines[i + 1:i + 12] if y.strip()][:3])),
                starts[-1])


def body_text(text: str) -> list[str]:
    """Paragraphs before the reference heading of a text file ([] when there is no heading)."""
    lines = text.splitlines()
    start = _text_heading(lines)
    if start is None:
        return []
    after = []
    for i in range(start + 1, len(lines)):  # text after the list (appendix) counts too
        if is_stop_line(lines, i):
            after = lines[i:]
            break
    return [" ".join(b.split()) for b in re.split(r"\n\s*\n", "\n".join(lines[:start] + [""] + after))
            if b.strip()]


def _wrap_join(lines: list[str]) -> str:
    """Hard-wrapped lines to one entry: "ex-" + "posure" -> "ex-posure" (matched as "exposure" later)."""
    return re.sub(r"(\w)-\s+(?=[a-z])", r"\1", " ".join(" ".join(lines).split()))  # "Convolu-" + "tional"


LINK_ONLY = re.compile(r"(?:https?://|doi:\s*|10\.\d{4,9}/)\S+(?:\s*\((?:accessed|retrieved)[^)]*\)\.?)?", re.I)
NUMBERED_LINE = re.compile(r"\s*(?:\[\d{1,4}\]|\(\d{1,4}\)|\d{1,4}[.)])\s")


def find_references_text(text: str, start_text: str | None = None) -> list[Located]:
    lines = text.splitlines()
    if start_text:
        heading = next((i for i, ln in enumerate(lines)
                        if ln.strip().lstrip("#").strip().lower().startswith(start_text.lower())), None)
        if heading is None:
            return []
    else:
        heading = _text_heading(lines)
    headingless = heading is None
    head_text = "" if heading is None else text.splitlines()[heading].strip().lstrip("#").strip()
    start = 0 if heading is None else heading + 1
    rest = lines[start:]
    for i in range(len(rest)):  # the list ends at the next Markdown heading or closing section
        if is_stop_line(rest, i):
            rest = rest[:i]
            break
    # Markdown bullets and bold ("- **Smith, J.** (2020) ...") are layout, not part of the reference
    def plain(ln: str) -> str:
        ln = re.sub(r"\\([\[\]().*_#+\-!>{}])", r"\1", ln)  # pandoc / Word / Notion escapes: "\[1\]", "1\."
        ln = re.sub(r"\[([^\]]*)\]\((https?://[^)\s]+)\)",  # Markdown link: keep a real title and the address
                    lambda m: m.group(2) if re.fullmatch(r"\s*(?:https?://\S*|10\.\S*|link|pdf|doi|url|here)?\s*", m.group(1), re.I)
                    else f"{m.group(1)} {m.group(2)}", ln)
        ln = re.sub(r"<!--.*?-->|^\s*```.*$", "", ln)  # HTML comments and code fences of notes apps
        ln = re.sub(r"^(\s*)(?:[-•*+]\s+)?(?:\[[ xX]\]\s+)?(?:\[\[[^\]]*\]\]:?\s*)?", r"\1", ln)  # "- [x] [[Note]]: "
        ln = re.sub(r"(?<![\w&/#])#[A-Za-z][\w/-]*", "", ln.replace("**", "").replace("__", ""))  # #tags
        ln = re.sub(r"(?<![\w_])_(\S(?:[^_]*?\S)?)_(?![\w_])", r"\1", ln)  # _italic_
        return re.sub(r"(?<![\w*])\*(\S(?:[^*]*?\S)?)\*(?![\w*])", r"\1", ln)  # *italic journal*
    rest = re.sub(r"<!--.*?(?:-->|\Z)", "", "\n".join(rest), flags=re.S).split("\n")  # comments over several lines
    rest = [plain(ln) for ln in rest]
    blocks: list[str] = []
    for block in re.split(r"\n\s*\n", "\n".join(rest)):
        raw_lines = [ln for ln in block.splitlines() if ln.strip()]
        # an indented line under an entry ("  45–67. https://doi.org/...") continues it (a hanging indent)
        lines: list[str] = []
        for ln in raw_lines:
            if lines and len(ln) - len(ln.lstrip()) > 1 and not ENTRY_START.match(ln.strip()):
                lines[-1] += " " + ln.strip()
            else:
                lines.append(ln.strip())
        # a line of prose under an entry (a note to self) is not part of it, and is never sent
        lines = [ln for i, ln in enumerate(lines) if not (i and YEAR_RE.search(lines[i - 1]) and lines[i - 1].endswith((".", ")")) and (PROSE_START.match(ln) or (
            (is_prose(ln) or re.search(r"\b(?:we|our|us|my|I)\b", ln)) and not ENTRY_START.match(ln) and len(ln.split()) >= 5)))]
        numbered = sum(bool(NUMBERED_LINE.match(ln)) for ln in lines) >= 2
        links = sum(bool(LINK_ONLY.fullmatch(ln)) for ln in lines)
        if not numbered and sum(bool(ENTRY_START.match(ln)) for ln in lines) < 2 and not (links >= 2 and links == len(lines) - (len(lines) > links)):
            if lines and all(LINK_ONLY.fullmatch(ln) for ln in lines) and blocks:
                blocks[-1] = _wrap_join([blocks[-1], *lines])  # the entry's link after a blank line
            elif lines:  # one entry, perhaps wrapped; a caption or note under it is kept apart
                group = [lines[0]]
                for ln in lines[1:]:
                    if (_continues(" ".join(group), ln) or LINK_ONLY.fullmatch(ln)
                            or (re.search(r"(?:,|&|\band)\s*$", group[-1]) and not YEAR_RE.search(group[-1]))
                            or not (YEAR_RE.search(" ".join(group)) and re.search(r"[.)]\s*$", group[-1]))):
                        group.append(ln)
                    else:
                        blocks.append(_wrap_join(group))
                        group = [ln]
                blocks.append(_wrap_join(group))
            continue
        parts: list[list[str]] = []
        for ln in lines:  # one entry per line; a line that does not start an entry continues the one before
            starts = (NUMBERED_LINE.match(ln) is not None if numbered
                      else bool(ENTRY_START.match(ln) or looks_like_entry(ln)))
            open_authors = parts and re.search(r"(?:,|&|\band)\s*$", parts[-1][-1]) and not YEAR_RE.search(parts[-1][-1])
            link_only = parts and all(LINK_ONLY.fullmatch(x) for x in parts[-1])  # a list of bare DOIs or links
            # in an unnumbered list, a line continues the entry above only if it reads as its rest: a caption or
            # note right under the last entry ("Figure 3. ...", "Author's note: ...") is kept apart, never sent
            follows = numbered or LINK_ONLY.fullmatch(ln) or open_authors or (parts and _continues(" ".join(parts[-1]), ln))
            if parts and not link_only and ((not starts and follows) or LINK_ONLY.fullmatch(ln) or open_authors):
                parts[-1].append(ln)
            else:
                parts.append([ln])
        blocks += [_wrap_join(p) for p in parts]
    if headingless and (sum(looks_like_reference(b) for b in blocks) < 0.8 * len(blocks)
                        or sum(looks_like_entry(b) for b in blocks) < 2):  # one sentence with a year is not a list
        return []  # no heading and mostly prose: not a reference list, send nothing
    refs, gap = [], 0
    for b in blocks:
        if looks_like_entry(b):
            refs.append(b)
            gap = 0
        else:
            gap += 1
            if gap >= MAX_GAP:  # also before the first entry: prose under a stray heading is never sent
                break
    refs = trim_tail(refs)
    if (heading is not None and _heading_key(head_text) in WEAK_HEADINGS
            and sum(bool(STRICT_ENTRY.search(r)) for r in refs) < 3):
        return []  # "Sources" over prose: not a reference list, send nothing
    return [Located(parse_reference(r, i + 1), None) for i, r in enumerate(refs)]


ICON = {"VERIFIED": "✅", "MISMATCH": "⚠️", "RETRACTED": "⛔", "NOT_FOUND": "❌", "UNCHECKED": "❔", "WEB": "🌐",
        "STANDARD": "📘"}
LABEL = {"VERIFIED": "Verified", "MISMATCH": "Details do not match", "RETRACTED": "Retracted paper",
         "NOT_FOUND": "Not found - check by hand", "UNCHECKED": "Could not check (network)",
         "WEB": "Web source", "STANDARD": "Technical standard"}
FINE = ("VERIFIED", "WEB", "STANDARD")
# run shading, not Word "highlight": highlight is hidden in some viewers (Quick Look, Word with highlighting off)
SHADE = {"MISMATCH": "FFF2CC", "RETRACTED": "F4B6B6", "NOT_FOUND": "FADBE6", "UNCHECKED": "E7E6E6"}


def _shade_paragraph(p, fill: str) -> None:
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    ppr = p._p.get_or_add_pPr()
    for old in ppr.findall(qn("w:shd")):
        if old.get(qn("w:fill")) not in (None, "auto", *SHADE.values()):
            return  # the author's own shading stays; the comment still flags the entry
        ppr.remove(old)
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), fill)
    # schema order: shd sits before spacing/ind/jc etc.; inserting via insert_element_before keeps Word happy
    ppr.insert_element_before(shd, "w:tabs", "w:suppressAutoHyphens", "w:kinsoku", "w:wordWrap",
                              "w:overflowPunct", "w:topLinePunct", "w:autoSpaceDE", "w:autoSpaceDN", "w:bidi",
                              "w:adjustRightInd", "w:snapToGrid", "w:spacing", "w:ind", "w:contextualSpacing",
                              "w:mirrorIndents", "w:suppressOverlap", "w:jc", "w:textDirection",
                              "w:textAlignment", "w:textboxTightWrap", "w:outlineLvl", "w:divId", "w:cnfStyle",
                              "w:rPr", "w:sectPr", "w:pPrChange")


def _shade(run, fill: str) -> None:
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    rpr = run._r.get_or_add_rPr()
    for old in rpr.findall(qn("w:shd")):
        if old.get(qn("w:fill")) not in (None, "auto", *SHADE.values()):
            return
        rpr.remove(old)
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), fill)
    # schema order: shd comes before these (Word reports a damaged file otherwise)
    rpr.insert_element_before(shd, "w:fitText", "w:vertAlign", "w:rtl", "w:cs", "w:em", "w:lang",
                              "w:eastAsianLayout", "w:specVanish", "w:oMath", "w:rPrChange")


def _own_runs(p) -> list:
    """w:r elements of this paragraph, including hyperlinks and content controls (Zotero, Mendeley and Word's
    own citations sit in those), but not runs of text boxes anchored in it, which are other paragraphs."""
    from docx.oxml.ns import qn

    box, ins = qn("w:txbxContent"), qn("w:ins")
    out = []
    for r in p._p.iter(qn("w:r")):
        a = r.getparent()
        while a is not None and a is not p._p and a.tag != box and not (a.tag == ins and a.get(qn("w:author")) == "refmark"):
            a = a.getparent()
        if a is p._p:  # also skips refmark's own tracked insertions: a comment there would vanish on Reject
            out.append(r)
    return out


def _run_text(r) -> str:
    from docx.oxml.ns import qn

    return "".join(t.text or "" for t in r.iter(qn("w:t")) if t.getparent() is r)


def _superscript_is_citation(before: str, sup: str) -> bool:
    """A superscript number is a citation after a word or punctuation ("disease¹,²", "shown.³") or after a year
    ("in 2015¹"); it is a power or unit after a short symbol or a number ("m²", "cm³", "R²", "s⁻¹", "10³")."""
    if not before or sup.lstrip().startswith(("-", "–")):
        return False
    if before[-1].isdigit():
        return re.search(r"(?<!\d)(?:19|20)\d{2}$", before) is not None
    if before[-1] in ")]":
        return False
    word = re.search(r"([^\W\d_]+)$", before)
    return not (word and len(word.group(1)) <= 3)


def citation_text(p) -> str:
    """Paragraph text for the citation check: superscript citation numbers ("deep nets¹,³⁻⁵", as Nature and
    Vancouver styles write them) become bracketed citations, " [1,3-5]"; powers and units stay as they are."""
    from docx.oxml.ns import qn

    out, sup = [], ""

    def flush():
        before = "".join(out)
        out.append(f" [{sup.strip(' ,')}]" if _superscript_is_citation(before, sup) else sup)
    for r in _own_runs(p):
        text = re.sub(r"[\n\t]", " ", _visible_text(r))  # "shown by<br/>Kingma": the break is a space
        va = r.find(f"{qn('w:rPr')}/{qn('w:vertAlign')}")
        if va is not None and va.get(qn("w:val")) == "superscript" and re.fullmatch(r"[\d,\s–\-]+", text or "x"):
            sup += text
            continue
        if sup:
            flush()
            sup = ""
        out.append(text)
    if sup:
        flush()
    return "".join(out)


def para_text(p) -> str:
    """All visible text of a paragraph (python-docx's Paragraph.text skips content controls). refmark's own
    pending insertions are read as if accepted, so a copy made with --fix can be checked again."""
    from docx.oxml.ns import qn

    box, gone = qn("w:txbxContent"), (qn("w:del"), qn("w:moveFrom"))
    hidden = _hidden_styles(p)
    pstyle = p._p.find(f"{qn('w:pPr')}/{qn('w:pStyle')}")
    para_hidden = pstyle is not None and pstyle.get(qn("w:val")) in hidden
    out = []
    for r in p._p.iter(qn("w:r")):
        a = r.getparent()
        while a is not None and a is not p._p and a.tag != box and a.tag not in gone:
            a = a.getparent()
        if a is not p._p:
            continue  # a text box (another paragraph), or deleted text
        rstyle = r.find(f"{qn('w:rPr')}/{qn('w:rStyle')}")
        own = r.find(f"{qn('w:rPr')}/{qn('w:vanish')}")
        if own is None and (para_hidden or (rstyle is not None and rstyle.get(qn("w:val")) in hidden)):
            continue  # hidden by its character or paragraph style
        out.append(_visible_text(r))
    return "".join(out)


def _hidden_styles(p) -> set:
    """Style ids whose formatting hides text (w:vanish, also through basedOn), cached per document."""
    from docx.oxml.ns import qn
    try:
        root = p.part.styles.element
    except (AttributeError, KeyError, NotImplementedError):
        return set()
    cached = _HIDDEN.get(id(root))
    if cached is not None:
        return cached
    styles = {s.get(qn("w:styleId")): s for s in root.findall(qn("w:style"))}

    def hides(sid: str, depth: int = 0) -> bool:
        s = styles.get(sid)
        if s is None or depth > 20:
            return False
        v = s.find(f"{qn('w:rPr')}/{qn('w:vanish')}")
        if v is not None:
            return v.get(qn("w:val")) not in ("0", "false", "off")
        base = s.find(qn("w:basedOn"))
        return base is not None and hides(base.get(qn("w:val")), depth + 1)
    _HIDDEN[id(root)] = found = {sid for sid in styles if hides(sid)}
    return found


_HIDDEN: dict = {}


def _visible_text(r) -> str:
    """Run text as the reader sees it: line breaks, tabs and non-breaking hyphens included."""
    from docx.oxml.ns import qn
    out = []
    v = r.find(f"{qn('w:rPr')}/{qn('w:vanish')}")
    if v is not None and v.get(qn("w:val")) not in ("0", "false", "off"):
        return ""  # hidden text: the reader does not see it, so it is not part of the reference
    for c in r:
        if c.tag == qn("w:t"):
            out.append(re.sub("[\u00ad\u200b-\u200d\u2060\ufeff]", "", c.text or ""))  # soft hyphen, zero-width
        elif c.tag in (qn("w:br"), qn("w:cr")):
            out.append("\n")
        elif c.tag == qn("w:tab"):
            out.append("\t")
        elif c.tag in (qn("w:noBreakHyphen"), qn("w:softHyphen")):
            out.append("-" if c.tag == qn("w:noBreakHyphen") else "")
    return "".join(out)


def body_paragraphs(doc, heading, located=()) -> list:
    """The text whose citations are checked (locally only): paragraphs before the reference heading, and after
    the last entry (appendices, tables, captions), but never the entries themselves."""
    paras = _all_paragraphs(doc)
    at = next((i for i, p in enumerate(paras) if heading is not None and p._p is heading._p), None)
    if at is None:
        return []  # heading not found in reading order: check nothing rather than the whole file
    entries = {id(loc.paragraph._p) for loc in located if loc.paragraph is not None}
    if not entries:
        return paras[:at]  # without the entries, where the list ends is unknown: only text before it
    last = max((i for i, p in enumerate(paras) if id(p._p) in entries), default=at)
    return paras[:at] + [p for p in paras[last + 1:] if id(p._p) not in entries]


def note_texts(doc) -> list[str]:
    """Footnote and endnote paragraphs: citations in notes count too (read only, never commented on)."""
    from docx.oxml import parse_xml
    from docx.oxml.ns import qn

    out = []
    for part in doc.part.package.iter_parts():
        if str(part.partname) in ("/word/footnotes.xml", "/word/endnotes.xml"):
            try:
                root = parse_xml(part.blob)
            except Exception:  # a damaged notes part must not stop the check
                continue
            for p in root.iter(qn("w:p")):
                text = "".join(t.text or "" for t in p.iter(qn("w:t"))).strip()
                if text:
                    out.append(text)
    return out


def reference_list_count(texts: list[str]) -> int:
    """How many reference headings are followed by real entries: a thesis with one list per chapter has
    several, and then citations cannot be matched to "the" list."""
    starts = [i for i, t in enumerate(texts) if is_heading_text(t.strip().lstrip("#").strip())]
    return sum(any(looks_like_entry(x.strip()) for x in [y for y in texts[i + 1:i + 8] if y.strip()][:3])
               for i in starts)


def _runs_for(p, needle: str | None = None) -> list:
    """Runs to anchor a comment on: the ones holding `needle` if it can be placed, else the whole paragraph."""
    from docx.text.run import Run

    runs = [Run(r, p) for r in _own_runs(p) if _run_text(r)]
    if needle and runs:
        pos, spans = 0, []
        for r in runs:
            t = _run_text(r._r)
            spans.append((pos, pos + len(t)))
            pos += len(t)
        at = "".join(_run_text(r._r) for r in runs).find(needle)
        if at < 0 and (m := re.fullmatch(r"\s*\[([\d,\s–-]+)\]", needle)):
            sup = _superscript_runs(runs, m.group(1))  # " [1,3]" stands for superscript "1,3" in the text
            if sup:
                return sup
        if at >= 0:
            end = at + len(needle)
            hit = [(r, a) for r, (a, b) in zip(runs, spans) if a < end and b > at]
            if hit:
                first, a0 = hit[0]
                last, a1 = hit[-1]
                first_el = _split_run(first._r, at - a0, keep="right")
                last_el = first_el if len(hit) == 1 else last._r
                last_el = _split_run(last_el, end - (at if len(hit) == 1 else a1), keep="left")
                return [Run(first_el if len(hit) > 1 else last_el, p), Run(last_el, p)]
    return runs


def _superscript_runs(runs: list, digits: str) -> list:
    """The consecutive superscript runs whose text is `digits` ("1,3", "2–5")."""
    from docx.oxml.ns import qn

    def sup(r) -> bool:
        va = r._r.find(f"{qn('w:rPr')}/{qn('w:vertAlign')}")
        return va is not None and va.get(qn("w:val")) == "superscript"
    want = re.sub(r"\s", "", digits)
    for i, r in enumerate(runs):
        group, text = [], ""
        for r2 in runs[i:]:
            if not sup(r2):
                break
            group.append(r2)
            text += re.sub(r"\s", "", _run_text(r2._r))
            if text == want:
                return group
    return []


def remove_own_comments(doc) -> None:
    """Take out the comments and shading an earlier refmark run left, so a re-check does not stack new
    comments on stale ones. Other people's comments are left as they are."""
    from docx.oxml.ns import qn
    try:
        root = doc.part._comments_part.element
    except (AttributeError, KeyError):
        return
    ids = set()
    for c in list(root.findall(qn("w:comment"))):
        if c.get(qn("w:author")) == "refmark":
            ids.add(c.get(qn("w:id")))
            root.remove(c)
    if not ids:
        return
    body = doc.element.body
    marked = {el.getparent() for el in body.iter(qn("w:commentRangeStart")) if el.get(qn("w:id")) in ids}
    marked = {p if p.tag == qn("w:p") else next(p.iterancestors(qn("w:p")), p) for p in marked}
    for tag in ("w:commentRangeStart", "w:commentRangeEnd"):
        for el in list(body.iter(qn(tag))):
            if el.get(qn("w:id")) in ids:
                el.getparent().remove(el)
    for ref in list(body.iter(qn("w:commentReference"))):
        if ref.get(qn("w:id")) in ids:
            run = ref.getparent()
            run.getparent().remove(run)
    fills = set(SHADE.values())
    for p in marked:  # only where refmark commented: a user's own grey or yellow shading elsewhere stays
        for shd in list(p.iter(qn("w:shd"))):
            if shd.get(qn("w:fill")) in fills:
                shd.getparent().remove(shd)


def _split_run(r, cut: int, keep: str):
    """Split a plain run (formatting + one w:t) at `cut` so a comment can start or end exactly on a citation.
    Returns the part on the `keep` side; runs with fields, tabs or breaks are left whole."""
    import copy

    from docx.oxml.ns import qn

    kids = [k for k in r if k.tag != qn("w:rPr")]
    if r.find(f"{qn('w:rPr')}/{qn('w:rPrChange')}") is not None:
        return r  # another author's tracked formatting carries an id that a copy would duplicate
    if len(kids) != 1 or kids[0].tag != qn("w:t") or not 0 < cut < len(kids[0].text or ""):
        return r
    text = kids[0].text
    left, right = copy.deepcopy(r), copy.deepcopy(r)
    for el, piece in ((left, text[:cut]), (right, text[cut:])):
        t = el.find(qn("w:t"))
        t.text = piece
        t.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
    r.addprevious(left)
    r.addprevious(right)
    r.getparent().remove(r)
    return right if keep == "right" else left


def comment_text(result) -> str:
    lines = [f"{ICON[result.verdict]} refmark: {LABEL[result.verdict]}"]
    lines += [f"• {r}" for r in result.reasons]
    lines += [f"⚠️ {r}" for r in result.issues]
    m = result.match
    if m and result.verdict in ("MISMATCH", "RETRACTED"):
        who = ", ".join(m.authors[:3]) + (" et al." if len(m.authors) > 3 else "")
        lines.append(f'Index record: {who} ({m.year or "n.d."}). "{m.title}"'
                     + (f". {m.venue[:100]}" + ("…" if len(m.venue) > 100 else "") if m.venue else "") + (f". https://doi.org/{m.doi}" if m.doi else ""))
    return "\n".join(lines)


def _xml_safe(text: str) -> str:
    """Characters XML cannot hold (a title from an index may carry them) would make the save fail."""
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]", "", text)


def _problem(res) -> bool:
    return res.verdict not in FINE or bool(res.issues)


def annotate_docx(doc, located: list[Located], results, heading, summary: str,
                  highlight: bool = True, only_problems: bool = False,
                  body_notes: list[tuple[object, str, str]] = ()) -> None:
    """Comment on each reference paragraph, on body paragraphs (body_notes: paragraph, cited text, note)
    and on the heading (summary)."""
    remove_own_comments(doc)
    done = set()
    by_para: dict[int, list] = {}
    for loc, res in zip(located, results):
        by_para.setdefault(id(loc.paragraph), []).append((loc, res))
    for loc, res in zip(located, results):
        pid = id(loc.paragraph)
        if pid in done:
            continue
        done.add(pid)
        group = by_para[pid]
        if only_problems and not any(_problem(r) for _, r in group):
            continue
        p = loc.paragraph
        runs = _runs_for(p) or [p.add_run("")]  # never add visible text to the document
        text = "\n\n".join(comment_text(r) for _, r in group)
        doc.add_comment(runs, text=_xml_safe(text), author="refmark", initials="RM")
        worst = next((r.verdict for v in ("RETRACTED", "NOT_FOUND", "MISMATCH", "UNCHECKED")
                      for _, r in group if r.verdict == v), None)
        if worst is None and any(r.issues for _, r in group):
            worst = "MISMATCH"  # duplicate / uncited / expression of concern: yellow, "look at this"
        if highlight and worst in SHADE:
            for run in _runs_for(p):
                _shade(run, SHADE[worst])
            _shade_paragraph(p, SHADE[worst])  # Word paints commented text grey; the paragraph band stays visible
    notes: dict[tuple[int, str], tuple[object, str, list[str]]] = {}
    for p, cited, note in body_notes:  # one comment per citation, on the citation itself
        if p is None:
            continue  # a footnote: reported in the terminal and the reports, not commented on
        notes.setdefault((id(p), cited), (p, cited, []))[2].append(note)
    for k, (p, cited, lines) in enumerate(notes.values()):
        if k >= 1000:
            break  # thousands of citation notes would make saving slow; all of them are in the terminal report
        runs = _runs_for(p, cited)
        if runs:  # never add text to the body; a paragraph without runs gets no comment
            doc.add_comment(runs, text=_xml_safe("\n".join(lines)), author="refmark", initials="RM")
    if heading is not None:
        hruns = _runs_for(heading) or [heading.add_run("")]
        doc.add_comment(hruns, text=_xml_safe(summary), author="refmark", initials="RM")


def output_path(src: Path, out: str | None) -> Path:
    if out:
        return Path(out)
    return src.with_name(f"{src.stem}.refmark{src.suffix}")
