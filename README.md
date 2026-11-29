# refmark

[![tests](https://github.com/Zeusmma/refmark/actions/workflows/ci.yml/badge.svg)](https://github.com/Zeusmma/refmark/actions/workflows/ci.yml)
![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-3776ab)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)
![No LLM](https://img.shields.io/badge/LLM-none-lightgrey)

**Check the references of a paper (Word, PDF, LaTeX or BibTeX) and get the findings back as Word comments.**

AI writing tools invent references that look real: plausible authors, a plausible journal, sometimes a DOI that belongs to a different paper. refmark reads the reference list and looks up every entry in Crossref, DataCite, OpenAlex, arXiv and Open Library. For a Word document it saves a copy with a comment on each reference, so you review the results where you already edit the paper. It also checks the citations in the text against the list, on your computer.

What it catches:

- **Invented references.** Nothing in any index matches the title, authors and year.
- **Wrong details.** The DOI belongs to another paper, the year is off, the authors differ (including invented co-authors or a wrong first name), or the journal named is not the one the paper appeared in.
- **Retracted papers, and expressions of concern.** From the publisher and Retraction Watch notices in Crossref.
- **Citations with no entry**, like "(Rossi & Bianchi, 2019)" or "[14]" when the list has no such entry. The comment goes on the sentence itself.
- **Entries never cited** in the text.
- **Sentences that lean on a bad source.** A sentence citing a retracted or unfindable reference gets its own comment.
- **The same work listed twice**, for example once in APA and once in IEEE style.
- **Numbering out of order** in IEEE and Vancouver lists, and the **age of your sources**.

It can also fix what it is sure of as Word tracked changes (`--fix`), write an HTML report to share (`--html`), export the corrected references as BibTeX (`--bib`), and check a whole folder of papers at once.

![refmark comments in Word](docs/screenshot.png)

<details>
<summary>What a run looks like in the terminal</summary>

![refmark in a terminal: verdicts, reasons and tracked changes](docs/terminal.svg)

</details>

refmark never modifies your original file.

## Install

```bash
pip install "refmark[pdf] @ git+https://github.com/Zeusmma/refmark"
```

Drop `[pdf]` if you only check Word, LaTeX, BibTeX or text files. With it, refmark also reads PDFs (through `pypdf`).

Needs Python 3.10 or newer. The only dependency is `python-docx`.

### Optional: your own API keys

refmark works without any account or key. Two free keys make it better, and you can add them once:

```console
$ refmark setup
```

It asks for an OpenAlex key (your own daily budget instead of one shared by everyone on your network), a Semantic Scholar key (an extra source, strong in computer science and medicine) and a contact e-mail for Crossref's faster "polite pool". Every question can be skipped with Enter. Keys are typed hidden, never printed, and saved only on your computer in a file only you can read (`~/.config/refmark/config.json`, or `%APPDATA%\refmark\config.json` on Windows). Run it again to change or remove one (type `-`). The environment variables `OPENALEX_API_KEY`, `SEMANTIC_SCHOLAR_API_KEY` and `REFMARK_MAILTO` take precedence over the file.

## Use

```bash
refmark paper.docx                    # writes paper.refmark.docx next to it
refmark paper.docx -o checked.docx    # choose the output name
refmark paper.docx --json report.json # also save a machine-readable report
refmark paper.docx --only-problems    # comment only where something is wrong (the screenshot above)
refmark paper.docx --fix              # offer safe corrections as Word tracked changes
refmark paper.docx --html report.html # one-page report to send to a supervisor or co-author
refmark paper.docx --bib refs.bib     # the matched references as BibTeX, for Zotero or Mendeley
refmark paper.docx --check-urls       # also open web links to see if they still work
refmark paper.docx --no-citations     # skip the in-text citation check
refmark paper.pdf --html report.html  # a PDF: reports only (a PDF cannot carry comments)
refmark paper.tex                     # LaTeX: \cite keys matched to your .bib entries, exactly
refmark references.bib                # every entry of a BibTeX file
refmark references.txt                # plain text or Markdown, one reference per line or paragraph
refmark students/*.docx --html r.html # many files: one copy and one report per file (a.r.html, b.r.html, ...)
```

### What you get for each input

| Input | Annotated copy | Reports (terminal, HTML, JSON, BibTeX) | In-text citation check |
|---|---|---|---|
| Word `.docx` | yes, comments, shading and tracked-change fixes | yes | brackets, author-year, superscript numbers, footnotes, Chicago notes |
| PDF | no | yes | brackets and author-year |
| LaTeX `.tex` | no | yes | every `\cite` key against the bibliography, exactly |
| BibTeX `.bib` | no | yes | none (no text) |
| `.txt`, `.md` | no | yes | brackets and author-year |

### Fixes you accept in Word

![A wrong year and a missing DOI offered as Word tracked changes](docs/fix.png)

With `--fix`, refmark writes corrections into the copy as tracked changes, the same as a co-author editing with Track Changes on. You review each one in Word and click Accept or Reject. refmark only offers corrections it is sure of:

- **The year,** when it is the only thing that differs from the index record.
- **The DOI,** when the one written in the entry belongs to another paper and the right paper was found.
- **A missing DOI,** for entries found with one (never an arXiv DOI for a published paper).

Nothing in the document is changed without a tracked change, and text that appears twice in an entry is never touched.

### Reports for other people

![The one-page HTML report](docs/html-report.png)

- `--html` writes one self-contained page, with no scripts and nothing loaded from the web. It shows counts, the entries that need attention first, the reasons, and DOI links. It works in light and dark mode and on a phone.
- `--bib` writes BibTeX built from the index records, not from the entry as typed, so the export carries the corrected title, authors, year and DOI. Retracted papers are marked. Entries matched to another paper (a wrong DOI) are left out.
- The summary also gives the age of the sources: the median year, and how many are more than 10 years old. Reviewers often ask for this.
- For numeric styles, the summary says when entries are not numbered in order of first citation, as IEEE and Vancouver require.

refmark finds the reference list by its heading: References, Bibliography, Works Cited, Literature Cited and about 25 more, including the usual headings in Chinese, Russian, Turkish, German, French, Spanish and Italian. If your heading is unusual, pass `--start "Sources consulted"`.

Exit codes:

- `0`: every reference checked out
- `1`: at least one problem (including a citation with no entry, an uncited entry or a duplicate), or a reference that could not be checked
- `2`: the input could not be read

This makes refmark usable as a CI step for theses and papers kept in Git.

## What the verdicts mean

| Comment | Meaning | What to do |
|---|---|---|
| ✅ Verified | A record with this title, authors (at least 60 % of the first three) and year (± 1) exists | Nothing |
| ⚠️ Details do not match | The paper exists, but the DOI points to another paper, the year is off by more than one, or the authors differ (including two or more invented co-authors in a long list) | Fix the entry. The comment shows the indexed record |
| ⛔ Retracted paper | The paper was retracted (Retraction Watch notices in Crossref, or OpenAlex) | Replace the citation, or state that it is retracted |
| ❌ Not found | No index has it | Check by hand. **This does not prove the reference is fake.** Books, theses, reports and non-English sources are often not indexed |
| 📘 Technical standard | ISO, IEC, ASTM, DIN, GB/T and similar codes are not in paper indexes | Check the code and edition year in the publisher's catalogue |
| 🌐 Web source | A web page, not a publication. Links are opened only with `--check-urls`; a dead link becomes ❌ | Check that the page says what you cite |
| ❔ Could not check | Network error | Run again |

Problem entries are also shaded yellow, pink or red, so you can spot them while scrolling. Other notes in the comments:

- **Expression of concern.** The publisher has doubts but has not retracted the paper. The entry is shaded yellow.
- **Correction published.** A correction notice exists. Cite it too if your point depends on the corrected part.
- **No DOI in the entry.** The comment gives the DOI found, if your style asks for one.
- **Repeats reference [n]** and **not cited in the text.** The entry is shaded yellow.

## In-text citations

refmark reads the text of the document and matches its citations to the entries. This check never sends anything anywhere. It reads:

- **numeric citations**: `[3]`, `[3–5, 9]`, `[1]–[3]`, `[1, §3.2]`, and superscript numbers as Nature and Vancouver styles write them (a superscript after a unit or a number, like m² or 10³, is left alone);
- **author-year citations**: `(LeCun et al., 2015; Kingma & Ba, 2015)`, `Vaswani et al. (2017)`, `(Wang et al., 2024, Table 9)`, `Smith's (2019) work`, `(Kim, in press)`, with names in any Latin or Cyrillic spelling (Müller, Mueller and Muller match);
- **Chicago notes**: a footnote that names the author and the title counts as a citation of that entry;
- **LaTeX**: every `\cite`, `\citep`, `\parencite` and similar key, matched to the bibliography by key, including files pulled in with `\input`.

Footnotes, endnotes, appendices after the list, and citations that Zotero, Mendeley or Word's own citation tool put in content controls all count.

It is built to stay quiet rather than be wrong:

- It reports only when it recognises the citation style, meaning at least half of the entries are cited in a form it reads. Otherwise the summary says "style not recognised".
- A citation counts as "no entry" only when it is a clean author list. "(Department of Geography, Annual Report, 2026)" and "Recently (2020)" are not reported.
- Before calling an entry uncited, it also looks for the first author's name near the year anywhere in the text (tables, "Zhao et al., 2023" without brackets), and for an organisation's acronym ("NWS" for National Weather Service).
- Technical standards are cited by code in many spellings, so they are left out of this check.
- A thesis with one reference list per chapter gets no citation check, and the summary says so: a citation cannot be matched to "the" list.

On more than 240 versions of real reports and literature reviews this produced no false findings. The one thing it reported was real: an entry that the text never cites by its number.

## Accuracy

### Independent benchmark: refmark against five other checkers

In 2026, Badalova and Mayr checked 104 references from three published papers by hand: 71 correct, 33 problematic (invented, or with a wrong title, author, venue, year or DOI). They ran five checkers on them and published every result ([paper](https://arxiv.org/abs/2607.22693), [data](https://doi.org/10.5281/zenodo.21457492), CC BY 4.0). `bench/run_external.py` downloads their data and runs refmark on the same references.

![Problem references caught (higher is better) and correct references wrongly flagged (lower is better), six tools](docs/external-benchmark.svg)

| Tool | Problem references caught (of 33), higher is better | Correct references wrongly flagged (of 71), lower is better | Flags that are real problems |
|---|---|---|---|
| CheckIfExist | 31 | 34 | 48 % |
| HalluCiteChecker | 18 | 20 | 47 % |
| Hallucinator | 29 | 28 | 51 % |
| HalRef | 24 | 53 | 31 % |
| RefChecker | 32 | 36 | 47 % |
| **refmark 0.2.0, all sources answering** | **32** | **2** | **94 %** |
| refmark 0.3.0, OpenAlex unavailable | 32 | 6 | 84 % |
| refmark 0.2.0, empty cache, OpenAlex and arXiv unavailable | 33 | 13 | 72 % |
| refmark, first blind run, OpenAlex unavailable | 29 | 23 | 56 % |

<p>
<img src="docs/tradeoff.svg" alt="Problems caught against correct references flagged, one point per tool" width="49%">
<img src="docs/precision.svg" alt="Share of each tool's flags that are real problems" width="49%">
</p>

When the other tools flag a reference, they are right about half the time. A user has to check every flag by hand, and many turn out to be fine. refmark catches as many problems as the best of them (32 of 33, tied with RefChecker), and 94 % of its flags are real.

How to read this honestly:

- **The first blind run is the fair comparison:** 29 caught and 23 false alarms, before refmark had seen this data. Even then it had fewer false alarms than every tool except HalluCiteChecker, which catches 11 fewer problems.
- **After that run I fixed what the misses showed.** The fixes are general rules with their own tests, not rules for these 104 references:
  - names like "Daniel S. Weld", and "et al." before a title, broke the author block;
  - "(visited on 2025)" was read as the year;
  - invented co-authors were not checked;
  - a journal name that does not match the record was not checked;
  - a first name that does not match the record was not checked.

  The fixes kept the synthetic benchmarks below at 125/125, and on real reports they added no false alarms. Still, this data is no longer unseen.
- **Sources matter.** With OpenAlex's free budget used up and arXiv not answering, more real papers come back "not found, check by hand" (13 instead of 2). A [free OpenAlex key](https://help.openalex.org/api/authentication/) avoids most of this.
- **The other tools were run in June and July 2026** by the paper's authors, with their default settings. refmark was run in November 2026.
- **What refmark still gets wrong here. None of these can be settled from an open index:**
  - **One problem reference passes.** It cites conference proceedings, but the paper exists only as an arXiv preprint. Many real conference papers are indexed only through arXiv, so refmark does not flag this. The comment says "found only as a preprint, check that the published version exists".
  - **The 2 false alarms** are a 2019 workshop poster and a 1992 university technical report. No open index lists them, so refmark says "not found, check by hand". That is the right advice, but the benchmark counts it as a flag.

### Synthetic benchmarks

`bench/make_dataset.py` builds benchmarks of 125 references from random OpenAlex articles. Each set holds 60 real references in three styles (APA with DOI, APA without DOI, IEEE) and 65 labelled corruptions of them:

- invented titles
- real titles with another paper's authors
- years shifted by 3 to 6
- DOIs swapped between papers

| Set | Correct (repeat run, cached answers) | Correct (empty cache, OpenAlex and arXiv unavailable) | Bad references passed as verified |
|---|---|---|---|
| `bench/dataset.jsonl` (used while developing) | 125 / 125 | 125 / 125 | 0 / 65 |
| `bench/holdout.jsonl` (not tuned on) | 125 / 125 | 124 / 125 | 0 / 65 |

The last full run started from an empty cache. During it, OpenAlex's free daily budget was used up and arXiv refused requests, which is the hardest setting. The one miss there is deliberate caution: Crossref's record for that report lists no authors, so refmark says it could not check them instead of calling the entry verified.

A run with an empty cache once turned up a weakness: arXiv rate-limits bursts, and a refusal used to make the whole reference "could not check". Now refmark retries arXiv once, then skips it for the rest of the run with a note, as it already did for OpenAlex. The same applies to Open Library.

More than twenty rounds of independent review by other AI models (Gemini, DeepSeek and parallel Claude Sonnet testers who built hostile documents and ran them, plus a separate three-agent security audit) went into these numbers. A fuzz test feeds hundreds of hostile strings through every parser to make sure no pattern can hang. They looked for inputs that make a fake reference pass, or a citation finding false. Every real finding has a regression test in `tests/` (about 200 offline tests, run on Python 3.10 to 3.14; the CI workflow runs them on Linux, Windows and macOS).

Reproduce:

```bash
python bench/run_bench.py bench/holdout.jsonl
python bench/run_external.py
```

The synthetic benchmark is built from indexed papers. On real documents, expect "Not found" for books and grey literature; that is why the verdict says "check by hand".

## How it works

```mermaid
flowchart LR
    A[paper.docx] --> B[Find the reference list]
    B --> C[Parse each entry<br/>DOI, year, title, authors]
    C --> D{DOI?}
    D -- yes --> E[Crossref, DataCite, OpenAlex]
    D -- no --> F[Crossref search, OpenAlex,<br/>arXiv, Open Library]
    E --> G[Compare title, authors, year,<br/>retraction and notices]
    F --> G
    A --> H[Read in-text citations<br/>locally, never sent]
    G --> I[Match citations to entries,<br/>find duplicates]
    H --> I
    I --> J[paper.refmark.docx<br/>comments + shading]
    I --> K[terminal summary,<br/>JSON, exit code]
```

1. **Find the list.** refmark takes the last heading that matches a known reference-section name (a table of contents also says "References") and reads up to the next heading or appendix. It skips short sub-headings inside the list.
2. **Parse each entry.** It extracts the DOI, arXiv id, URL, year and title. A year in brackets wins, and years inside a quoted title are ignored. The title is the text after the year (APA, Harvard) or the quoted text (IEEE, MLA).
3. **Look it up.** An entry with a DOI goes to Crossref, then DataCite, then OpenAlex. An entry without one goes through Crossref bibliographic search, then OpenAlex, then arXiv, then Open Library (for books). Indexes contain duplicates such as re-deposits and preprints, so a title match with the wrong year or authors counts only if no source has a clean record.
4. **Compare.** The title must reach a token-F1 of at least 0.85 (edition markers like "6th ed." are ignored). Authors, year and the retraction flag are then compared.
5. **Cross-check the document.** In-text citations are matched to entries, and repeated entries are found (same DOI, or same title and year).
6. **Write back.** Every entry gets a comment. Sentences with a citation problem get a comment on the citation itself, and the heading gets a summary comment.

`--json report.json` writes `{"file", "version", "sources", "references": [...], "citations": {"style", "read", "missing", "uncited", "order"}}` for one input; with several inputs it writes a list of these objects to the one file. `"file"` is the file name only, never its folder.

refmark caches responses in `~/.cache/refmark/`, so re-runs are instant. Answers are reused for a week and "not found" for a day, so a new retraction or a newly indexed paper shows up on a later run. `--no-cache` turns the cache off. arXiv gets at most one request every 3 seconds, as its terms ask. If arXiv or OpenAlex refuses requests during a run (rate limit, outage), refmark prints one note, carries on with the other sources, and says in each "not found" comment which sources could not be searched.

### OpenAlex budget

Without a key, OpenAlex gives a small free daily budget that everyone on your IP address shares. When it runs out, refmark prints one note and continues with the other sources instead of waiting. A [free key](https://help.openalex.org/api/authentication/) (`refmark setup`, or `OPENALEX_API_KEY`) gives you your own budget. refmark sends the key as a header, never in a URL, and never to any other host.

## Privacy

refmark sends only the reference strings, and only to public scholarly APIs. The body of your document never leaves your computer. The in-text citation check reads it locally, and the reference list ends at the next heading, appendix or run of paragraphs without years, so body text is not sent by mistake. Links inside references are not opened unless you pass `--check-urls` (opening a link tells its owner your IP address), and even then refmark refuses addresses on your local network. No LLM is involved, so every verdict comes from an index record you can open yourself.

If you give a contact e-mail (`refmark setup`, or `REFMARK_MAILTO=you@example.org`), it is added to Crossref requests, which puts you in Crossref's faster "polite pool". This is off by default. API keys and the e-mail are never written into reports, the cache or the annotated document.

## Compared with other tools

Several good open-source checkers already exist. The table compares what their READMEs say (checked 30 November 2026); "not stated" means the README does not mention it, not that the tool cannot do it.

| | refmark | [RefChecker](https://github.com/markrussinovich/refchecker) | [Hallucinator](https://github.com/gianlucasb/hallucinator) | [HalRef](https://github.com/davidjurgens/hallucinated-reference-finder) | [CiteProof](https://github.com/aryan105825/CiteProof) |
|---|---|---|---|---|---|
| Reads Word `.docx` | **yes** | no (exports DOCX) | no | no | no |
| Reads PDF / LaTeX / BibTeX | **yes / yes / yes** | yes / yes / yes | PDF (also ZIP or tar.gz of PDFs) | PDF (tuned for ACL papers) | PDF, pasted text |
| Results as comments inside the document | **yes** | no | no | no (BibTeX comments) | no |
| Citations in the text with no entry, entries never cited | **yes** | numbering and order only | not stated | not stated | no |
| Flags the sentence that cites a retracted or missing source | **yes** | shows the citing sentence in its web UI | not stated | not stated | no |
| Retracted papers | yes | yes | yes | not stated | not stated |
| Expressions of concern, corrections | **yes** | not stated | not stated | not stated | not stated |
| Duplicate entries | yes | when adding entries | not stated | across a batch of PDFs | not stated |
| Wrong authors / wrong journal | yes / yes | yes / yes | yes / not stated | yes, also author order / not stated | first author / yes |
| Corrections as Word tracked changes | **yes** | no | no | no | no |
| Shareable report / BibTeX export | **HTML, BibTeX, JSON** | HTML, Markdown, PDF, DOCX, RIS | JSON, CSV, Markdown, HTML | annotated BibTeX, JSON | JSON, corrected reference |
| Needs an LLM | **no** | for deep checks | no | optional | no |
| Indexes | Crossref, DataCite, OpenAlex, arXiv, Open Library | Semantic Scholar, OpenAlex, Crossref, DBLP, ACL, USENIX | 12+ incl. PubMed, DBLP, Semantic Scholar | Semantic Scholar, Crossref, DBLP, OpenAlex | Crossref, OpenAlex |
| Correct references wrongly flagged on the independent benchmark (false alarms, lower is better) | **2 of 71** | 36 of 71 | 28 of 71 | 53 of 71 | not tested |
| License | MIT | MIT | AGPL-3.0 | MIT | not stated |

Where refmark is ahead:

- **It works where Word users write.** Most theses and reports are written in Word. refmark reads the `.docx` and puts the findings next to the entry and next to the sentence that cites it. As far as I could find, only a commercial Word add-in does that.
- **It checks the document, not only the list.** It finds citations with no entry, entries nobody cites, duplicates, and sentences that rely on a retracted or unfindable source.
- **It cries wolf less.** On the same 104 hand-labelled references, the other tools' flags were real problems about half the time; refmark's were 94 % of the time. No LLM is involved, so every verdict comes from an index record you can open yourself.
- **It reports more than retractions:** expressions of concern and published corrections too.

Where the others are ahead:

- **More indexes.** Hallucinator queries PubMed, Europe PMC and DBLP; RefChecker queries Semantic Scholar and DBLP. These help with medicine and computer science. refmark uses Semantic Scholar when you set a free key in `SEMANTIC_SCHOLAR_API_KEY`; without a key that service refuses most automated requests, and DBLP sits behind a bot check.
- **Web interfaces.** RefChecker and CiteProof have one; refmark is a command-line tool with an HTML report.
- **PDF layout.** A PDF has no paragraphs, only lines. refmark rebuilds entries from them and removes running headers and page numbers. Tools that use a trained layout model (GROBID) do better on unusual two-column layouts.

## Limits

- A numbered reference split across several Word paragraphs is read as separate entries.
- Citations in text boxes and page headers are not read. A superscript number right after a short symbol ("m²", "R²") is taken for a unit, so in the rare case where a citation directly follows such a symbol it is missed (the check stays quiet rather than wrong).
- A PDF gets reports but no annotated copy, and a scanned PDF needs OCR first (refmark says so). A paper found only as an arXiv preprint while the entry cites a journal or proceedings is accepted, with a note to check that the published version exists.
- A thesis with one reference list per chapter gets no in-text citation check (the summary says so), because a citation cannot be matched to "the" list. In a Word file every chapter's entries are still checked; in a PDF or text file only the last list is read.
- When the entry's author is an organisation ("World Health Organization", "European Commission") and the index lists at most one person, the authors are not compared, because a report is usually indexed under the staff who wrote it. Title and year are still checked. For a paper with several authors an organisation is reported as a mismatch. Entries whose authors are written in Chinese, Japanese or Korean, and collaborations ("ATLAS Collaboration"), are also not compared by author.
- In LaTeX, only `.bib` files next to the `.tex` file (or in folders below it) are read, and only `\input` files inside that folder tree.
- Venue names are compared only when the entry names a journal (the word "journal", "transactions", "letters", or Nature, Science, Cell, The Lancet), and only to catch a journal that shares no word with the indexed one.
- A title is accepted with small differences (spelling like "colour" and "color", dropped words, a missing subtitle), but not with a word added, swapped or negated: "does not reduce" is not "does reduce".
- A paragraph after the list that is itself written exactly like a reference ("Smith, J. (2023). Memo title. Internal, 3, 5-9.") is taken for one and looked up. Notes, prose and to-do lines are not. Put a heading such as "Appendix" between the list and anything private.
- In a two-column PDF an entry that breaks across the columns can lose its first lines (the text layer gives the columns in reading order only approximately).
- A PDF running header or footer is recognised when it repeats on several pages. One printed on a single page (only the last page of a short excerpt, say) can be taken for part of the reference list.
- Indexes have gaps. ❌ means "look at this", never "this is fake".

## Develop

```bash
git clone https://github.com/Zeusmma/refmark && cd refmark
python -m venv .venv && .venv/bin/pip install -e ".[dev]"
.venv/bin/pytest                                                     # offline tests
python examples/make_sample.py && refmark examples/sample_paper.docx # live demo
```

## Contributing

Bug reports with a reference that refmark gets wrong help the most; see [CONTRIBUTING.md](CONTRIBUTING.md). Changes are listed in [CHANGELOG.md](CHANGELOG.md).

## Citing

If you use refmark in research, cite it with the metadata in [CITATION.cff](CITATION.cff) (GitHub shows a "Cite this repository" button).

## License

MIT. The external benchmark data belongs to its authors (Badalova & Mayr, CC BY 4.0) and is downloaded, not included.
