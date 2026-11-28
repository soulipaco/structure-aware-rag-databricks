"""Build the README's "How it works" diagram from the repository itself.

    python docs/brand/build.py

Writes ``docs/img/how-it-works-{light,dark}.svg``. Standard library only.

The worked example in the diagram (the one-hop question and its two citations) is
read from the reviewed gold set ``data/evaluation/ecfr_gold.json``, and the corpus
date from the pinned manifest ``data/manifests/ecfr_title21_demo.json``, so the
picture cannot drift from the evaluation it illustrates. Every word in the SVG is
set here, in code.
"""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GOLD = ROOT / "data" / "evaluation" / "ecfr_gold.json"
MANIFEST = ROOT / "data" / "manifests" / "ecfr_title21_demo.json"
IMG = ROOT / "docs" / "img"

THEMES = {
    "light": {
        "bg": "#f7f5f0", "card": "#ffffff", "ink": "#1e2a32", "muted": "#5b6670",
        "line": "#d9d4c7", "accent": "#3a6ea5", "accent_soft": "#e0e9f4",
        "edge": "#a86f12", "edge_soft": "#f5e9cf",
    },
    "dark": {
        "bg": "#0d1117", "card": "#161b22", "ink": "#e6edf3", "muted": "#9aa7b4",
        "line": "#30363d", "accent": "#6f9fd6", "accent_soft": "#16263a",
        "edge": "#e0a94a", "edge_soft": "#3a2c12",
    },
}

SANS = "Segoe UI, -apple-system, BlinkMacSystemFont, Helvetica, Arial, sans-serif"
MONO = "ui-monospace, SFMono-Regular, Consolas, Menlo, monospace"


def esc(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def one_hop_example() -> tuple[str, str, str]:
    """The reviewed one-hop question and its (source, target) sections."""
    gold = json.loads(GOLD.read_text(encoding="utf-8"))
    item = next(q for q in gold["in_scope"] if q["type"] == "one_hop_cross_reference")
    source, target = item["expected_citations"][:2]
    return item["query"], source, target


def corpus_version() -> str:
    return json.loads(MANIFEST.read_text(encoding="utf-8"))["corpus_version"]


def section(citation: str) -> str:
    """'21 CFR 211.3' -> '§ 211.3'."""
    return "§ " + citation.split()[-1]


# --------------------------------------------------------------------------- drawing


def box(p, t, x, y, w, h, title, sub, mono=None, *, fill=None, stroke=None, title_col=None,
        mono_col=None):
    p.append(
        f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="12" fill="{fill or t["card"]}" '
        f'stroke="{stroke or t["line"]}" stroke-width="1.5"/>'
    )
    p.append(
        f'<text x="{x + w / 2}" y="{y + 30}" text-anchor="middle" font-family="{SANS}" font-size="15" '
        f'font-weight="600" fill="{title_col or t["ink"]}">{esc(title)}</text>'
    )
    for k, line in enumerate(sub):
        p.append(
            f'<text x="{x + w / 2}" y="{y + 54 + k * 17}" text-anchor="middle" font-family="{SANS}" '
            f'font-size="12.5" fill="{t["muted"]}">{esc(line)}</text>'
        )
    if mono:
        p.append(
            f'<text x="{x + w / 2}" y="{y + h - 16}" text-anchor="middle" font-family="{MONO}" '
            f'font-size="13" fill="{mono_col or t["accent"]}">{esc(mono)}</text>'
        )


def arrow(p, t, x1, y1, x2, y2, colour=None, dashed=False):
    c = colour or t["muted"]
    dash = ' stroke-dasharray="5 5"' if dashed else ""
    p.append(f'<path d="M{x1},{y1} L{x2},{y2}" stroke="{c}" stroke-width="1.8" fill="none"{dash}/>')
    # arrow head pointing along the segment (horizontal or vertical only)
    if y1 == y2:
        s = 1 if x2 > x1 else -1
        p.append(f'<path d="M{x2},{y2} l{-8 * s},-5 l0,10 z" fill="{c}"/>')
    else:
        s = 1 if y2 > y1 else -1
        p.append(f'<path d="M{x2},{y2} l-5,{-8 * s} l10,0 z" fill="{c}"/>')


def note(p, t, x, y, w, h, title, sub, *, fill, title_col):
    p.append(
        f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="10" fill="{fill}"/>'
        f'<text x="{x + 16}" y="{y + 24}" font-family="{SANS}" font-size="14" font-weight="600" '
        f'fill="{title_col}">{esc(title)}</text>'
    )
    for k, line in enumerate(sub):
        p.append(
            f'<text x="{x + 16}" y="{y + 44 + k * 17}" font-family="{SANS}" font-size="12.5" '
            f'fill="{t["muted"]}">{esc(line)}</text>'
        )


def diagram_svg(theme: str) -> str:
    t = THEMES[theme]
    _query, src, dst = one_hop_example()
    version = corpus_version()
    w, h = 1200, 440
    p = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}" role="img" '
        f'aria-label="How a question becomes cited evidence: a structure-preserving parse, a rebuilt '
        f'hierarchy, a vector hit, one exact CFR edge from {esc(section(src))} to {esc(section(dst))}, '
        f'and the document\'s own words returned as cited evidence">',
        f'<rect width="{w}" height="{h}" rx="16" fill="{t["bg"]}"/>',
    ]

    bw, bh, gap = 206, 136, 30
    y = 162
    xs = [24 + i * (bw + gap) for i in range(5)]
    box(p, t, xs[0], y, bw, bh, "Parse, keep structure",
        ["eCFR XML split into parts,", "subparts and sections,", "each with a stable ID"],
        f"pinned {version}")
    box(p, t, xs[1], y, bw, bh, "Rebuild the hierarchy",
        ["each chunk carries its", "heading path; parent and", "siblings attach in budget"],
        "heading_path")
    box(p, t, xs[2], y, bw, bh, "Vector hit",
        ["vector search over the", "retrieval text, above the", "backend's own score floor"],
        src)
    box(p, t, xs[3], y, bw, bh, "One exact CFR edge",
        ["the cited section, resolved", "in the pinned corpus:", "one hop, then stop"],
        f"{section(src)} → {section(dst)}",
        fill=t["edge_soft"], stroke=t["edge"], title_col=t["edge"], mono_col=t["edge"])
    box(p, t, xs[4], y, bw, bh, "Cited evidence",
        ["the document's own words,", "each section citable", "on its own"],
        f"{section(src)} + {section(dst)}",
        fill=t["accent_soft"], stroke=t["accent"], title_col=t["accent"])
    for i in range(4):
        colour = t["edge"] if i in (2, 3) else None
        arrow(p, t, xs[i] + bw, y + bh / 2, xs[i + 1] - 4, y + bh / 2, colour=colour)

    # the evidence boundary, above: two text fields per chunk
    lane_y, lane_h = 30, 64
    lx0, lx1 = xs[1], xs[4] + bw
    p.append(
        f'<rect x="{lx0}" y="{lane_y}" width="{lx1 - lx0}" height="{lane_h}" rx="12" '
        f'fill="{t["accent_soft"]}" stroke="{t["accent"]}" stroke-width="1.2" stroke-dasharray="6 5"/>'
    )
    cx = (lx0 + lx1) / 2
    p.append(
        f'<text x="{cx}" y="{lane_y + 27}" text-anchor="middle" font-family="{SANS}" font-size="15" '
        f'font-weight="600" fill="{t["accent"]}">Generated text is a retrieval aid, never evidence</text>'
    )
    p.append(
        f'<text x="{cx}" y="{lane_y + 48}" text-anchor="middle" font-family="{SANS}" font-size="12.5" '
        f'fill="{t["muted"]}">every chunk keeps two fields: what gets searched, and what may be quoted</text>'
    )
    lane_bottom = lane_y + lane_h
    arrow(p, t, xs[1] + bw / 2, y - 2, xs[1] + bw / 2, lane_bottom + 4, colour=t["accent"])
    for x, label in ((xs[2] + bw / 2, "retrieval_text"), (xs[4] + bw / 2, "evidence_text")):
        arrow(p, t, x, lane_bottom, x, y - 4, colour=t["accent"])
        p.append(
            f'<text x="{x + 10}" y="{lane_bottom + 38}" font-family="{MONO}" font-size="12.5" '
            f'fill="{t["accent"]}">{label}</text>'
        )

    # notes, below
    ny, nh = 334, 78
    note(p, t, xs[0], ny, xs[1] + bw - xs[0], nh, "Governed Delta tables",
         ["knowledge_chunks and relation_edges, merged per project", "and collection; the index syncs from the table"],
         fill=t["accent_soft"], title_col=t["accent"])
    bx = xs[2]
    p.append(
        f'<path d="M{bx + bw / 2},{y + bh} L{bx + bw / 2},{ny}" stroke="{t["muted"]}" '
        f'stroke-width="1.5" stroke-dasharray="4 4" fill="none"/>'
    )
    note(p, t, bx, ny, xs[4] + bw - bx, nh, "Without the edge, the baseline stops at the vector hit",
         [f"It returns the pointer in {section(src)}, but not the {section(dst)} text it points to.",
          "Below the score floor it abstains: an out-of-scope question gets no context at all."],
         fill=t["card"], title_col=t["ink"])
    p.append(
        f'<rect x="{bx}" y="{ny}" width="{xs[4] + bw - bx}" height="{nh}" rx="10" fill="none" '
        f'stroke="{t["line"]}" stroke-width="1.5"/>'
    )
    p.append("</svg>")
    return "\n".join(p)


def main() -> None:
    IMG.mkdir(parents=True, exist_ok=True)
    for theme in ("light", "dark"):
        (IMG / f"how-it-works-{theme}.svg").write_text(diagram_svg(theme), encoding="utf-8")


if __name__ == "__main__":
    main()
