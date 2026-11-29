"""Draw docs/external-benchmark.svg from bench/external_results.json.

    uv run --with matplotlib python docs/make_charts.py
"""
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
data = json.loads((ROOT / "bench" / "external_results.json").read_text("utf-8"))
tools = ["CheckIfExist", "HalluCiteChecker", "Hallucinator", "HalRef", "RefChecker", "refmark"]
caught = [data[t]["caught"] for t in tools]
alarms = [data[t]["false_alarms"] for t in tools]
n_bad, n_ok = data["refmark"]["problematic"], data["refmark"]["verified"]

INK, MUTED, GRID = "#1f2328", "#59636e", "#d1d9e0"
OTHER, OURS = "#9aa4af", "#0969da"
colors = [OURS if t == "refmark" else OTHER for t in tools]

plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 11, "text.color": INK, "axes.labelcolor": INK,
                     "xtick.color": MUTED, "ytick.color": INK, "svg.fonttype": "none"})
fig, axes = plt.subplots(1, 2, figsize=(11, 4.2), sharey=True)
fig.patch.set_facecolor("white")
panels = [(axes[0], caught, n_bad, f"Problem references caught (of {n_bad})", "higher is better"),
          (axes[1], alarms, n_ok, f"Correct references wrongly flagged (of {n_ok})", "false alarms: lower is better")]
for ax, values, total, title, hint in panels:
    ax.barh(tools, values, color=colors, height=0.62)
    ax.set_xlim(0, total)
    ax.set_title(f"{title}\n", loc="left", fontsize=12.5, fontweight="bold")
    ax.text(0, 1.02, hint, transform=ax.transAxes, color=MUTED, fontsize=10)
    for y, v in enumerate(values):
        ax.text(v + total * 0.015, y, f"{v}  ({v / total:.0%})", va="center", fontsize=10,
                color=OURS if tools[y] == "refmark" else MUTED, fontweight="bold" if tools[y] == "refmark" else None)
    ax.grid(axis="x", color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    for side in ("top", "right", "left"):
        ax.spines[side].set_visible(False)
    ax.spines["bottom"].set_color(GRID)
    ax.tick_params(axis="y", length=0)
axes[0].invert_yaxis()
for label in axes[0].get_yticklabels():
    if label.get_text() == "refmark":
        label.set_fontweight("bold")
        label.set_color(OURS)
fig.text(0.01, 0.012, "Dataset and other tools' results: Badalova & Mayr 2026, doi:10.5281/zenodo.21457492 (CC BY 4.0), "
         "104 references labelled by hand.\nrefmark 0.2.0 with all its sources answering. Without OpenAlex: 32 caught, 6 "
         "flagged. First blind run (without OpenAlex): 29 and 23. Reproduce: python bench/run_external.py",
         fontsize=8.5, color=MUTED, linespacing=1.5)
fig.tight_layout(rect=(0, 0.08, 1, 1))
fig.savefig(ROOT / "docs" / "external-benchmark.svg", metadata={"Date": None, "Creator": None})
fig.savefig(ROOT / "docs" / "external-benchmark.png", dpi=160, metadata={"Software": None})
print("wrote docs/external-benchmark.svg and .png")

# --- trade-off: every tool as a point (top-left is best) -------------------------------------------------
fig, ax = plt.subplots(figsize=(8.2, 5.4))
fig.patch.set_facecolor("white")
for t, c, a in zip(tools, caught, alarms):
    x, y = a / n_ok * 100, c / n_bad * 100
    ours = t == "refmark"
    ax.scatter(x, y, s=230 if ours else 120, color=OURS if ours else OTHER, zorder=3,
               edgecolor="white", linewidth=1.5)
    ax.annotate(t, (x, y), xytext=(12, -16 if ours else -4), textcoords="offset points", fontsize=11,
                color=OURS if ours else INK, fontweight="bold" if ours else None)
ax.annotate("better", xy=(12, 90), xytext=(24, 74), fontsize=10, color=MUTED, ha="center",
            arrowprops={"arrowstyle": "->", "color": MUTED, "shrinkA": 4, "shrinkB": 10})
ax.set_xlim(0, 80)
ax.set_ylim(45, 102)
ax.set_xlabel("Correct references wrongly flagged (%), lower is better")
ax.set_ylabel("Problem references caught (%), higher is better")
ax.set_title("Catching problems without crying wolf\n", loc="left", fontsize=13, fontweight="bold")
ax.grid(color=GRID, linewidth=0.8)
ax.set_axisbelow(True)
for side in ("top", "right"):
    ax.spines[side].set_visible(False)
fig.text(0.01, 0.01, "Same 104 hand-labelled references for every tool (Badalova & Mayr 2026, CC BY 4.0).",
         fontsize=8.5, color=MUTED)
fig.tight_layout(rect=(0, 0.04, 1, 1))
fig.savefig(ROOT / "docs" / "tradeoff.svg", metadata={"Date": None, "Creator": None})

# --- precision: of the references a tool flags, how many really have a problem ----------------------------
prec = [c / (c + a) * 100 if c + a else 0 for c, a in zip(caught, alarms)]
order = sorted(range(len(tools)), key=lambda i: prec[i])
fig, ax = plt.subplots(figsize=(8.2, 3.8))
fig.patch.set_facecolor("white")
ax.barh([tools[i] for i in order], [prec[i] for i in order], color=[colors[i] for i in order], height=0.62)
for y, i in enumerate(order):
    ours = tools[i] == "refmark"
    ax.text(prec[i] + 1, y, f"{prec[i]:.0f}%  ({caught[i]} of {caught[i] + alarms[i]} flags)", va="center",
            fontsize=10, color=OURS if ours else MUTED, fontweight="bold" if ours else None)
ax.set_xlim(0, 115)
ax.set_xticks([0, 25, 50, 75, 100])
ax.set_title("When a tool flags a reference, how often is it really wrong?\n", loc="left", fontsize=12.5,
             fontweight="bold")
ax.grid(axis="x", color=GRID, linewidth=0.8)
ax.set_axisbelow(True)
for side in ("top", "right", "left"):
    ax.spines[side].set_visible(False)
ax.tick_params(axis="y", length=0)
for label in ax.get_yticklabels():
    if label.get_text() == "refmark":
        label.set_fontweight("bold")
        label.set_color(OURS)
fig.tight_layout()
fig.savefig(ROOT / "docs" / "precision.svg", metadata={"Date": None, "Creator": None})
print("wrote docs/tradeoff.svg and docs/precision.svg")
