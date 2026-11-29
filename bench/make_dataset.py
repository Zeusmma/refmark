"""Build bench/dataset.jsonl: real references sampled from OpenAlex plus labelled corruptions of them.

Labels: real -> VERIFIED; fabricated title -> NOT_FOUND; real title with another paper's authors (chimera),
year shifted by 3+, or another paper's DOI -> MISMATCH. Frozen to disk so the benchmark is reproducible.
"""
import json
import os
import random
import sys
import urllib.request
from pathlib import Path

URL = ("https://api.openalex.org/works?sample=80&seed={seed}&per_page=80"
       "&filter=type:article,cited_by_count:>20,has_doi:true,language:en,publication_year:1990-2025"
       "&select=title,publication_year,authorships,doi,primary_location")


def fetch(seed):
    req = urllib.request.Request(URL.format(seed=seed), headers={"User-Agent": "refmark-bench/0.1"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.load(r)["results"]


def surname_initials(name):
    parts = name.split()
    return f"{parts[-1]}, " + " ".join(p[0] + "." for p in parts[:-1]) if len(parts) > 1 else name


def apa(w, title=None, year=None, authors=None, doi="keep"):
    names = authors if authors is not None else [a["author"]["display_name"] for a in w["authorships"][:6]]
    au = ", ".join(surname_initials(n) for n in names[:5]) + (", et al." if len(names) > 5 else "")
    venue = (((w.get("primary_location") or {}).get("source") or {}).get("display_name")) or "Journal"
    s = f"{au} ({year or w['publication_year']}). {title or w['title']}. {venue}."
    d = w["doi"].replace("https://doi.org/", "") if doi == "keep" else doi
    return s + (f" https://doi.org/{d}" if d else "")


def ieee(w, n):
    names = [a["author"]["display_name"] for a in w["authorships"][:3]]
    au = ", ".join(" ".join(p[0] + "." for p in x.split()[:-1]) + " " + x.split()[-1] for x in names if x.split())
    venue = (((w.get("primary_location") or {}).get("source") or {}).get("display_name")) or "Journal"
    return f'[{n}] {au}, "{w["title"]}," {venue}, {w["publication_year"]}.'


def main(out):
    rng = random.Random(7)
    works = [w for w in fetch(int(os.environ.get("SEED", 42))) if w.get("title") and len(w["title"].split()) >= 4 and w["authorships"]
             and all(a["author"].get("display_name") for a in w["authorships"][:3])][:60]
    rows = []
    for i, w in enumerate(works):
        style = i % 3
        if style == 0:
            rows.append({"ref": apa(w), "label": "VERIFIED", "kind": "real-apa-doi"})
        elif style == 1:
            rows.append({"ref": apa(w, doi=None), "label": "VERIFIED", "kind": "real-apa-nodoi"})
        else:
            rows.append({"ref": ieee(w, i + 1), "label": "VERIFIED", "kind": "real-ieee"})
    for i in range(20):
        a, b = rng.sample(works, 2)
        ta, tb = a["title"].split(), b["title"].split()
        fake = " ".join(ta[: max(2, len(ta) // 2)] + tb[len(tb) // 2:])
        rows.append({"ref": apa(a, title=fake, doi=None), "label": "NOT_FOUND", "kind": "fabricated-title"})
    for i in range(15):
        a, b = rng.sample(works, 2)
        other = [x["author"]["display_name"] for x in b["authorships"][:4]]
        rows.append({"ref": apa(a, authors=other, doi=None), "label": "MISMATCH", "kind": "chimera-authors"})
    for w in rng.sample(works, 15):
        rows.append({"ref": apa(w, year=w["publication_year"] - rng.choice([3, 4, 6]), doi=None),
                     "label": "MISMATCH", "kind": "wrong-year"})
    for i in range(15):
        a, b = rng.sample(works, 2)
        rows.append({"ref": apa(a, doi=b["doi"].replace("https://doi.org/", "")), "label": "MISMATCH",
                     "kind": "wrong-doi"})
    Path(out).write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", "utf-8")
    print(f"{len(rows)} rows -> {out}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else Path(__file__).with_name("dataset.jsonl"))
