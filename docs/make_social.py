"""Draw docs/social-preview.png (1280x640), the image GitHub shows when the repo link is shared.

    uv run --with matplotlib python docs/make_social.py
"""
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.patches import FancyBboxPatch  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
fig = plt.figure(figsize=(12.8, 6.4), dpi=100)
fig.patch.set_facecolor("#0d1117")
ax = fig.add_axes((0, 0, 1, 1))
ax.set_xlim(0, 1280)
ax.set_ylim(0, 640)
ax.axis("off")
ax.text(80, 470, "refmark", fontsize=64, fontweight="bold", color="#f0f6fc", family="DejaVu Sans")
ax.text(80, 400, "Check the references of a paper: Word, PDF, LaTeX, BibTeX.", fontsize=26, color="#c9d1d9", family="DejaVu Sans")
ax.text(80, 355, "Findings come back as Word comments and reports.", fontsize=26, color="#c9d1d9",
        family="DejaVu Sans")
rows = [("#f85149", "Retracted paper"), ("#db61a2", "Not found in any index"), ("#d29922", "Details do not match"),
        ("#d29922", "Cited in the text, missing from the list"), ("#3fb950", "Verified")]
for i, (color, label) in enumerate(rows):
    y = 255 - i * 44
    ax.add_patch(FancyBboxPatch((80, y - 12), 26, 26, boxstyle="round,pad=2,rounding_size=6", color=color))
    ax.text(125, y, label, fontsize=19, color="#e6edf3", va="center", family="DejaVu Sans")
ax.text(1200, 40, "Crossref · DataCite · OpenAlex · arXiv · Open Library   ·   no LLM   ·   MIT",
        fontsize=14, color="#8b949e", ha="right", family="DejaVu Sans")
fig.savefig(ROOT / "docs" / "social-preview.png", facecolor=fig.get_facecolor(), metadata={"Software": None})
print("wrote docs/social-preview.png")
