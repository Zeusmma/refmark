"""Draw docs/terminal.svg: a refmark run as it looks in a colour terminal (from a real run's text).

    NO_COLOR=1 refmark examples/sample_paper.docx --fix > run.txt; python docs/make_terminal.py run.txt
"""
import html
import sys
from pathlib import Path

COLORS = {"VERIFIED": "#3fb950", "MISMATCH": "#d29922", "RETRACTED": "#f85149", "NOT_FOUND": "#db61a2",
          "WEB": "#58a6ff", "in text": "#d29922", "tracked change": "#a5d6ff"}
lines = ["$ refmark paper.docx --fix"] + Path(sys.argv[1]).read_text("utf-8").splitlines()
lines = [ln if len(ln) <= 92 else ln[:89] + "..." for ln in lines]
W, LH, PAD = 960, 19, 18
H = PAD * 2 + 30 + LH * len(lines)
out = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">',
       f'<rect width="{W}" height="{H}" rx="10" fill="#0d1117"/>',
       '<circle cx="22" cy="18" r="6" fill="#ff5f56"/><circle cx="42" cy="18" r="6" fill="#ffbd2e"/>'
       '<circle cx="62" cy="18" r="6" fill="#27c93f"/>',
       '<g font-family="SFMono-Regular,Menlo,Consolas,monospace" font-size="12.5">']
for i, ln in enumerate(lines):
    y = PAD + 30 + i * LH
    color = "#c9d1d9"
    weight = ""
    for key, c in COLORS.items():
        if ln.startswith("[") and f"] {key}" in ln.split(":")[0] or ln.startswith(key):
            color = c
    if ln.startswith("refmark:") or ln.startswith("$"):
        color, weight = "#f0f6fc", ' font-weight="bold"'
    if ln.startswith("    "):
        color = "#8b949e"
    out.append(f'<text x="{PAD}" y="{y}" fill="{color}"{weight} xml:space="preserve">{html.escape(ln)}</text>')
out.append("</g></svg>")
Path(__file__).with_name("terminal.svg").write_text("\n".join(out), "utf-8")
print("wrote docs/terminal.svg")
