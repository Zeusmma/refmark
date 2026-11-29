# Contributing

Bug reports with a reference that refmark gets wrong are the most useful contribution. Please include:

- the reference exactly as written in your document (or the in-text citation and the entry it should match);
- what refmark said, and what is right;
- the output of `refmark --version`.

Do not attach a whole private document. One or two entries are enough.

## Development

```bash
git clone https://github.com/Zeusmma/refmark && cd refmark
python -m venv .venv && .venv/bin/pip install -e ".[dev]"
.venv/bin/pytest                                  # offline, about a second
python bench/run_bench.py bench/holdout.jsonl     # live, a few minutes
```

Every fix comes with a regression test in `tests/test_refmark.py`. The tests never touch the network: they use a fake index client.

Two rules guide changes to the matching logic:

1. A fake or wrong reference must never be marked verified. A change that raises accuracy but lets one corrupted benchmark entry pass is not accepted.
2. When unsure, say "check by hand" rather than "wrong". A false alarm costs the user time and trust.
