"""LaTeX and BibTeX input.

A .bib file: every entry is checked; author, year, title and DOI come from its fields, so nothing is guessed.
A .tex file: its \\bibliography / \\addbibresource files (or a thebibliography list) are checked, and every
\\cite key is matched to an entry by key, exactly. Only reference data is sent; the .tex text stays local.
"""
from __future__ import annotations

import re
import urllib.parse
from pathlib import Path

from .crosscheck import Cite, CiteReport
from .docio import Located
from .parse import Reference, clean_doi, parse_reference, read_text_file

MAX_BYTES = 20 * 1024 * 1024  # a .bib or .tex larger than this is not a paper


def _filecontents(tex: str) -> tuple[dict, str]:
    """({name: body} of \\begin{filecontents}{name} blocks, tex without them), in linear time."""
    found, out, pos = {}, [], 0
    head = re.compile(r"\\begin\{filecontents\*?\}(?:\[[^\]]*\])?\{([^}]{1,200})\}")
    while (m := head.search(tex, pos)):
        end = tex.find("\\end{filecontents", m.end())
        if end < 0:
            break
        found[m.group(1).strip().lower().removesuffix(".bib")] = tex[m.end():end]
        out.append(tex[pos:m.start()] + " ")
        close = tex.find("}", end)
        pos = close + 1 if close >= 0 else len(tex)
    out.append(tex[pos:])
    return found, "".join(out)


def _braced(text: str, i: int, open_: str, close: str) -> tuple[str, int]:
    """Content of a balanced {...} or (...) group starting at text[i] == open_, and the index after it."""
    depth, j = 0, i
    while j < len(text):
        c = text[j]
        if c == "\\":
            j += 2
            continue
        if c == open_:
            depth += 1
        elif c == close:
            depth -= 1
            if depth == 0:
                return text[i + 1:j], j + 1
        j += 1
    return text[i + 1:], len(text)


WORD = re.compile(r"[\w.:-]+")


def _value(body: str, i: int, strings: dict) -> tuple[str, int]:
    """One field value: {...}, "...", a number or a @string name, joined with #."""
    parts = []
    while i < len(body):
        while i < len(body) and body[i].isspace():
            i += 1
        if i >= len(body):
            break
        c = body[i]
        if c == "{":
            v, i = _braced(body, i, "{", "}")
        elif c == '"':
            j = i + 1
            depth = 0
            while j < len(body) and not (body[j] == '"' and depth == 0 and body[j - 1] != "\\"):
                depth += {"{": 1, "}": -1}.get(body[j], 0)
                j += 1
            v, i = body[i + 1:j], j + 1
        else:
            m = WORD.match(body, i)
            word = m.group(0) if m else ""
            v, i = strings.get(word.lower(), word), i + max(len(word), 1)
        parts.append(v)
        while i < len(body) and body[i].isspace():
            i += 1
        if i < len(body) and body[i] == "#":
            i += 1
            continue
        break
    return "".join(parts)[:5000], i  # "@string{a1 = a0 # a0}" chained 32 times would expand to 4 GB


ENTRY_HEAD = re.compile(r"@\s*(\w+)\s*([{(])")
FIELD_HEAD = re.compile(r"\s*([\w.:-]+)\s*=\s*")


def parse_bib(text: str) -> list[dict]:
    """Entries as {"type", "key", fields...}; @string macros expanded, @comment and @preamble skipped."""
    entries, strings, i = [], {"jan": "January", "feb": "February", "mar": "March"}, 0
    while (at := text.find("@", i)) != -1:
        m = ENTRY_HEAD.match(text, at)
        if not m:
            i = at + 1
            continue
        kind, opener = m.group(1).lower(), m.group(2)
        body, i = _braced(text, m.end() - 1, opener, "}" if opener == "{" else ")")
        if kind in ("comment", "preamble", "xdata", "set"):
            continue
        if kind == "string":
            name, _, rest = body.partition("=")
            strings[name.strip().lower()], _ = _value(rest, 0, strings)
            continue
        key, _, rest = body.partition(",")
        entry, j = {"type": kind, "key": key.strip()}, 0
        while j < len(rest):
            while (c := re.match(r"\s*%[^\n]*", rest[j:])) and c.group(0).strip():
                j += c.end()  # a comment line between fields
            fm = FIELD_HEAD.match(rest, j)
            if not fm:
                break
            val, j = _value(rest, fm.end(), strings)
            entry[fm.group(1).lower()] = val
            while j < len(rest) and rest[j] in " \t\r\n,":
                j += 1
        entries.append(entry)
    return entries


GREEK = dict(zip("alpha beta gamma delta epsilon zeta eta theta iota kappa lambda mu nu xi pi rho sigma tau upsilon "
                 "phi chi psi omega varepsilon varphi Gamma Delta Theta Lambda Xi Pi Sigma Phi Psi Omega ell".split(),
                 "αβγδεζηθικλμνξπρστυφχψωεφΓΔΘΛΞΠΣΦΨΩℓ"))


def _plain(text: str) -> str:
    """LaTeX to plain text for matching: quotes, escaped symbols, accents, braces, commands."""
    text = text.replace("``", "\u201c").replace("''", "\u201d").replace("---", "\u2014")
    text = re.sub(r"(?<![\\\w])`([^`'\n]{1,200})'", "\u2018\\1\u2019", text)  # `single quotes'
    text = re.sub(r"\\[-/]", "", text)  # \- (hyphenation hint), \/ (italic correction)
    text = re.sub(r"\\text(?:sub|super)script\s*\{([^}]*)\}", r"\1", text)
    text = re.sub(r"\\([&%#_])", r"\1", text)
    text = re.sub(r"\\(La)?TeX\b|\\BibTeX\b", lambda m: "BibTeX" if "Bib" in m.group(0) else ("LaTeX" if m.group(1) else "TeX"), text)
    text = re.sub(r"\\([ij])(?![A-Za-z])", r"\1", text)  # dotless i/j under an accent: Garc{\'\i}a
    for cmd, ch in (("textendash", "\u2013"), ("textemdash", "\u2014"), ("textquoteright", "\u2019"),
                    ("textquoteleft", "\u2018"), ("textquotedblleft", "\u201c"), ("textquotedblright", "\u201d")):
        text = re.sub(rf"\\{cmd}(?![A-Za-z])\s*(?:\{{\}})?", ch, text)
    text = re.sub(r"\$([^$]*)\$", lambda m: re.sub(r"[_^]", "", re.sub(
        r"\\([a-zA-Z]+)", lambda g: GREEK.get(g.group(1), ""), m.group(1))), text)  # $\mathcal{O}(n)$ -> O(n)
    accents = {"\"": "\u0308", "'": "\u0301", "`": "\u0300", "^": "\u0302", "~": "\u0303", "c": "\u0327",
               "v": "\u030c", "u": "\u0306", "=": "\u0304", "H": "\u030b", ".": "\u0307",
               "k": "\u0328", "r": "\u030a", "d": "\u0323", "b": "\u0331"}
    accent = re.compile(r"\\(?:([\"'`^~=.])|([cvuHkrdb])(?![A-Za-z]))\s*\{?\s*([A-Za-z][\u0300-\u036f]*)\}?")
    for _ in range(3):  # nested accents ("Nguy\~{\^e}n") resolve from the inside out
        text = re.sub(r"\{([A-Za-z][\u0300-\u036f]+)\}", r"\1", accent.sub(
            lambda m: m.group(3) + accents[m.group(1) or m.group(2)], text))
    text = re.sub(r"\\url\s*\{([^}]*)\}", r"\1", text)
    text = re.sub(r"\\href\s*\{([^}]*)\}\s*\{[^}]*\}", r"\1", text)  # \href{https://doi.org/X}{X}: the target only
    while (m := re.search(r"\\footnote\s*(?=\{)", text)):  # nested braces: "\footnote{See \emph{x}}"
        _, end = _braced(text, m.end(), "{", "}")
        text = text[:m.start()] + " " + text[max(end, m.end() + 1):]
    text = re.sub(r"\\ensuremath\s*\{([^{}]*)\}", lambda m: re.sub(
        r"\\([a-zA-Z]+)", lambda g: GREEK.get(g.group(1), ""), m.group(1)), text)
    text = re.sub(r"\\[,;:!]", " ", text)  # thin spaces: "10\,000"
    text = re.sub(r"\\(ss|o|O|l|L|ae|AE|oe|OE|aa|AA|i)\b(?:\{\}|\s+)?", lambda m: {
        "ss": "ß", "o": "ø", "O": "Ø", "l": "ł", "L": "Ł", "ae": "æ", "AE": "Æ", "oe": "œ",
        "OE": "Œ", "aa": "å", "AA": "Å", "i": "i"}[m.group(1)], text)  # "Stra\ss e" -> "Straße"
    text = re.sub(r"\\(?:emph|textit|textbf|textsc|mathrm|text)\s*\{", "{", text)
    text = re.sub(r"\\[a-zA-Z]+\*?", " ", text).replace("--", "–").replace("~", " ")
    import unicodedata
    return " ".join(unicodedata.normalize("NFC", text.replace("{", "").replace("}", "")).split())


def _split_top(text: str, sep: str) -> list[str]:
    """Split on sep outside braces: "{Johnson and Johnson} and Smith, J." -> two names."""
    parts, depth, start, i = [], 0, 0, 0
    while i < len(text):
        c = text[i]
        depth += {"{": 1, "}": -1}.get(c, 0)
        if depth == 0 and text[i:i + len(sep)].lower() == sep:
            parts.append(text[start:i])
            start = i = i + len(sep)
            continue
        i += 1
    parts.append(text[start:])
    return [p.strip() for p in parts if p.strip()]


def _names(field: str) -> list[str]:
    """'Smith, John and Jane Doe and {World Health Organization}' -> ['Smith, J.', 'Doe, J.', 'World Health ...']."""
    out = []
    for name in _split_top(" ".join(field.split()), " and "):  # exports wrap long author lists over lines
        name = re.sub(r"\s+\d{4}$", "", name)  # DBLP homonym number: "Wei Wang 0001"
        name = re.sub(r",?\s+(?:Jr\.?|Sr\.?|II|III|IV)$|\s+et\s+al\.?$", "", name.strip())  # "Guy L. Steele Jr."
        if not name or name.lower() == "others":
            continue
        braced = name.strip().startswith("{") and name.strip().endswith("}")
        n = _plain(name)
        if braced or "," not in n and len(n.split()) == 1:
            out.append(n)
            continue
        if n.count(",") >= 2:  # "von Last, Jr, First"
            last, first = n.split(",")[0], n.split(",")[2]
        elif "," in n:
            last, _, first = n.partition(",")
        else:
            parts = n.split()
            low = next((i for i, p in enumerate(parts[:-1]) if p[:1].islower()), len(parts) - 1)  # "van der"
            first, last = " ".join(parts[:low]), " ".join(parts[low:])
        initials = " ".join(f"{p[0]}." for p in re.sub(r"[-.]", " ", first).split() if p[:1].isalpha())  # "J.P." -> J. P.
        out.append(f"{last.strip()}, {initials}".strip(", "))
    return out


def bib_reference(entry: dict, index: int) -> Reference:
    """A reference string in APA form built from the fields, with the parsed fields filled in directly."""
    org = entry.get("organization") or entry.get("institution") or ""
    authors = _names(entry.get("author") or entry.get("editor") or (f"{{{org}}}" if org else ""))
    year_m = re.search(r"\d{4}", entry.get("year") or entry.get("date") or "")
    title = _plain(entry.get("title") or entry.get("booktitle") or "")
    if entry.get("subtitle"):
        title = f"{title}: {_plain(entry['subtitle'])}"
    venue = _plain(entry.get("journal") or entry.get("journaltitle") or entry.get("booktitle") or
                   entry.get("publisher") or entry.get("school") or entry.get("institution") or "")
    doi = re.sub(r"^\\url\{|\}$", "", (entry.get("doi") or "").strip())
    doi = re.sub(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)", "", doi, flags=re.I).rstrip(".,;")
    doi = clean_doi(re.sub(r"\\([_&%#])", r"\1", doi))  # a note in the doi field is not a DOI and is never sent
    url = re.sub(r"^\\url\{|\}$", "", (entry.get("url") or (re.search(r"\\url\{([^}]*)\}", entry.get("howpublished") or "")
                                                            or [None, ""])[1] or "").strip())
    url = re.split(r"[?#]", url, maxsplit=1)[0]  # a query string can hold an access token: never send it
    try:
        u = urllib.parse.urlsplit(url)
        url = f"{u.scheme}://{u.hostname}{u.path}" if u.scheme in ("http", "https") and u.hostname else ""  # no user:pw@
    except ValueError:  # "http://[" is not a URL
        url = ""
    eprint = entry.get("eprint") if "arxiv" in (entry.get("archiveprefix") or entry.get("eprinttype") or "").lower() else None
    eprint = (eprint or entry.get("arxivid") or (entry.get("eprint") if re.match(r"\s*arxiv:", entry.get("eprint") or "", re.I)
                                                 else None) or "")
    eprint = re.sub(r"^\s*arxiv:\s*", "", eprint, flags=re.I) or None
    if eprint and not re.fullmatch(r"\d{4}\.\d{4,5}(?:v\d+)?|[a-z-]+(?:\.[A-Z]{2})?/\d{7}", eprint.strip()):
        eprint = None  # only a real arXiv id is sent
    if not eprint and (m := re.search(r"\babs/(\d{4}\.\d{4,5})", entry.get("volume") or "")):
        eprint = m.group(1)  # DBLP CoRR: volume = {abs/1706.03762}
    if not doi and (m := re.search(r"\bdoi:?\s*(10\.\d{4,9}/\S+)", entry.get("note") or "", re.I)):
        doi = clean_doi(m.group(1))
    if len(authors) > 20:  # a collaboration of hundreds: the title must stay inside the length cap
        authors = [*authors[:19], "et al."]
    who = ", ".join(authors[:-1]) + (", & " if len(authors) > 1 else "") + authors[-1] if authors else ""
    kind = {"phdthesis": " [Doctoral dissertation]", "mastersthesis": " [Master's thesis]"}.get(entry.get("type", ""), "")
    raw = (f"{who} ({year_m.group(0) if year_m else 'n.d.'}). {title}{kind}." + (f" {venue}." if venue else "")
           + (f" https://doi.org/{doi}" if doi else "") + (f" arXiv:{eprint}" if eprint else "")
           + (f" {url}" if url and not doi else ""))
    ref = parse_reference(raw[:1000], index)  # a hostile 100 KB title must not slow the parser down
    ref.title, ref.doi = (title or ref.title or "")[:500] or None, doi or ref.doi
    ref.year = int(year_m.group(0)) if year_m else None
    ref.extra["key"] = entry.get("key", "")
    return ref


# every natbib / biblatex citation command (\citep, \Citealt, \parencites, \footcite, \citepalias, \nocite ...),
# but not \newcite-style definitions or the .aux file's \bibcite / \citation
CITE = re.compile(r"\\(?!(?:bibcite|citation|citestyle|setcitestyle|citeindextrue|citetext|footcitetext|newcites|"
                  r"DeclareCite\w*|DeclareMultiCite\w*|AtEvery\w*|AtNext\w*|renewbibmacro|defcitealias)\b)"
                  r"[A-Za-z]*[cC]ite[A-Za-z]*\*?\s*"
                  r"(?:\([^()]{0,300}\)\s*){0,2}"
                  r"((?:(?:\[[^\]\[]{0,300}\]\s*){0,2}\{[^}]{0,2000}\}\s*){1,20})")
INPUT = re.compile(r"\\(?:input|include|subfile|subfileinclude)\s*\{([^}]*)\}|\\(?:sub)?import\*?\s*\{([^}]*)\}\s*\{([^}]*)\}"
                   r"|\\input\s+([^\s{}\\]+)")
BIBRES = re.compile(r"\\(?:bibliography|addbibresource)\s*(?:\[[^\]]*\])?\{([^}]*)\}")
BIBITEM = re.compile(r"\\bibitem\s*(?:\[[^\]]*\])?\s*\{([^}]*)\}")


def _strip_comments(tex: str) -> str:
    """Comments, verbatim-like environments and \\iffalse blocks: text LaTeX never typesets as citations."""
    tex = re.sub(r"(?m)^[ \t]*%.*$", "", tex)  # a commented-out "\begin{verbatim}" must not hide the rest
    tex = _cut_blocks(tex, r"\\begin\{(verbatim|lstlisting|minted|comment|Verbatim)(\*?)\}",
                      lambda m: f"\\end{{{m.group(1)}{m.group(2)}}}")
    tex = re.sub(r"\\(?:verb|lstinline|mintinline(?:\{[^}]*\})?)\*?([^\w\s{])(.*?)\1", " ", tex)
    tex = re.sub(r"(?<!\\)((?:\\\\)*)%.*", r"\1", tex)  # "a \\% note": the % after a line break is a comment
    return _cut_blocks(tex, r"\\iffalse\b", lambda m: "\\fi")


def _cut_blocks(tex: str, opener: str, closer) -> str:
    """Remove each opener ... closer block with str.find, which stays linear when a block never closes (a lazy
    regex would rescan the rest of the file for every opener)."""
    out, pos = [], 0
    pattern = re.compile(opener)
    while (m := pattern.search(tex, pos)) is not None:
        end = tex.find(closer(m), m.end())
        out.append(tex[pos:m.start()])
        if end < 0:
            return "".join(out)  # never closed: LaTeX would not typeset the rest either
        pos = end + len(closer(m))
    return "".join(out) + tex[pos:]


def resolve_crossrefs(entries: list[dict]) -> list[dict]:
    """A child with crossref = {parent} takes the parent's missing fields (year, booktitle, publisher); a parent
    that only serves as a container (proceedings, book referred to by crossref) is not checked on its own."""
    by_key = {e.get("key", "").lower(): e for e in entries}
    parents = set()
    for e in entries:
        parent = by_key.get((e.get("crossref") or "").strip().lower())
        if parent:
            parents.add(id(parent))
            for f in ("year", "date", "booktitle", "publisher", "editor", "journal", "series"):
                if f not in e and f in parent:
                    e[f] = parent[f]
            if "booktitle" not in e and "title" in parent:
                e["booktitle"] = parent["title"]
    return [e for e in entries if id(e) not in parents]


def read_bib_file(path: Path, containers: set | None = None, notes: list | None = None,
                  text: str | None = None) -> list[Located]:
    """Entries of a .bib file (or of `text`, a \\begin{filecontents} block); keys of crossref parents, which are
    not checked, are added to `containers`. Entries with neither title nor author are skipped."""
    text = read_text_file(path) if text is None else text
    parsed = [e for e in parse_bib(text) if e.get("key")]
    every = [e for e in parsed if e.get("title") or e.get("crossref")]  # "Personal communication": nothing to look up
    entries = resolve_crossrefs(every)
    if containers is not None:  # crossref parents and title-less @misc entries exist but are not looked up
        containers.update(e["key"].lower() for e in parsed if e not in entries)
    if notes is not None:
        seen: set = set()
        for e in every:
            k = e["key"].lower()
            if k in seen:
                notes.append(f"{path.name}: the key {e['key']} is used for two entries; citations match the last one")
            seen.add(k)
    return [Located(bib_reference(e, i + 1), None) for i, e in enumerate(entries)]


def _inline(path: Path, root: Path, notes: list[str], depth: int = 0, budget: list | None = None,
            chain: tuple = ()) -> str:
    """The .tex text with \\input / \\include files inlined, only from the main file's folder tree. A file
    that includes itself (directly or round a loop) is read once, and at most 200 files are inlined."""
    budget = budget if budget is not None else [200, 50 * 1024 * 1024]  # files, bytes
    tex = _strip_comments(read_text_file(path))
    chain = (*chain, path.resolve())
    if depth > 10:
        return tex

    def load(m: re.Match) -> str:
        name = (m.group(1) or ((m.group(2) or "") + (m.group(3) or "")) or m.group(4) or "").strip()
        if "\x00" in name:
            return ""
        tried = [(base / cand).resolve() for base in (root, path.parent) for cand in (name, name + ".tex")]
        for f in tried:  # TeX resolves \\input from the main file's folder; the including folder is a fallback
            if f.is_file():
                if root not in f.parents:
                    notes.append(f"{name} is outside the document folder and was not read")
                    return ""
                if f in chain or budget[0] <= 0:
                    notes.append(f"{name} was not read again (it includes itself, or too many files)")
                    return ""
                if f.stat().st_size > MAX_BYTES:
                    notes.append(f"{name} is too large to read")
                    return ""
                budget[1] -= f.stat().st_size
                if budget[1] < 0:
                    notes.append(f"{name} was not read: the included files add up to more than refmark reads")
                    return ""
                budget[0] -= 1
                return _inline(f, root, notes, depth + 1, budget, chain)
        notes.append(f"{name} not found")
        return ""
    return INPUT.sub(load, tex)


def _bbl_markup(text: str) -> str:
    """revtex / natbib .bbl markup to plain fields: \\bibinfo{title}{X} -> X, \\BibitemOpen, glue."""
    text = re.sub(r"\\bibinfo\s*\{title\}\s*\{([^{}]*(?:\{[^{}]*\}[^{}]*)*)\}", "\u201c\\1,\u201d", text)  # a title in quotes
    text = re.sub(r"\\(?:bibinfo|bibfield)\s*\{[^}]*\}\s*", "", text)
    text = re.sub(r"\\(?:bibfnamefont|bibnamefont|BibitemShut)\s*", "", text)
    text = re.sub(r"\\natexlab\s*\{([^}]*)\}", r"\1", text)  # "(2020\natexlab{a})" -> "(2020a)"
    text = re.sub(r"\\href@noop\s*\{\}|\\BibitemShut\s*\{[^}]*\}|NoStop", " ", text)
    text = re.sub(r"\\(?:BibitemOpen|newblock)", " ", text)
    text = re.sub(r"\\penalty\s*-?\d+\s*", "", text)
    if not re.search(r"``|\"|“", text):  # an unquoted book title in italics: make it the quoted title
        m = re.search(r"\\emph\s*\{([^{}]{4,})\}|\{\\em\s+([^{}]{4,})\}", text)
        if m and text[:m.start()].rstrip().endswith(","):  # IEEE "A. Author, \emph{Book}"; not plain.bst "In {\em NIPS}"
            text = text[:m.start()] + f"“{m.group(1) or m.group(2)}”" + text[m.end():]
    text = re.sub(r"\\(?:hskip|hspace\*?|vspace\*?)\s*\{?[^\s}]*\}?(?:\s*plus\s*\S+)?(?:\s*minus\s*\S+)?(?:\\relax)?", " ", text)
    return text.replace("\\ ", " ")


def read_tex(path: Path) -> tuple[list[Located], CiteReport, list[str]]:
    """(entries, citation report, notes). Bibliography files are looked up next to the .tex file only."""
    notes, located, containers = [], [], set()
    raw_tex = read_text_file(path)
    inline, tex = _filecontents(raw_tex)[0], _inline(path, path.parent.resolve(), notes, budget=[200, 50 * 1024 * 1024])
    tex = _filecontents(tex)[1]
    missing_bib = False
    seen_bibs: set = set()
    for spec in BIBRES.findall(tex):
        for name in (s.strip() for s in spec.split(",") if s.strip() and "\x00" not in s):
            if name.lower().removesuffix(".bib") in seen_bibs or name.lower().removesuffix(".bib") in ("ieeeabrv", "ieeefull"):
                continue  # listed twice (\bibliography and \addbibresource), or IEEEtran's abbreviation file
            seen_bibs.add(name.lower().removesuffix(".bib"))
            stem = name[:-4] if name.lower().endswith(".bib") else name
            if stem.lower() in inline:  # an MWE keeps its .bib inside the .tex
                located += [Located(r.ref, None) for r in read_bib_file(path, containers, notes, inline[stem.lower()])]
                continue
            bib = (path.parent / (stem + ".bib")).resolve()
            if path.parent.resolve() not in bib.parents or not bib.is_file():
                notes.append(f"bibliography file {name} not found next to {path.name}; citations of its entries "
                             "are not checked")
                bbl = next((b for b in ((path.parent / (stem + ".bbl")).resolve(), path.with_suffix(".bbl").resolve())
                            if b.is_file() and path.parent.resolve() in b.parents), None)  # never outside the folder
                if bbl is not None and bbl.stat().st_size <= MAX_BYTES:
                    bbl_text = read_text_file(bbl)
                    if "\\begin{thebibliography}" in bbl_text:  # an arXiv upload ships the .bbl, not the .bib
                        tex += "\n" + bbl_text
                        notes[-1] = f"{stem}.bib not found; read {bbl.name} instead"
                    else:
                        notes[-1] = f"{stem}.bib not found; {bbl.name} is in biber format, which refmark does not read"
                        missing_bib = True
                else:
                    missing_bib = True
                continue
            if bib.stat().st_size > MAX_BYTES:
                notes.append(f"{bib.name} is too large to read")
                continue
            located += [Located(r.ref, None) for r in read_bib_file(bib, containers, notes)]
    begin, end = tex.find("\\begin{thebibliography}"), tex.find("\\end{thebibliography}")
    if not located and 0 <= begin < end:  # str.find, not a lazy regex: linear even when the list never ends
        inner = re.sub(r"^\\begin\{thebibliography\}\s*\{[^}]*\}", "", tex[begin:end])
        items = BIBITEM.split(inner)[1:]
        for i in range(0, len(items) - 1, 2):
            ref = parse_reference(_plain(_bbl_markup(items[i + 1])), len(located) + 1)
            ref.extra["key"] = items[i].strip()
            located.append(Located(ref, None))
    for i, loc in enumerate(located):
        loc.ref.index = i + 1
    keys = {(loc.ref.extra.get("key") or "").lower(): i for i, loc in enumerate(located)}  # BibTeX ignores case
    rep = CiteReport("latex")
    body = tex[:begin] + " " + tex[end + len("\\end{thebibliography}"):] if 0 <= begin < end else tex
    for m in CITE.finditer(body):
        groups = re.findall(r"\{([^}]*)\}", re.sub(r"\[[^\]]*\]", "", m.group(1)))  # [see \textbf{x}] is no key
        if not re.match(r"\\[a-zA-Z]*cites\b", m.group(0)):
            groups = groups[:1]  # \cite{a}{text}: only the first group holds keys
        for key in (k.strip() for g in groups for k in g.split(",") if k.strip()):
            if key == "*" or "#" in key or "\\" in key:  # "#1" in a \newcommand, a command: not a key
                continue
            c = Cite(f"\\cite{{{key}}}", 0, anchor=key)
            if key.lower() in keys:
                c.targets = [keys[key.lower()]]
            elif key.lower() in containers:
                continue  # a crossref parent: present, not checked
            else:
                c.missing = ("no entry with this key in the .bib files refmark could read (one was not found)"
                             if missing_bib else "no entry with this key in the bibliography")
            rep.cites.append(c)
    if "\\nocite{*}" not in body:
        cited = {t for c in rep.cites for t in c.targets}
        from_bib = bool(BIBRES.search(tex))
        # with a .bib file, uncited entries are normal (BibTeX prints only cited ones); with thebibliography
        # an uncited item is printed but never referred to
        rep.uncited = [] if from_bib else [i for i in range(len(located)) if i not in cited]
    return located, rep, list(dict.fromkeys(notes))
