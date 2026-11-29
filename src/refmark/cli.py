"""refmark command line: refmark paper.docx [more.docx ...] [-o out.docx] [--json r.json] [--fix] [--bib] [--html]"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import threading
from collections import Counter
from pathlib import Path

from . import __version__
from .check import check_all
from .crosscheck import CiteReport, check_citations, find_duplicates
from .parse import read_text_file
from .docio import (FINE, ICON, _all_paragraphs, annotate_docx, body_paragraphs, body_text, find_references_docx,
                    find_references_text, note_texts, output_path, para_text, reference_list_count, citation_text)
from .extras import age_line, age_stats, bibtex, html_report, order_problem
from .sources import Client

CITED_PROBLEM = {"RETRACTED": "a retracted paper",
                 "NOT_FOUND": "which no index has; make sure it exists before relying on it"}
COLOR = {"VERIFIED": "32", "MISMATCH": "33", "RETRACTED": "31", "NOT_FOUND": "35", "UNCHECKED": "90",
         "WEB": "36", "STANDARD": "36"}


def _paint(text: str, code: str, stream) -> str:
    """ANSI colour on a terminal; plain text in files, pipes and when NO_COLOR is set (no-color.org)."""
    if os.environ.get("NO_COLOR") or not getattr(stream, "isatty", lambda: False)():
        return text
    return f"\033[{code}m{text}\033[0m"


def _parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="refmark",
        description="Check the reference list of a Word, PDF, LaTeX or BibTeX file against Crossref, DataCite, "
                    "OpenAlex, arXiv and Open Library, match the in-text citations to it, and write the findings back as Word comments. "
                    "Only reference strings are sent; the text of the document stays on your computer.",
        epilog="exit codes: 0 all fine, 1 a problem was found or a reference could not be checked, "
               "2 an input could not be read. Optional API keys: run 'refmark setup' once.")
    ap.add_argument("files", nargs="+", metavar="file", help=".docx, .pdf, .tex, .bib, .txt or .md file(s)")
    ap.add_argument("-o", "--output", help="annotated .docx path (default: <name>.refmark.docx; one input only)")
    ap.add_argument("--json", help="also write a JSON report here")
    ap.add_argument("--html", help="also write a one-page HTML report here (to share with a supervisor)")
    ap.add_argument("--bib", help="also write the matched references as BibTeX here (for Zotero, Mendeley)")
    ap.add_argument("--fix", action="store_true",
                    help="add safe corrections (year, DOI) to the copy as Word tracked changes to accept or reject")
    ap.add_argument("--start", help="text of the paragraph that starts the reference list, if not auto-found")
    ap.add_argument("--only-problems", action="store_true", help="comment only on references with problems")
    ap.add_argument("--no-highlight", action="store_true", help="comment only, do not shade problem entries")
    ap.add_argument("--check-urls", action="store_true",
                    help="open web links to see if they still work (reveals your IP to those sites)")
    ap.add_argument("--no-citations", action="store_true", help="skip the in-text citation check")
    ap.add_argument("--no-cache", action="store_true", help="ignore and do not write the lookup cache "
                    "(~/.cache/refmark)")
    ap.add_argument("--workers", type=_positive, default=4, help="references checked in parallel (default: 4)")
    ap.add_argument("--version", action="version", version=f"refmark {__version__}")
    return ap


def _out_path(base: str | None, src: Path, many: bool) -> Path | None:
    """With several inputs, report files get the input's name in front: report.html -> paper.report.html."""
    if not base:
        return None
    p = Path(base)
    return p.with_name(f"{src.stem}.{p.name}") if many else p


MAX_UNPACKED = 300 * 1024 * 1024  # a real thesis with figures unpacks to tens of MB
MAX_XML_PART = 20 * 1024 * 1024  # the text of a 1000-page document is a few MB of XML
MAX_INPUT = 100 * 1024 * 1024  # PDF, text and Markdown inputs


def _zip_too_big(src: Path) -> str | None:
    """Refuse a .docx that would unpack to hundreds of MB (a zip bomb would exhaust memory)."""
    import zipfile
    try:
        with zipfile.ZipFile(src) as z:
            total = sum(i.file_size for i in z.infolist())
            xml = max((i.file_size for i in z.infolist() if i.filename.endswith(".xml")), default=0)
    except (zipfile.BadZipFile, OSError):
        return None  # python-docx reports it properly
    if xml > MAX_XML_PART:  # parsing XML takes many times its size in memory
        return f"has a {xml // 2**20} MB XML part, more than refmark opens"
    return f"unpacks to {total // 2**20} MB, more than refmark opens" if total > MAX_UNPACKED else None


def shown(raw: str, n: int) -> str:
    """The entry text without its own leading "[n]" (it is printed next to the index already)."""
    return re.sub(rf"^\s*\[{n}\]\s*", "", raw)


def clean(text: str) -> str:
    """Terminal-safe text: a reference could carry escape codes that retitle or clear the terminal."""
    return re.sub(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u200e\u200f\u061c\u202a-\u202e\u2066-\u2069]", "", text)  # also bidi overrides


def _write(path, data) -> None:
    """Write through a new temporary file and rename it into place: a symlink planted at `path` meanwhile is
    replaced, never followed."""
    import tempfile
    path = Path(path)
    if isinstance(data, str):
        data = data.encode("utf-8")
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent or ".")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _written_by_refmark(path: Path) -> bool:
    """An earlier report or copy of refmark's, which a new run may replace; anything else is the user's."""
    try:
        if path.suffix.lower() == ".docx":
            import zipfile
            with zipfile.ZipFile(path) as z:
                comments = z.read("word/comments.xml")
                body = z.read("word/document.xml")
            # a copy someone reviewed in Word (their comments, their tracked changes) is theirs now
            others = re.findall(rb'w:author="([^"]*)"', comments + body)
            return b'w:author="refmark"' in comments and all(a == b"refmark" for a in others)
        head = path.read_bytes()[:4096]
    except (OSError, KeyError, ValueError, Exception):  # noqa: BLE001 - unreadable or not a zip: not ours
        return False
    return (head.startswith(b"% BibTeX written by refmark") or b"<title>refmark report" in head
            or (head.lstrip()[:1] in (b"{", b"[") and b'"version"' in head and b'"references"' in head))


def _output_problem(a, many: bool) -> str | None:
    """Refuse, before any lookup, outputs that would overwrite an input or each other, or go to a missing folder."""
    inputs = {Path(f).resolve() for f in a.files}
    outs = [Path(a.json)] if a.json else []
    for name in a.files:
        src = Path(name)
        outs += [p for p in (_out_path(a.html, src, many), _out_path(a.bib, src, many)) if p]
        if src.suffix.lower() == ".docx":
            outs.append(output_path(src, None if many else a.output))
    seen = set()
    folded = {str(i).casefold() for i in inputs}
    for p in outs:
        r = p.resolve()
        # a case-insensitive disk (macOS, Windows) or a hard link can make two names one file
        same = r.exists() and any(i.exists() and os.path.samefile(r, i) for i in inputs)
        if r in inputs or same or str(r).casefold() in folded:
            return f"{clean(str(p))} is one of the input files; refmark never overwrites an input"
        if str(r).casefold() in {str(x).casefold() for x in seen}:
            return (f"{clean(str(p))} would be written twice (two inputs share a name, or two options name the same file); rename one or run them "
                    "separately")
        seen.add(r)
        if p.is_symlink():  # a planted link would make refmark overwrite whatever it points to
            return f"{clean(str(p))} is a symbolic link; refmark does not write through links"
        if r.is_file() and not _written_by_refmark(r) and r not in inputs:
            return (f"{clean(str(p))} already exists and refmark did not write it; move or rename it, or choose another name "
                    "(refmark never overwrites your own files)")
        if r.is_dir():
            return f"{clean(str(p))} is a folder; give a file name"
        if len(r.name.encode("utf-8")) > 255:
            return f"the output name {clean(r.name[:40])}... is longer than the file system allows; rename the input"
        if not r.parent.is_dir():
            return f"the folder for {clean(str(p))} does not exist"
        if not os.access(r.parent, os.W_OK) or (r.exists() and not os.access(r, os.W_OK)):
            return f"cannot write {clean(str(p))} (permission denied); choose another folder"
    if a.output and Path(a.output).suffix.lower() != ".docx" and any(Path(f).suffix.lower() == ".docx" for f in a.files):
        return f"-o {a.output}: the annotated copy is a Word file, so its name must end in .docx"
    for f in a.files:
        if Path(f).stem.endswith(".refmark"):
            print(f"refmark: note: {clean(Path(f).name)} looks like a copy refmark made; the new copy gets fresh "
                  "comments in place of the old ones", file=sys.stderr)
    if (a.fix or a.output) and not any(Path(f).suffix.lower() == ".docx" for f in a.files):
        print("refmark: note: --fix and -o apply to .docx files only; text input gets reports, not a copy",
              file=sys.stderr)
    return None


def check_file(src: Path, a, client: Client, many: bool) -> tuple[int, dict | None]:
    if not src.is_file():
        print(f"refmark: {clean(str(src))} is a folder; give the files in it (e.g. {clean(str(src))}/*.docx)" if src.is_dir()
              else f"refmark: no such file: {clean(str(src))}", file=sys.stderr)
        return 2, None
    try:
        magic = src.read_bytes()[:4] if src.is_file() else b""
    except OSError:
        magic = b""
    known = src.suffix.lower() in (".docx", ".pdf", ".tex", ".bib", ".txt", ".md", ".markdown", ".text", "",
                                   ".doc", ".odt", ".rtf", ".pages", ".wps", ".docm", ".dotx")
    if src.is_file() and (not known or (src.suffix.lower() in (".tex", ".bib", ".txt", ".md", ".markdown", ".text", "") and magic[:2] not in (b"\xff\xfe", b"\xfe\xff") and (b"\x00" in magic or magic[:2] == b"PK"))):
        print(f"refmark: {clean(src.name)}: unsupported file type; give a .docx, .pdf, .tex, .bib, .txt or .md file",
              file=sys.stderr)
        return 2, None
    if src.suffix.lower() in (".doc", ".odt", ".rtf", ".pages", ".wps", ".docm", ".dotx"):
        print(f"refmark: {clean(src.name)}: {src.suffix} files are not supported; save it as .docx (Word: File > Save As)",
              file=sys.stderr)
        return 2, None
    if not os.access(src, os.R_OK):
        print(f"refmark: {clean(src.name)}: permission denied (the file cannot be read)", file=sys.stderr)
        return 2, None
    if src.suffix.lower() not in (".docx",) and src.stat().st_size > MAX_INPUT:
        print(f"refmark: {clean(src.name)} is larger than {MAX_INPUT // 2**20} MB; refmark does not open files that big",
              file=sys.stderr)
        return 2, None
    is_docx = src.suffix.lower() == ".docx"
    doc = heading = tex_cites = None
    if is_docx:
        import docx
        if too_big := _zip_too_big(src):
            print(f"refmark: {clean(str(src))}: {too_big}", file=sys.stderr)
            return 2, None
        try:
            doc = docx.Document(str(src))
        except Exception:  # python-docx raises several types for corrupt or non-docx zips
            print(f"refmark: {clean(src.name)} is not a readable Word .docx file (empty, damaged, or another format)",
                  file=sys.stderr)
            return 2, None
        located, heading = find_references_docx(doc, a.start)
        body = body_paragraphs(doc, heading, located)
        body_texts = [citation_text(p) for p in body]
        notes = note_texts(doc)
        body, body_texts = body + [None] * len(notes), body_texts + notes  # notes are read, not commented on
        lists = reference_list_count([para_text(p) for p in _all_paragraphs(doc)])
    elif src.suffix.lower() in (".bib", ".tex"):
        if a.start:
            print("refmark: note: --start has no effect on .tex and .bib files", file=sys.stderr)
        from .latexio import MAX_BYTES, read_bib_file, read_tex
        if src.stat().st_size > MAX_BYTES:
            print(f"refmark: {clean(str(src))} is too large to read", file=sys.stderr)
            return 2, None
        try:
            if src.suffix.lower() == ".bib":
                tex_notes = []
                located, tex_cites = read_bib_file(src, None, tex_notes), CiteReport()
            else:
                located, tex_cites, tex_notes = read_tex(src)
        except OSError as e:
            print(f"refmark: cannot read {clean(str(src))} ({e})", file=sys.stderr)
            return 2, None
        for note in tex_notes:
            print(f"refmark: note: {clean(note)}", file=sys.stderr)
        body = body_texts = []
        lists = 1
    elif src.suffix.lower() == ".pdf":
        from .pdfio import find_references_pdf, pdf_text
        try:
            text = pdf_text(src)
        except (RuntimeError, ValueError) as e:  # pypdf not installed, or no text layer
            print(f"refmark: {clean(src.name)}: {e}", file=sys.stderr)
            return 2, None
        except Exception:  # pypdf raises many types for damaged or encrypted files
            print(f"refmark: {clean(src.name)} is not a readable PDF (damaged, encrypted, or another format)",
                  file=sys.stderr)
            return 2, None
        located, body = find_references_pdf(text, a.start)
        body_texts = body
        lists = reference_list_count(text.splitlines())
    else:
        try:
            text = read_text_file(src)
        except OSError as e:
            print(f"refmark: cannot read {clean(str(src))} ({e})", file=sys.stderr)
            return 2, None
        located = find_references_text(text, a.start)
        body = body_texts = body_text(text)
        lists = reference_list_count(text.splitlines())
    if not located:
        if src.suffix.lower() in (".tex", ".bib"):
            print(f"refmark: {clean(src.name)}: no bibliography entries found (a .bib file next to it, named in "
                  "\\bibliography or \\addbibresource, or a thebibliography list)", file=sys.stderr)
        elif a.start:
            print(f"refmark: {clean(src.name)}: --start text {a.start!r} was not found at the start of any paragraph",
                  file=sys.stderr)
        else:
            print(f"refmark: {clean(src.name)}: no reference list found (looked for a 'References' / 'Bibliography' "
                  "heading). Use --start \"<first words of the heading>\".", file=sys.stderr)
        return 2, None

    total = len(located)
    print(f"refmark {__version__}: {clean(src.name)}: checking {total} references...", file=sys.stderr)
    lock, done = threading.Lock(), [0]

    def progress(r) -> None:
        with lock:  # worker threads: one whole line at a time
            done[0] += 1
            mark = _paint(ICON[r.verdict], COLOR[r.verdict], sys.stderr)
            print(f"  {done[0]:>{len(str(total))}}/{total} {mark} [{r.ref.index}] {clean(shown(r.ref.raw, r.ref.index)[:66])}",
                  file=sys.stderr)

    results = check_all([loc.ref for loc in located], client, a.workers, a.check_urls, progress=progress)
    for later, first in find_duplicates(results).items():
        results[later].issues.append(f"repeats reference [{results[first].ref.index}]")
    several = lists > 1 and not a.no_citations
    if tex_cites is not None:  # LaTeX: \cite keys were matched to entries exactly
        cites = CiteReport() if a.no_citations else tex_cites
    else:
        cites = check_citations([] if a.no_citations or several else body_texts, results)
    for i in cites.uncited:
        results[i].issues.append("not cited in the text (refmark found no in-text citation for it)")
    body_notes = []

    def at(i: int):  # the paragraph a citation sits in (None for text, PDF, LaTeX and footnotes)
        return body[i] if is_docx and i < len(body) else None
    for c in cites.cites:
        if c.missing:
            body_notes.append((at(c.para), c.anchor, f"⚠️ refmark: {c.text}: {c.missing}"))
        for t in c.targets:
            r = results[t]
            if r.verdict in CITED_PROBLEM:
                body_notes.append((at(c.para), c.anchor, f"{ICON[r.verdict]} refmark: {c.text} points to "
                                   f"reference [{r.ref.index}], {CITED_PROBLEM[r.verdict]}"))
    fixed = []
    if a.fix and is_docx:
        from .fix import apply_fixes
        fixed = apply_fixes(doc, located, results)

    counts = Counter(r.verdict for r in results)
    flagged = sum(bool(r.issues) for r in results)
    summary = f"refmark: {len(results)} references - " + ", ".join(
        f"{v} {k.lower().replace('_', ' ')}" for k, v in counts.items())
    if cites.style:
        summary += (f"; in-text citations ({cites.style}): {len(cites.cites)} read, "
                    f"{len(cites.missing)} with no entry in the list, {len(cites.uncited)} "
                    f"{'entry' if len(cites.uncited) == 1 else 'entries'} never cited")
    elif src.suffix.lower() == ".bib":
        summary += "; in-text citations: none in a .bib file (check the .tex file to match \\cite keys)"
    elif several:
        summary += (f"; in-text citations: not checked, the document has {lists} reference lists "
                    "(one per chapter?)")
    elif a.no_citations:
        summary += "; in-text citations: skipped (--no-citations)"
    else:
        summary += "; in-text citations: style not recognised, not checked"
    stats = age_stats(results)
    order = order_problem(cites, results)
    extra = [line for line in (age_line(stats), order) if line]

    print(_paint(f"{clean(src.name)}: {summary}" if many else summary, "1", sys.stdout))
    for line in extra:
        print(f"  {line}")
    for r in results:
        if r.verdict not in FINE or r.issues:
            head = _paint(f"[{r.ref.index}] {r.verdict}", COLOR[r.verdict], sys.stdout)
            print(f"{head}: {clean(shown(r.ref.raw, r.ref.index)[:90].rstrip())}\n    " + "\n    ".join(map(clean, r.reasons + r.issues)))
    for c in cites.missing:
        print(f"{_paint('in text', '33', sys.stdout)}: {clean(c.text)}: {c.missing}")
    for line in fixed:
        print(f"tracked change: {clean(line)}")
    if any("year from the index" in line for line in fixed):
        print("note: a year was corrected in the list; change it in the in-text citations of that entry too")

    report = {"file": src.name, "version": __version__, "references": [r.to_dict() for r in results],
              "citations": {"style": cites.style, "read": len(cites.cites),
                            "missing": [{"text": c.text, "reason": c.missing} for c in cites.missing],
                            "uncited": [results[i].ref.index for i in cites.uncited],
                            "order": order},
              "sources": stats}
    if is_docx:
        annotate_docx(doc, located, results, heading, "\n".join([summary, *extra]),
                      not a.no_highlight, a.only_problems, body_notes)
        out = output_path(src, None if many else a.output)
        if out.exists():
            print(f"refmark: note: replacing the existing {clean(out.name)}", file=sys.stderr)
        try:
            import io
            buf = io.BytesIO()
            doc.save(buf)
            _write(out, buf.getvalue())
        except OSError as e:
            print(f"refmark: cannot write {clean(str(out))} ({e.strerror or e})", file=sys.stderr)
            return 2, report
        print(f"annotated copy: {clean(str(out))}")
    else:
        print(f"no annotated copy for {clean(src.suffix) or 'text'} input (comments need a Word file)"
              + ("" if a.html else "; use --html for a report to share"))
    for p, make, label in ((_out_path(a.html, src, many), lambda: html_report(src.name, results, cites, summary,
                                                                              extra, __version__), "HTML report"),
                           (_out_path(a.bib, src, many), lambda: bibtex(results), "BibTeX")):
        if p:
            try:
                _write(p, make())
                print(f"{label}: {clean(str(p))}")
            except OSError as e:
                print(f"refmark: cannot write {clean(str(p))} ({e.strerror or e})", file=sys.stderr)
                return 2, report
    bad = sum(r.verdict not in FINE for r in results) + flagged + len(cites.missing)  # unchecked != fine
    return (1 if bad else 0), report


def _positive(text: str) -> int:
    try:
        n = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text!r} is not a whole number") from None
    if not 1 <= n <= 32:
        raise argparse.ArgumentTypeError("must be between 1 and 32")
    return n


def main(argv: list[str] | None = None) -> int:
    try:
        return _main(argv)
    except KeyboardInterrupt:
        print("\nrefmark: interrupted", file=sys.stderr)
        return 130


def _main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["setup"] and len(argv) > 1 and not Path("setup").is_file():
        print("refmark: 'refmark setup' takes no arguments; it asks its questions one by one", file=sys.stderr)
        return 2
    if argv == ["setup"]:  # to check a file named "setup", write it as ./setup
        from .config import setup
        return setup()
    a = _parser().parse_args(argv)
    for stream in (sys.stdout, sys.stderr):  # a Windows console in cp1252 cannot print the verdict icons
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    many = len(a.files) > 1
    if many and a.output:
        print("refmark: -o works with one input file; with several, each copy is saved next to its input",
              file=sys.stderr)
        return 2
    if many and (copies := [f for f in a.files if Path(f).stem.endswith(".refmark")]):
        a.files = [f for f in a.files if f not in copies]  # "refmark *.docx" run twice: skip the copies refmark made
        print(f"refmark: note: skipping {len(copies)} file(s) refmark made earlier (*.refmark.docx)", file=sys.stderr)
    if problem := _output_problem(a, many):
        print(f"refmark: {problem}", file=sys.stderr)
        return 2
    client = Client(cache_dir=False if a.no_cache else None)
    codes, reports = [], []
    files = a.files
    for name in files:
        code, report = check_file(Path(name), a, client, many)
        codes.append(code)
        if report:
            reports.append(report)
        if many:
            print()
    for w in client.warnings:
        print(f"refmark: note: {clean(w)}", file=sys.stderr)
    if a.json and reports:
        try:
            _write(a.json, json.dumps(reports if many else reports[0], ensure_ascii=False, indent=2))
            print(f"JSON report: {clean(str(a.json))}")
        except OSError as e:
            print(f"refmark: cannot write {clean(str(a.json))} ({e.strerror or e})", file=sys.stderr)
            codes.append(2)
    if many:
        print(f"refmark: {len(files)} files - {codes.count(0)} fine, {codes.count(1)} with problems, "
              f"{codes.count(2)} unreadable")
    return max(codes, default=2 if not files else 0)


if __name__ == "__main__":
    sys.exit(main())
