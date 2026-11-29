"""PDF input (optional: needs pypdf). A PDF cannot be annotated, so it gets the terminal, HTML,
JSON and BibTeX reports. Its text is read locally; as with Word files, only reference strings are sent.

PDF text comes as lines, so entries are rebuilt: a numbered list splits at the next number, an unnumbered one at
a line that starts like an author block, once the entry so far has a year. Hyphenated line ends are rejoined.
"""
from __future__ import annotations

import logging
import re

from .docio import (ENTRY_START, _organisation_entry, is_prose, MAX_GAP, Located, _heading_key, _text_heading, is_heading_text, is_stop_line, looks_like_entry,
                    trim_tail)
from .parse import DOI_RE, URL_RE, YEAR_RE, parse_reference

# lines that follow a reference list in a PDF and never belong to an entry
AFTER_LIST = re.compile(r"(?:(?:figure|fig\.|table|scheme|plate)\s*[A-Z]?\d+[.:]|corresponding author|"
                        r"data availability|abbreviations\b|competing interests|conflicts? of interest|©|"
                        r"received:?\s+\d|accepted:?\s+\d|copyright\b|the authors? (?:declare|thank|acknowledge)|we thank\b|"
                        r"this (?:work|study|research) was (?:supported|funded)|author information|authors?'? contributions?|orcid|"
                        r"publisher'?s note|open access|glossary\b|index\b|tables?\b$|figures?\b$|note\.\s|source:|"
                        r"list of abbreviations|peer review|disclosure|keywords?:|e-?mail(?: address)?:|"
                        r"this page (?:is )?intentionally|supplementary|appendix|acknowledg|date\s*:|date of submission|submitted\b|"
                        r"signature|word count|last updated|i (?:would like to )?(?:thank|acknowledge)|my (?:thanks|gratitude)|"
                        r"further reading|suggested reading|this is an open access article|under the cc[ -]by|creative ?commons|(?:figure|fig\.|table)\s*\d+\b|"
                        r"vitae?\b|\*|correspondence|contact:|tel\.?:|downloaded from|page \d+ of\b|(?-i:[A-Z]{4,}(?:\s+[A-Z]{3,})*)\s*$)",
                        re.I)
NUMBERED = re.compile(r"^\s*(?:\[(\d{1,4})\]|\(?(\d{1,4})[.)]\s|(\d{1,4})\s(?=[A-Z][\w'’-]+,?\s+[A-Z]))")


def pdf_text(path) -> str:
    try:
        from pypdf import PdfReader
    except ImportError as e:
        raise RuntimeError("PDF support needs pypdf: pip install pypdf") from e
    logging.getLogger("pypdf").setLevel(logging.ERROR)  # damaged-but-readable PDFs log noise
    reader = PdfReader(str(path))
    if reader.is_encrypted:
        try:
            reader.decrypt("")  # many PDFs are "encrypted" with an empty password
        except Exception:  # noqa: BLE001 - pypdf raises several types here
            pass
    try:
        pages = [page.extract_text() or "" for page in reader.pages]
    except Exception as e:  # noqa: BLE001
        if "decrypt" in str(e).lower() or type(e).__name__ == "FileNotDecryptedError":
            raise ValueError("the PDF is password-protected; open it, save an unprotected copy and check that")
        raise
    if not pages:
        raise ValueError("the PDF has no pages")
    if not "".join(pages).strip():
        raise ValueError("the PDF has no text layer (a scan?); run OCR on it first")
    import unicodedata
    # ligatures (ﬁ), unmapped glyphs (\x00) and soft hyphens would garble titles that are looked up
    pages = [unicodedata.normalize("NFKC", p).replace("\x00", "").replace("\xad", "") for p in pages]
    return _strip_line_numbers("\n".join(_drop_running_lines(pages)))


def _strip_line_numbers(text: str) -> str:
    """A manuscript with numbered lines ("31 World Health ...", "32 https://...") loses the numbers, which would
    otherwise split and garble entries. Only a run of mostly consecutive numbers on most lines counts."""
    lines = [ln for ln in text.splitlines() if ln.strip()]
    nums = [int(m.group(1)) for ln in lines if (m := re.match(r"\s*(\d{1,4})(?:\s|$)", ln))]
    if len(lines) < 10 or len(nums) < 2:
        return text
    diffs = [b - a for a, b in zip(nums, nums[1:])]
    step = max(set(diffs), key=diffs.count)
    every_line = len(nums) >= 0.6 * len(lines) and step == 1
    every_nth = step in (5, 10) and all(n % step == 0 for n in nums)  # numbers on every 5th or 10th line
    if not (every_line or every_nth) or diffs.count(step) < 0.8 * len(diffs):
        return text
    return "\n".join(re.sub(r"^\s*\d{1,4}(?:\s+|$)", "", ln) for ln in text.splitlines())


PAGE_NO = re.compile(r"^(?:page\s*)?\d{1,4}(?:\s*(?:of|/)\s*\d{1,4})?$", re.I)


def _drop_running_lines(pages: list[str]) -> list[str]:
    """Remove running headers and footers (a line repeated on several pages, page numbers): glued to an entry
    they would distort it and could carry a title or name into the lookup."""
    import math

    def key(line: str) -> str:
        return re.sub(r"\d+", "#", " ".join(line.split()).lower())

    def edges(page: str) -> dict[int, str]:  # line number -> position; heads and feet sit in 2 lines at an edge
        idx = [i for i, ln in enumerate(page.splitlines()) if ln.strip()]
        return {**{i: f"b{j}" for j, i in enumerate(idx[::-1][:2])}, **{i: f"t{j}" for j, i in enumerate(idx[:2])}}

    groups: dict = {}
    inner: dict = {}  # lines away from the edges: a text repeated there is content ("Oxford University Press.")
    for page in pages:
        rows, edge = page.splitlines(), edges(page)
        for i, pos in edge.items():
            groups.setdefault((pos, key(rows[i])), []).append(rows[i])
        for i, ln in enumerate(rows):
            if ln.strip() and i not in edge:
                inner[" ".join(ln.split())] = inner.get(" ".join(ln.split()), 0) + 1
    need = max(2, math.ceil(0.4 * len(pages)))

    def running(lines: list[str]) -> bool:
        """A running head repeats at the same place on most pages, differing at most in one number (the page):
        "J. Foo 12 (2021) 303" / "... 304" is one; "Nature 424, 34 (2010)." / "Nature 431, 12 (2012)." is not."""
        if len(lines) < need or any(inner.get(" ".join(ln.split()), 0) >= 2 for ln in lines):
            return False
        nums = [[int(x) for x in re.findall(r"\d+", ln)] for ln in lines]
        varying = [i for i in range(len(nums[0])) if len({n[i] for n in nums}) > 1]
        if len(varying) == 2:  # "pp. 302-312" / "303-313": both move together with the page
            a, b = varying
            return len({n[b] - n[a] for n in nums}) == 1
        return len(varying) <= 1
    run = {k for k, lines in groups.items() if running(lines)}
    # a footer line that names the publisher ("© 2021 Elsevier ...") may sit a third line from the edge
    tails: dict = {}
    for page in pages:
        for ln in {ln for ln in page.splitlines() if AFTER_LIST.match(ln.strip())}:
            tails[key(ln)] = tails.get(key(ln), 0) + 1
    repeated_tail = {k for k, n in tails.items() if n >= need}
    out, heads = [], set()
    for page in pages:
        lines, edge = [], edges(page)
        for i, ln in enumerate(page.splitlines()):
            t = ln.strip()
            if is_heading_text(t):
                if key(ln) in heads and i in edge:
                    continue  # "References" repeated as a running head on later pages
                heads.add(key(ln))  # the first one is the real heading
                lines.append(ln)
                continue
            if (i in edge and (PAGE_NO.match(t) or (edge[i], key(ln)) in run)) or key(ln) in repeated_tail:
                continue
            lines.append(ln)
        out.append("\n".join(lines))
    return out


def _join(lines: list[str]) -> str:
    """Join wrapped lines; a hyphen at a line end followed by a lower-case letter was a word break."""
    out = ""
    for line in lines:
        line = line.strip()
        if not line:
            continue
        in_link = re.search(r"(?:https?://|doi\.org/|\b10\.\d{4,9}/)\S*$", out)
        if not out or (re.search(r"(?:https?://|doi\.org/|\b10\.\d{4,9}/)(?:\S*[/\-._=])?$", out)
                       and not (out.endswith(".") and re.match(r"[A-Z][a-z]+\s", line))) or (
                in_link and not out.endswith(".") and (" " not in line or line[:1] in "/.-_=?&#)")
                and not re.match(r"\(?\d{4}\)?[.,]?$", line)):  # "…/10.1016/j.wat" + "res.2015.04.020"
            out += line  # a link or DOI broken at the line end continues without a space, hyphen kept
        elif out.endswith("-") and line[:1].islower() and not out.endswith(" -"):
            out = out[:-1] + line
        elif re.search(r"\d[-–]$", out) and line[:1].isdigit():
            out += line  # a page range broken after its dash: "100-" + "112"
        else:
            out += " " + line
    return out


def _starts_entry(line: str, current: str) -> bool:
    """A new unnumbered entry: the entry so far has a year, and this line opens like an author block with a
    year of its own (not one inside a DOI or link, as in "Journal 3(1). https://doi.org/10.1016/j.x.2023.01")."""
    bare = URL_RE.sub(" ", DOI_RE.sub(" ", line))
    dated = r"(?:n\.\s?d\.|in press|forthcoming)"
    if current.rstrip().endswith((",", "&", " and")):
        return False  # the author list goes on (a column or page break inside it)
    dated_now = bool(YEAR_RE.search(URL_RE.sub(" ", DOI_RE.sub(" ", current))) or re.search(dated, current, re.I))
    opens = bool(ENTRY_START.match(line) or _organisation_entry(line) or re.match(r"[A-Z][\w&’' .-]{1,80}\.\s+\(" + dated, line, re.I))
    particle = re.match(r"(?:van|von|de|da|del|della|di|du|la|le|al|el|ten|ter|dos|das)\b", line)
    if re.match(r"(?:accessed|retrieved|available)\b", line, re.I):
        return False  # MLA "Accessed 4 Mar. 2021." finishes the entry above
    finished = current.rstrip().endswith(".")
    if dated_now and finished and particle and re.match(r"(?:\w+\s+){1,3}[A-Z][\w'’-]+,\s+[A-Z]\.", line):
        return True  # "van der Berg, A., de Souza, M., &" (the year is on the next line)
    if dated_now and finished and re.search(r"(?:\d{4}[^.]*;\s*\d+.*|\d{4};?)\.$", current) and \
            re.match(r"[A-Z][a-z]+ [A-Z]{1,3}[,.]", line) and not ENTRY_END.fullmatch(line):
        return True  # Vancouver: "... 2016;29:1-12." then "Brown T. The art of ..."
    if not (dated_now and opens) or (line[:1].islower() and not particle):  # "van der Berg, A. (2020)."
        return False
    # Chicago and MLA put the year at the end: after a finished entry, an author block opens the next one
    return bool(YEAR_RE.search(bare[:160]) or re.search(dated, bare[:160], re.I)
                or (current.rstrip().endswith(".") and re.match(r"[^\W\d_][\w'’-]+,\s+[A-Z]", line)))


def _complete(entry: str) -> bool:
    """An entry that already ends like a finished reference (a whole DOI or link, or page numbers), so the next
    line is not its continuation: a paragraph of text after the list must not be glued on and sent."""
    return bool(re.search(r"(?:(?:https?://|www\.|doi\.org/|\b10\.\d{4,9}/)\S*[^\s/\-._=]\.?|\d+\s*[-–]\s*\d+\.)$", entry))


def _ends_entry(current: str, line: str) -> bool:
    """`current` is a finished reference and `line` does not continue it (a link, a lower-case run-on)."""
    tail = re.match(r"(?:https?://|doi\s*:|doi\.org/|10\.\d{4,9}/|[\[(]?(?:accessed|retrieved|available|online)|"
                    r"\(\d{4}[a-z]?\))",  # Nature puts the year last: "... 22-27" + "(2021)."
                    line, re.I)
    particle = re.match(r"(?:van|von|de|da|del|della|di|du|la|le|al|el|ten|ter|dos|das)\s+[A-Z]", line)
    if tail or (line[:1].islower() and not particle):
        return False
    if re.search(r"(?:https?://|doi\.org/|\b10\.\d{4,9}/?)\S*$", current) and (line[:1] in "/.-_=?&#)" or " " not in line):
        return False  # the rest of a link broken at the line end: "…doi.org/10.1016" + "/j.watres.2015.04.020"
    if re.match(r"\d{1,3}[.)]\s", line) and is_prose(line[3:]) and YEAR_RE.search(current):
        return True  # a numbered footnote under an author-year list: "1. This is a footnote about ..."
    if re.match(r"(?-i:[A-Z]{4,}):\s|(?:draft|confidential|internal)\b", line, re.I) and YEAR_RE.search(current):
        return True  # "SECRET: internal draft, do not cite"
    if _complete(current) or AFTER_LIST.match(line):
        return True
    if not current.rstrip().endswith(".") or not (YEAR_RE.search(current) or re.search(r"n\.\s?d\.", current)):
        return False
    if re.search(r"(?:\(\d{4}[a-z]?\)|\(n\.\s?d\.\))\.$", current.rstrip()):
        return False  # "Smith, J. (2020)." alone: the title is on the next line
    # after a finished entry ("... Geneva: WHO; 2021."): running prose, a footnote ("1 X is defined ..."), or an
    # affiliation ("Department of Things, University of ...") is text after the list
    if ENTRY_START.match(line):
        return False
    return bool((len(line.split()) >= 6 and (is_prose(line) or (len(line.split()) >= 8
                                                                 and re.search(r"\b(?:we|our|us)\b", line))))
                or re.match(r"\d{1,2}\s+[A-Z]", line)
                or re.match(r"(?:department|faculty|school|institute|centre|center|laboratory|division) of\b.*,.*"
                            r"(?:universit|institut|college|hospital|@)", line, re.I))


def split_entries(lines: list[str]) -> list[str]:
    kept: list[str] = []
    for ln in (x.strip() for x in lines):  # a bare number is a page number, unless it ends a broken DOI or link
        if ln and (not ln.isdigit() or (kept and re.search(r"(?:doi|10\.\d{4,9}/|https?://)\S*[-/._=]$", kept[-1], re.I))):
            kept.append(ln)
    lines = kept
    if not lines:
        return []
    # a numbered list may open with a sub-heading ("Books", "Journal articles") or a note: find its first number
    nums = [i for i, ln in enumerate(lines[:10]) if NUMBERED.match(ln)]
    if len(nums) >= 2 and not NUMBERED.match(lines[0]) and not any(YEAR_RE.search(ln) for ln in lines[:nums[0]]):
        lines = lines[nums[0]:]
    first = NUMBERED.match(lines[0])
    entries: list[list[str]] = []
    if first:
        expected = int(first.group(1) or first.group(2) or first.group(3))
        outside = False  # text after a finished numbered entry: never part of the list, never sent
        for ln in lines:
            m = NUMBERED.match(ln)
            num = int(m.group(1) or m.group(2) or m.group(3)) if m else 0
            restart = num == 1 and expected > 3 and looks_like_entry(ln)  # a new list, not a footnote "1 Smith J. This ..."
            if m and (expected <= num <= expected + 10 or restart):  # gaps, a restart
                expected = num
                entries.append([ln])
                expected += 1
                outside = False
            elif entries and not outside and len(ln.split()) <= 3 and ln[:1].isupper() and not re.search(r"[\d.,;:]", ln) and \
                    _join(entries[-1]).rstrip().endswith("."):
                continue  # a sub-heading between numbered entries ("Articles"): not part of either entry
            elif entries and not outside and len(entries[-1]) < 40 and _ends_entry(_join(entries[-1]), ln):
                outside = True
            elif entries and not outside:
                entries[-1].append(ln)
    else:
        orphan = False  # the current chunk began after a finished entry and has no year yet
        for ln in lines:
            current = _join(entries[-1]) if entries else ""
            fresh = orphan and not YEAR_RE.search(current) and _starts_entry(ln, ln)
            if not entries or _starts_entry(ln, current) or fresh or len(entries[-1]) >= 40:  # no entry is 40 lines
                entries.append([ln])
                orphan = False
            elif _ends_entry(current, ln):
                entries.append([ln])
                orphan = True
            else:
                entries[-1].append(ln)
    if entries:
        entries[-1] = _trim_last(entries[-1])
    return [_join(e) for e in entries]


ENTRY_END = re.compile(r"(?:(?:1[5-9]|20)\d{2}[a-z]?\)?\.?|\d+\s*[-–]\s*\d+\.?|\bpp?\.\s*\d+(?:\s*[-–]\s*\d+)?\.?|"
                       r"\d+\s*\(\d+\)\S*\.?|(?:Press|Publishing|Publishers|Books|Verlag|Inc|Ltd|LLC|GmbH|Springer|"
                       r"Elsevier|Wiley|Routledge|Sons)\.?|\(\s*(?:accessed|retrieved)[^)]*\)\.?)\s*$", re.I)


def _trim_last(lines: list[str]) -> list[str]:
    """The last entry of a list ends at its last line that ends like a reference (a year, pages, a publisher, a
    link): lines after it are whatever follows the list (a bio, a statement, author names) and are not sent."""
    ends = [i for i, ln in enumerate(lines) if ENTRY_END.search(ln) or re.match(r"(?:https?://|doi[:.]|10\.\d{4,9}/)", ln)]
    return lines[:ends[-1] + 1] if ends else lines


def find_references_pdf(text: str, start_text: str | None = None) -> tuple[list[Located], list[str]]:
    """(entries, body paragraphs) of a PDF's text."""
    lines = text.splitlines()
    if start_text:
        head = next((i for i, ln in reversed(list(enumerate(lines)))
                     if ln.strip().lower().startswith(start_text.lower())), None)
    else:
        head = _text_heading(lines)
    if head is None:
        return [], []
    rest, tail = [], lines[head + 1:]
    for i, ln in enumerate(tail):
        t = ln.strip()
        if t and rest and is_heading_text(t) and _heading_key(t) == _heading_key(lines[head]):
            continue  # "References (continued)" repeated at the top of a page
        prev = next((r.strip() for r in reversed(rest) if r.strip()), "")
        # "Open access publishing and ..." can also be the wrapped half of a title: only after a finished line
        after = AFTER_LIST.match(t) and (not prev or prev.endswith((".", ")")) or t.startswith(("©", "*")))
        if t and (is_stop_line(tail, i) or (is_heading_text(t) and rest) or after):
            break
        rest.append(ln)
    entries, gap, kept = split_entries(rest), 0, []
    numbered_list = bool(entries and NUMBERED.match(entries[0]))
    for e in entries:
        # in an unnumbered list, "1 See Smith (2020) ..." after it is a footnote, not an entry
        if looks_like_entry(e) and (numbered_list or not re.match(r"\s*(?:\[\d+\]|\(?\d{1,4}[.)\s])", e)):
            kept.append(e)
            gap = 0
        else:
            gap += 1
            if gap >= MAX_GAP:
                break
    body = [b for b in re.split(r"\n\s*\n|(?<=[.!?])\n(?=[A-Z])", "\n".join(lines[:head])) if b.strip()]
    body = [_join(b.splitlines()) for b in body]
    kept = trim_tail(kept)
    return [Located(parse_reference(e, i + 1), None) for i, e in enumerate(kept)], body
