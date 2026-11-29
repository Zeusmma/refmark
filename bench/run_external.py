"""Run refmark on an independent, manually labelled dataset and compare it with five other checkers.

Dataset: Badalova & Mayr, "Manual Reference Verification Dataset for Hallucinated and Suspicious Citation
Detection Tools", Zenodo, doi:10.5281/zenodo.21457492, CC BY 4.0. It accompanies arXiv:2607.22693 and holds
104 references from three papers (71 verified, 33 problematic by hand) and the flagged / not_flagged output
of CheckIfExist, HalluCiteChecker, Hallucinator, HalRef and RefChecker, tested June-July 2026.

    python bench/run_external.py            # downloads the CSV once into bench/.external/, writes the results

refmark "flags" a reference when its verdict is not verified / web source / technical standard, which is
also what makes it exit with code 1. The result is written to bench/external_results.json.
"""
from __future__ import annotations

import csv
import io
import json
import sys
import urllib.request
from collections import Counter
from pathlib import Path

from refmark.check import check_all
from refmark.docio import FINE
from refmark.parse import parse_reference
from refmark.sources import Client

URL = "https://zenodo.org/api/records/21457492/files/manual_reference_verification_dataset.csv/content"
HERE = Path(__file__).parent
CACHE = HERE / ".external" / "manual_reference_verification_dataset.csv"
TOOLS = {"checkifexist": "CheckIfExist", "hallucitechecker": "HalluCiteChecker", "hallucinator": "Hallucinator",
         "halref": "HalRef", "refchecker": "RefChecker"}


def load() -> list[dict]:
    if not CACHE.exists():
        CACHE.parent.mkdir(exist_ok=True)
        with urllib.request.urlopen(URL, timeout=60) as r:
            CACHE.write_bytes(r.read())
    lines = []
    for raw in CACHE.read_bytes().split(b"\n"):  # a few rows were saved in a DOS code page, the rest in UTF-8
        try:
            lines.append(raw.decode("utf-8"))
        except UnicodeDecodeError:
            lines.append(raw.decode("cp850"))
    return list(csv.DictReader(io.StringIO("\n".join(lines))))


def score(flags: list[bool], rows: list[dict]) -> dict:
    bad = [r["manual_label"] == "problematic" for r in rows]
    return {"caught": sum(f and b for f, b in zip(flags, bad)), "problematic": sum(bad),
            "false_alarms": sum(f and not b for f, b in zip(flags, bad)), "verified": len(bad) - sum(bad)}


def main() -> int:
    rows = load()
    client = Client()
    results = check_all([parse_reference(r["reference"], i + 1) for i, r in enumerate(rows)], client, workers=4)
    for w in client.warnings:
        print(f"note: {w}", file=sys.stderr)
    out = {name: score([r[col] == "flagged" for r in rows], rows) for col, name in TOOLS.items()}
    out["refmark"] = score([res.verdict not in FINE for res in results], rows)
    out["_refmark_verdicts"] = Counter(f"{r['manual_label']}/{res.verdict}" for r, res in zip(rows, results))
    out["_refmark_unchecked"] = sum(res.verdict == "UNCHECKED" for res in results)
    out["_sources_skipped"] = [n for n, off in (("OpenAlex", client.openalex_off), ("arXiv", client.arxiv_off)) if off]
    out["_rows"] = [{"doc": r["document_id"], "n": r["reference_number"], "label": r["manual_label"],
                     "verdict": res.verdict, "reasons": res.reasons} for r, res in zip(rows, results)]
    (HERE / "external_results.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), "utf-8")
    print("| Tool | Problems caught (of 33) | Correct references flagged (of 71) |\n|---|---|---|")
    for name in [*TOOLS.values(), "refmark"]:
        s = out[name]
        print(f"| {name} | {s['caught']} | {s['false_alarms']} |")
    print(f"refmark verdicts: {dict(out['_refmark_verdicts'])}; skipped sources: {out['_sources_skipped']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
