# Changelog

## 0.4.0 (2026-11-29)

- **PDF input** (optional `pdf` extra, or `pip install pypdf`). Entries are rebuilt from lines, words broken at line ends are rejoined, DOIs and links broken across lines are repaired, and running headers, footers and page numbers are removed. A scanned PDF without a text layer is reported as such.
- **LaTeX and BibTeX input.** A `.bib` file is checked entry by entry from its fields (`@string`, `#` concatenation, TeX accents, `crossref`, braced organisation names, DOI links). A `.tex` file is checked against its `\bibliography` / `\addbibresource` files or its `thebibliography` list. Every `\cite`-family key is matched exactly, including in `\input` files and after the bibliography. Only files inside the document's folder are read.
- **Superscript-number citations** in Word (Nature, Vancouver). Units and powers such as m², R² and 10³ are left alone.
- **Chicago notes-bibliography:** a note naming the author and title counts as a citation.
- **Semantic Scholar** as an optional source when `SEMANTIC_SCHOLAR_API_KEY` is set. The key is sent in a header only.
- A mismatch found while OpenAlex or arXiv was not answering says so, since the clean record may be in that source.
- **Privacy:**
  - text after the reference list without a heading is no longer sent;
  - the JSON report records the file name, not its full path;
  - IPv4-compatible IPv6 and multicast addresses are refused for `--check-urls`.
- A report file that cannot be written gives a message and exit code 2, not a traceback.

## 0.3.0 (2026-11-27)

- **`--fix`:** safe corrections as Word tracked changes, to accept or reject in Word:
  - the indexed year, when it is the only difference;
  - the right DOI, when the written one belongs to another paper;
  - a missing DOI.
- **`--html`:** a self-contained one-page report (no scripts, light and dark mode, phone width), with the entries that need attention first.
- **`--bib`:** BibTeX built from the index records, with corrected metadata. Retractions are marked; wrong-paper matches and duplicates are left out.
- **Several files at once:** `refmark students/*.docx`. You get one annotated copy and one report per file, a final tally, and the worst exit code.
- **Source age and numbering order** in the summary: median year, sources older than 10 years, and IEEE/Vancouver entries not numbered in order of first citation.
- Coloured terminal output with a progress counter. Plain output when piped or when `NO_COLOR` is set.
- **Hardening from four parallel Claude Sonnet testers** who built hostile documents and ran them:
  - a title with one word added, swapped or negated is no longer verified;
  - one invented co-author in a short list is caught;
  - Harvard `'Title'`, MLA "Smith, John, et al.", GOST "//", Turkish capitals and Cyrillic names are read;
  - footnotes, endnotes and text after the list (appendices) count as citations;
  - theses with one list per chapter skip the citation check instead of reporting false "no entry";
  - prose under a stray "Sources" heading is never sent;
  - outputs can never overwrite an input;
  - zip bombs are refused;
  - escape codes are stripped from terminal output;
  - the cache is private (0600);
  - NAT64 addresses are blocked;
  - malformed index data reports "could not check" instead of crashing;
  - a regular expression that could hang on long lists of capitalised words was rewritten, and a fuzz test guards all patterns.

## 0.2.0 (2026-11-27)

- **In-text citations.** Citations in the text are matched to the reference list, in numeric (`[3]`, `[3–5]`, `[1]–[3]`, `[1, §3.2]`) and author-year styles (`(LeCun et al., 2015)`, `Vaswani et al. (2017)`, `(Wang et al., 2024, Table 9)`). refmark reports citations with no entry, entries never cited, and sentences that cite a retracted or unfindable source. The comment is placed on the citation itself. Citations in Zotero, Mendeley and Word content controls are read. This check runs locally.
- **Duplicates.** The same work listed twice is reported (same DOI, or same title and year).
- **Publisher notices.** Expressions of concern, corrections and withdrawals from Crossref are reported. An entry without a DOI gets the DOI that was found.
- **arXiv rate limits.** arXiv is retried once and then skipped for the run, like OpenAlex. A rate limit no longer makes a reference "could not check". "Not found" now lists only the sources that were searched.
- **Independent benchmark.** `bench/run_external.py` runs refmark on the hand-labelled dataset of Badalova & Mayr (2026) and compares it with five other checkers (`docs/external-benchmark.svg`).
- **Parsing fixes found on that dataset:** full names with middle initials ("Daniel S. Weld") no longer break the author block; "et al." before a title ends it; "arXiv, 1610.02424" is read; access dates ("visited on 04/24/2025") are not taken for the publication year; "Goran Duck et al." finds the lead author.
- **Invented co-authors.** Two or more cited surnames that are missing from a complete index record make the entry a mismatch. Transliterations (Müller and Mueller) count as the same name.
- **Misread titles.** If the parser misreads the title but the full indexed title appears in the entry between punctuation marks, the entry still matches. This does not apply when a colon, dash or more words follow the title.
- **Venue and first-name checks.** An entry that names a journal sharing no word with the indexed venue is a mismatch, and so is a written-out first name that differs from the index ("Sunil Reddy" for Siva Reddy). An arXiv record, which has neither field, cannot clear these.
- **Fewer false alarms:** an organisation author is not compared with the staff the index lists; a group author named in the title ("Qwen") is skipped; a later arXiv version's year is accepted; a page or article number is not read as the year ("13(8): 1876"); a lost space after a period and a lost apostrophe ("don?t") are repaired; "knowledgebase" matches "Knowledge-Base".
- **Hardening from a review by six parallel model reviewers** (Gemini, DeepSeek):
  - names in the title or venue no longer count as authors;
  - "Smith, A., Fake, B., et al." checks every name;
  - an organisation cited for a multi-author paper is a mismatch;
  - out-of-range years like "(2105)" are compared;
  - DNS rebinding is blocked for `--check-urls`;
  - `REFMARK_MAILTO` stays out of URLs and the cache;
  - `w:shd` is written in schema order;
  - captions after the list are not sent;
  - Chinese GB/T 7714 ("Title[J]") and GOST entries are read;
  - Turkish, Nordic and Cyrillic names are read in citations;
  - Turkish headings written in capitals are found;
  - "Ek, A." no longer ends the list;
  - later book editions are accepted;
  - an organisation cited by its acronym matches its full name.
- Output works on Windows consoles that cannot print the verdict icons.
- JSON report is now an object: `{"version", "references", "citations"}`.
- Word text boxes are no longer read as part of the paragraph they are anchored in.

## 0.1.0 (2026-11-27)

First release: reads the reference list of a `.docx`, `.txt` or `.md` file, checks each entry against Crossref, DataCite, OpenAlex, arXiv and Open Library, and writes the verdicts back as Word comments with shading.
