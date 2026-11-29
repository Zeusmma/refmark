"""Run refmark on bench/dataset.jsonl against the live indexes and print a confusion table."""
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

from refmark.check import check_all
from refmark.parse import parse_reference
from refmark.sources import Client


def main(path):
    rows = [json.loads(line) for line in Path(path).read_text("utf-8").splitlines() if line.strip()]
    client = Client()
    results = check_all([parse_reference(r["ref"], i) for i, r in enumerate(rows)], client, workers=4)
    for w in client.warnings:  # a skipped source changes the numbers: say so next to them
        print(f"note: {w}")
    by_kind = defaultdict(Counter)
    wrong = []
    for row, res in zip(rows, results):
        ok = res.verdict == row["label"] or (row["label"] == "MISMATCH" and res.verdict == "NOT_FOUND"
                                             and row["kind"] == "chimera-authors")
        by_kind[row["kind"]]["ok" if ok else "bad"] += 1
        if not ok:
            wrong.append((row["kind"], res.verdict, row["ref"][:110], res.reasons[:2]))
    total_ok = sum(c["ok"] for c in by_kind.values())
    print("| kind | correct | total |\n|---|---|---|")
    for k, c in by_kind.items():
        print(f"| {k} | {c['ok']} | {c['ok'] + c['bad']} |")
    print(f"| **all** | **{total_ok}** | **{len(rows)}** |")
    real = [res for row, res in zip(rows, results) if row["label"] == "VERIFIED"]
    fakes = [res for row, res in zip(rows, results) if row["label"] != "VERIFIED"]
    print(f"\nfalse alarms on real references: {sum(r.verdict != 'VERIFIED' for r in real)}/{len(real)}")
    print(f"bad references passed as verified: {sum(r.verdict == 'VERIFIED' for r in fakes)}/{len(fakes)}")
    for w in wrong:
        print("WRONG", w)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else Path(__file__).with_name("dataset.jsonl"))
