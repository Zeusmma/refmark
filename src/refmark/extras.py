"""Whole-list extras: reference age, citation order, BibTeX export and a shareable HTML report."""
from __future__ import annotations

import html
import re
import statistics
from datetime import date

from .parse import normalize

OLD_AFTER = 10  # years: reviewers often ask about sources older than this


def age_stats(results, today: int | None = None) -> dict | None:
    """Median year, newest, oldest, and how many entries are older than OLD_AFTER years (technical standards
    and undated entries are left out)."""
    today = today or date.today().year
    years = [r.ref.year for r in results if r.ref.year and 1500 <= r.ref.year <= today and r.verdict != "STANDARD"]
    if not years:
        return None
    old = sum(today - y > OLD_AFTER for y in years)
    return {"median": int(statistics.median(years)), "newest": max(years), "oldest": min(years),
            "older_than_10": old, "dated": len(years)}


def age_line(stats: dict | None) -> str:
    if not stats:
        return ""
    return (f"sources: median year {stats['median']}, newest {stats['newest']}, oldest {stats['oldest']}; "
            f"{stats['older_than_10']} of {stats['dated']} are more than {OLD_AFTER} years old")


def order_problem(cites, results) -> str | None:
    """Numeric styles (IEEE, Vancouver) number entries in order of first citation. Report the first entry that is
    cited before a lower-numbered one that has not been cited yet. None when the order is right or not numeric."""
    if cites.style != "numeric":
        return None
    number = {}
    for i, r in enumerate(results):
        m = re.match(r"^\s*(?:\[(\d{1,3})\]|(\d{1,3})[.)]\s)", r.ref.raw)
        if m:
            number[i] = int(m.group(1) or m.group(2))
    seen: list[int] = []
    for c in cites.cites:
        for t in c.targets:
            n = number.get(t)
            if n is not None and n not in seen:
                seen.append(n)
    expected = sorted(seen)
    for got, want in zip(seen, expected):
        if got != want:
            return (f"entries are not numbered in order of first citation: [{got}] is cited before [{want}] "
                    f"(IEEE and Vancouver number them in that order; ignore this if your style sorts them otherwise)")
    return None


# --- BibTeX -----------------------------------------------------------------------------------------------
_BIB = {"\\": r"\textbackslash{}", "^": r"\textasciicircum{}", "~": r"\textasciitilde{}"}


def _bib_escape(text: str) -> str:
    return re.sub(r"[\\^~&%$#_{}]", lambda m: _BIB.get(m.group(0), "\\" + m.group(0)), text)


KEY_LETTERS = str.maketrans({"ł": "l", "đ": "d", "ø": "o", "æ": "ae", "ß": "ss", "ı": "i", "þ": "th"})


def bibtex(results) -> str:
    """Entries for every reference matched to an index record, built from the record (the corrected data)."""
    out, keys, seen = [], set(), set()
    for r in results:
        w = r.match
        # a mismatch whose record is another paper (wrong DOI) must not be exported as this entry
        if w is None or r.verdict not in ("VERIFIED", "MISMATCH", "RETRACTED") or r.score < 0.85:
            continue
        ident = w.doi or normalize(w.title)
        if ident in seen:
            continue  # the same work listed twice in the document
        seen.add(ident)
        title = re.sub(r"^\s*retracted( article)?\s*[:.\-]\s*", "", re.sub(r"<[^>]+>", "", w.title), flags=re.I)
        first = normalize(w.authors[0]).split()[-1] if w.authors and normalize(w.authors[0]) else "anon"
        word = next((x for x in normalize(title).split() if len(x) > 3), "ref")
        key = f"{first}{w.year or ''}{word}".translate(KEY_LETTERS).encode("ascii", "ignore").decode()
        key = re.sub(r"[^a-z0-9]", "", key) or "ref"  # classic BibTeX wants ASCII keys
        while key in keys:
            key += "x"
        keys.add(key)
        given = w.given if len(w.given) == len(w.authors) else [""] * len(w.authors)
        # an organisation (no given name, several words) is braced so BibTeX does not split it into names
        names = " and ".join(_bib_escape(f"{a}, {g}") if g else ("{" + _bib_escape(a) + "}" if " " in a.strip()
                             else _bib_escape(a)) for a, g in zip(w.authors, given) if a)
        venue = w.venue or ""
        if (w.doi or "").startswith("10.48550/"):
            kind, place = "misc", {"eprint": w.doi.split("arxiv.", 1)[-1], "archiveprefix": "arXiv"}
        elif w.source == "openlibrary" or re.search(r"\bpress\b|ebooks?\b", venue, re.I):
            kind, place = "book", {"publisher": _bib_escape(venue)}
        elif re.search(r"proceedings|conference|symposium|workshop|information processing systems", venue, re.I):
            kind, place = "inproceedings", {"booktitle": _bib_escape(venue)}
        elif venue:
            kind, place = "article", {"journal": _bib_escape(venue)}
        else:
            kind, place = "misc", {}
        fields = {"title": "{" + _bib_escape(title) + "}", "author": names,
                  "year": str(w.year or ""), "doi": w.doi or "", **place}
        if r.verdict == "RETRACTED":
            fields["note"] = "RETRACTED"
        body = ",\n".join(f"  {k} = {{{v}}}" for k, v in fields.items() if v)
        out.append(f"@{kind}{{{key},\n{body}\n}}")
    return "% BibTeX written by refmark from index records\n\n" + "\n\n".join(out) + ("\n" if out else "")


# --- HTML report ------------------------------------------------------------------------------------------
BADGE = {"VERIFIED": ("Verified", "#1a7f37"), "MISMATCH": ("Details do not match", "#9a6700"),
         "RETRACTED": ("Retracted", "#cf222e"), "NOT_FOUND": ("Not found", "#bf3989"),
         "UNCHECKED": ("Could not check", "#59636e"), "WEB": ("Web source", "#0969da"),
         "STANDARD": ("Technical standard", "#0969da")}


def html_report(name: str, results, cites, summary: str, extra_lines: list[str], version: str = "") -> str:
    """One self-contained page (no scripts, no external files) to send to a supervisor or co-author."""
    e = html.escape
    counts = {}
    for r in results:
        counts[r.verdict] = counts.get(r.verdict, 0) + 1
    tiles = "".join(f'<div class="tile" style="border-top-color:{BADGE[v][1]}"><b>{n}</b><span>{e(BADGE[v][0])}'
                    f"</span></div>" for v, n in sorted(counts.items(), key=lambda x: -x[1]))
    attention, fine = [], []
    for r in results:
        rows = attention if (r.verdict not in ("VERIFIED", "WEB", "STANDARD") or r.issues) else fine
        label, color = BADGE[r.verdict]
        notes = "".join(f"<li>{e(x)}</li>" for x in r.reasons)
        notes += "".join(f'<li class="issue">{e(x)}</li>' for x in r.issues)
        link = ""
        if r.match and r.match.doi and r.score >= 0.85:  # never link a different paper's DOI
            doi = e(r.match.doi)
            link = f'<a href="https://doi.org/{doi}" rel="noopener noreferrer">doi.org/{doi}</a>'
        rows.append(f'<tr class="v-{r.verdict.lower()}"><td class="n">{r.ref.index}</td>'
                    f'<td><span class="badge" style="background:{color}">{e(label)}</span></td>'
                    f"<td>{e(r.ref.raw)}<ul>{notes}</ul>{link}</td></tr>")
    missing = "".join(f"<li>{e(c.text)}: {e(c.missing)}</li>" for c in cites.missing)
    missing_html = f"<h2>Citations with no entry</h2><ul>{missing}</ul>" if missing else ""
    extra = "".join(f"<p class=\"note\">{e(x)}</p>" for x in extra_lines if x)
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>refmark report: {e(name)}</title>
<style>
:root {{ --ink:#1f2328; --muted:#59636e; --line:#d1d9e0; --bg:#ffffff; --row:#f6f8fa; }}
@media (prefers-color-scheme: dark) {{ :root {{ --ink:#e6edf3; --muted:#9198a1; --line:#3d444d; --bg:#0d1117;
  --row:#151b23; }} }}
body {{ font: 15px/1.5 system-ui, -apple-system, "Segoe UI", sans-serif; color:var(--ink); background:var(--bg);
  max-width: 1100px; margin: 0 auto; padding: 24px 16px; }}
h1 {{ font-size: 22px; margin: 0 0 4px; }} h2 {{ font-size: 17px; margin-top: 28px; }}
.sub, .note {{ color: var(--muted); margin: 4px 0; }}
.tiles {{ display:flex; flex-wrap:wrap; gap:12px; margin: 18px 0; }}
.tile {{ border:1px solid var(--line); border-top:4px solid; border-radius:8px; padding:10px 14px; min-width:120px; }}
.tile b {{ display:block; font-size:24px; }} .tile span {{ color:var(--muted); font-size:13px; }}
table {{ width:100%; border-collapse: collapse; }} td {{ border-top:1px solid var(--line); padding:10px 8px;
  vertical-align: top; }} tr:nth-child(even) td {{ background: var(--row); }}
td.n {{ color:var(--muted); width: 32px; }} ul {{ margin:6px 0 0; padding-left:18px; color:var(--muted);
  font-size:13px; }} li.issue {{ color:#bc4c00; }}
.badge {{ color:#fff; border-radius: 12px; padding: 2px 10px; font-size: 12px; white-space: nowrap; }}
a {{ color:#0969da; font-size:13px; }}
@media (max-width: 640px) {{ td {{ display:block; border:0; padding:4px 0; }} tr {{ display:block;
  border-top:1px solid var(--line); padding:8px 0; }} }}
</style></head><body>
<h1>refmark report</h1><p class="sub">{e(name)}</p>
<p class="sub">{e(summary)}</p>{extra}
<div class="tiles">{tiles}</div>
{missing_html}
{f"<h2>Needs attention ({len(attention)})</h2><table>{''.join(attention)}</table>" if attention else
   "<h2>Nothing needs attention</h2>"}
{f"<h2>Checked, no problem found ({len(fine)})</h2><table>{''.join(fine)}</table>" if fine else ""}
<p class="sub">Made with refmark {e(version)} on {date.today().isoformat()}. "Not found" means "check by hand",
never "fake": books, theses, reports and non-English sources are often missing from the indexes.</p>
</body></html>
"""
