"""--fix: offer corrections as Word tracked changes, so the author accepts or rejects each one in Word.

Only corrections refmark is sure of are offered: the indexed year when the year is the only difference, the DOI
of the paper the entry describes, and a missing DOI. Text is never changed silently.
"""
from __future__ import annotations

import copy
import re
from datetime import datetime, timezone

from .docio import _own_runs, _run_text, _split_run

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
XML_SPACE = "{http://www.w3.org/XML/1998/namespace}space"


class _Ids:
    """Revision ids must be unique in the document; start above anything Word is likely to have used."""

    def __init__(self, doc) -> None:
        tags = {f"{W}{t}" for t in ("ins", "del", "moveFrom", "moveTo", "rPrChange", "pPrChange", "sectPrChange",
                                     "tblPrChange", "trPrChange", "tcPrChange", "tblGridChange", "numberingChange",
                                     "cellIns", "cellDel", "cellMerge", "moveFromRangeStart", "moveToRangeStart")}
        roots = [doc.element.body] + [part.element for part in doc.part.package.iter_parts()
                                      if hasattr(part, "element") and part.element is not doc.element]
        used = [int(e.get(f"{W}id")) for root in roots for e in root.iter() if e.tag in tags
                and (e.get(f"{W}id") or "").isdigit()]  # revision ids are unique across body, notes, headers
        for part in doc.part.package.iter_parts():  # footnotes and endnotes load as plain parts: scan the XML
            if not hasattr(part, "element") and str(part.partname).endswith(".xml"):
                used += [int(m) for m in re.findall(rb'<w:(?:ins|del|moveFrom|moveTo)\b[^>]*\bw:id="(\d+)"', part.blob)]
        self.next = max(used, default=0) + 1000

    def __call__(self) -> str:
        self.next += 1
        return str(self.next)


def _mark(tag: str, ids: _Ids, author: str, date: str):
    from docx.oxml import OxmlElement

    el = OxmlElement(f"w:{tag}")
    el.set(f"{W}id", ids())
    el.set(f"{W}author", author)
    el.set(f"{W}date", date)
    return el


def _text_run(template, text: str):
    """A run with the formatting of `template` and the given text."""
    r = copy.deepcopy(template)
    for child in list(r):
        if child.tag != f"{W}rPr":
            r.remove(child)
    for change in r.iter(f"{W}rPrChange"):  # another author's tracked formatting: its id must stay unique
        change.getparent().remove(change)
    from docx.oxml import OxmlElement

    t = OxmlElement("w:t")
    t.text = text
    t.set(XML_SPACE, "preserve")
    r.append(t)
    return r


def _isolate(p, needle: str):
    """The run holding exactly `needle` (case-insensitive), split out of its neighbours; None if the text is not
    in the paragraph exactly once or spans several runs."""
    runs = [r for r in _own_runs(p) if _run_text(r)]
    full = "".join(_run_text(r) for r in runs)
    hits = [m.start() for m in re.finditer(re.escape(needle), full, re.I)]
    if len(hits) != 1:
        return None
    at, pos = hits[0], 0
    end = at + len(needle)
    for r in runs:
        t = _run_text(r)
        if pos <= at and end <= pos + len(t):
            right = _split_run(r, at - pos, keep="right")
            return _split_run(right, len(needle), keep="left")
        pos += len(t)
    return None


def _replace(p, old: str, new: str, ids: _Ids, author: str, date: str) -> bool:
    run = _isolate(p, old)
    if run is None or "".join(t.text or "" for t in run.iter(f"{W}t")).lower() != old.lower():
        return False
    if any(c.tag not in (f"{W}rPr", f"{W}t") for c in run):
        return False  # a tab, break or field in the same run would be lost on Accept
    if any(a.tag == f"{W}hyperlink" for a in run.iterancestors()):
        return False  # the link target would keep the old DOI: the comment names the right one instead
    if any(a.tag in (f"{W}ins", f"{W}del") for a in run.iterancestors()):
        return False  # inside another author's tracked change: rejecting theirs would drop ours too
    ins = _mark("ins", ids, author, date)
    ins.append(_text_run(run, new))
    dele = _mark("del", ids, author, date)
    run.addprevious(dele)
    dele.append(run)  # moves the run inside w:del
    for t in run.iter(f"{W}t"):
        t.tag = f"{W}delText"
    dele.addnext(ins)
    return True


def _append(p, text: str, ids: _Ids, author: str, date: str) -> bool:
    from .docio import _visible_text
    runs = [r for r in _own_runs(p) if _visible_text(r).strip()]  # not a hidden trailing run: the DOI must show
    if not runs:
        return False
    ins = _mark("ins", ids, author, date)
    new = _text_run(runs[-1], text)
    rpr = new.find(f"{W}rPr")
    if rpr is not None:  # plain text: not the italics of a journal name or the colour of a link
        for c in list(rpr):
            if c.tag in {f"{W}{t}" for t in ("b", "bCs", "i", "iCs", "u", "strike", "vertAlign", "color",
                                              "highlight", "shd", "rStyle", "vanish", "caps", "smallCaps",
                                              "position", "rPrChange")}:
                rpr.remove(c)
    ins.append(new)
    anchor = runs[-1]
    while anchor.getparent() is not p._p:  # step out of a hyperlink or field, so the DOI is not link text
        anchor = anchor.getparent()
    anchor.addnext(ins)
    return True


def _managed(p) -> bool:
    """Inside a bibliography that Word or a reference manager generates (and would regenerate on refresh,
    dropping our changes): an sdt marked as a bibliography, or an open field with a bibliography instruction."""
    marks = re.compile(r"ZOTERO_BIBL|CSL_BIBLIOGRAPHY|EN\.REFLIST|MENDELEY_BIBLIOGRAPHY|\bBIBLIOGRAPHY\b", re.I)
    node = p._p
    while node is not None:
        if node.tag == f"{W}sdt":
            pr = node.find(f"{W}sdtPr")
            if pr is not None and (pr.find(f"{W}bibliography") is not None or any(
                    marks.search(el.get(f"{W}val") or "") for el in pr.iter(f"{W}tag", f"{W}docPartGallery"))):
                return True
        node = node.getparent()
    stack: list[str] = []  # instructions of the fields open at this point of the body
    for el in p._p.getroottree().getroot().iter(f"{W}fldChar", f"{W}instrText", f"{W}p"):
        if el is p._p:
            break
        if el.tag == f"{W}fldChar":
            kind = el.get(f"{W}fldCharType")
            if kind == "begin":
                stack.append("")
            elif kind == "end" and stack:
                stack.pop()
        elif el.tag == f"{W}instrText" and stack:
            stack[-1] += el.text or ""
    return any(marks.search(instr) for instr in stack)


def apply_fixes(doc, located, results, author: str = "refmark") -> list[str]:
    """Write each result's fixes into its paragraph as tracked changes. Returns one line per applied fix."""
    ids = _Ids(doc)
    date = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    done = []
    shared = {id(loc.paragraph) for loc in located if loc.paragraph is not None
              and sum(other.paragraph is loc.paragraph for other in located) > 1}
    for loc, res in zip(located, results):
        p = loc.paragraph
        if p is None or (res.fixes and _managed(p)):
            continue  # Zotero, Mendeley or EndNote rewrite this text on refresh: the fix belongs in the library
        for f in res.fixes:
            if f["old"]:
                ok = _replace(p, f["old"], f["new"], ids, author, date)
            elif id(p) in shared:
                ok = False  # two entries in one paragraph: the end of the paragraph is not this entry's end
            else:
                raw = res.ref.raw.rstrip()
                ok = _append(p, ("" if raw.endswith((".", " ")) else ".") + " " + f["new"], ids, author, date)
            if ok:
                change = f'{f["old"]} → {f["new"]}' if f["old"] else f'add {f["new"]}'
                done.append(f'[{res.ref.index}] {change} ({f["why"]})')
                res.reasons.append(f'suggested fix added as a tracked change: {f["old"] or "add"} → {f["new"]}')
    return done
