"""Render sanitized, reproducible portfolio evidence from reviewed live metrics."""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "assets"
OUT.mkdir(parents=True, exist_ok=True)

INK = "#17212B"
MUTED = "#5E6B78"
LINE = "#D9E0E7"
PANEL = "#F7F9FB"
BLUE = "#2563A6"
BLUE_LIGHT = "#DCEAF7"
GOLD = "#C28A16"
GOLD_LIGHT = "#F6E8BF"
GREEN = "#248052"
WHITE = "#FFFFFF"


def font(size: int, *, bold: bool = False, mono: bool = False) -> ImageFont.FreeTypeFont:
    if mono:
        path = Path("C:/Windows/Fonts/consola.ttf")
    elif bold:
        path = Path("C:/Windows/Fonts/seguisb.ttf")
    else:
        path = Path("C:/Windows/Fonts/segoeui.ttf")
    return ImageFont.truetype(str(path), size)


def header(draw: ImageDraw.ImageDraw, title: str, subtitle: str) -> None:
    draw.text((90, 68), title, fill=INK, font=font(43, bold=True))
    draw.text((90, 128), subtitle, fill=MUTED, font=font(22))
    draw.line((90, 174, 1510, 174), fill=LINE, width=2)


def footer(draw: ImageDraw.ImageDraw, text: str, *, y: int = 820) -> None:
    draw.line((90, y, 1510, y), fill=LINE, width=2)
    draw.text((90, y + 20), text, fill=MUTED, font=font(17))


def rounded_panel(draw: ImageDraw.ImageDraw, box: tuple[int, int, int, int]) -> None:
    draw.rounded_rectangle(box, radius=20, fill=PANEL, outline=LINE, width=2)


def wrapped(
    draw: ImageDraw.ImageDraw,
    text: str,
    text_font: ImageFont.FreeTypeFont,
    max_width: int,
) -> str:
    """Wrap text by rendered width for stable card layouts."""
    lines: list[str] = []
    current = ""
    for word in text.split():
        candidate = f"{current} {word}".strip()
        if draw.textbbox((0, 0), candidate, font=text_font)[2] <= max_width:
            current = candidate
        else:
            if current:
                lines.append(current)
            current = word
    if current:
        lines.append(current)
    return "\n".join(lines)


def render_governed_state() -> None:
    image = Image.new("RGB", (1600, 900), WHITE)
    draw = ImageDraw.Draw(image)
    header(
        draw,
        "Governed Databricks state",
        "Live public eCFR demo · Unity Catalog managed Delta tables · Vector Search delta sync",
    )

    cards = [
        ((90, 220, 530, 470), "KNOWLEDGE CHUNKS", "82", "managed Delta rows"),
        ((580, 220, 1020, 470), "RELATION EDGES", "60", "47 resolved · 13 out-of-corpus"),
        ((1070, 220, 1510, 470), "INDEXED ROWS", "82", "matches the governed chunk table"),
    ]
    for box, label, value, detail in cards:
        rounded_panel(draw, box)
        draw.text((box[0] + 34, box[1] + 30), label, fill=MUTED, font=font(18, bold=True))
        draw.text((box[0] + 34, box[1] + 82), value, fill=INK, font=font(74, bold=True))
        draw.text((box[0] + 34, box[1] + 184), detail, fill=MUTED, font=font(20))

    rounded_panel(draw, (90, 515, 1510, 775))
    draw.text((126, 548), "VECTOR SEARCH", fill=MUTED, font=font(18, bold=True))
    draw.rounded_rectangle((126, 594, 258, 642), radius=24, fill="#E3F3EA")
    draw.ellipse((145, 611, 161, 627), fill=GREEN)
    draw.text((174, 603), "READY", fill=GREEN, font=font(18, bold=True))

    facts = [
        ("Index type", "DELTA_SYNC"),
        ("Pipeline mode", "TRIGGERED"),
        ("Search mode", "HYBRID"),
        ("Embedded column", "retrieval_text"),
        ("Primary key", "chunk_id"),
        ("Source", "knowledge_chunks"),
    ]
    for idx, (label, value) in enumerate(facts):
        col = idx % 3
        row = idx // 3
        x = 360 + col * 370
        y = 566 + row * 92
        draw.text((x, y), label, fill=MUTED, font=font(17))
        draw.text((x, y + 31), value, fill=INK, font=font(21, bold=True))

    footer(
        draw,
        "Source: authenticated Databricks CLI metadata after the successful public-demo run; identifiers omitted.",
    )
    image.save(OUT / "databricks-governed-state.png", optimize=True)


def render_evaluation() -> None:
    image = Image.new("RGB", (1600, 900), WHITE)
    draw = ImageDraw.Draw(image)
    header(
        draw,
        "Live retrieval evaluation",
        "Same reviewed public eCFR gold set · calibrated Vector Search score floor 0.66",
    )

    labels = ["Question pass", "Citation recall", "Evidence recall", "Abstention"]
    baseline = [40, 70, 70, 100]
    exact_edges = [100, 100, 100, 100]
    baseline_counts = ["2/5", "7/10", "7/10", "2/2"]
    edge_counts = ["5/5", "10/10", "10/10", "2/2"]

    x0, x1 = 470, 1450
    bar_width = x1 - x0
    for tick in range(0, 101, 20):
        x = x0 + int(bar_width * tick / 100)
        draw.line((x, 230, x, 733), fill="#E9EDF1", width=2)
        draw.text((x - 16, 742), f"{tick}%", fill=MUTED, font=font(15))

    for idx, label in enumerate(labels):
        y = 252 + idx * 122
        draw.text((90, y + 30), label, fill=INK, font=font(22, bold=True))

        draw.rounded_rectangle((x0, y, x1, y + 35), radius=10, fill=BLUE_LIGHT)
        draw.rounded_rectangle(
            (x0, y, x0 + int(bar_width * baseline[idx] / 100), y + 35),
            radius=10,
            fill=BLUE,
        )
        draw.text((x0 + 12, y + 5), baseline_counts[idx], fill=WHITE, font=font(17, bold=True))

        draw.rounded_rectangle((x0, y + 48, x1, y + 83), radius=10, fill=GOLD_LIGHT)
        draw.rounded_rectangle(
            (x0, y + 48, x0 + int(bar_width * exact_edges[idx] / 100), y + 83),
            radius=10,
            fill=GOLD,
        )
        draw.text((x0 + 12, y + 53), edge_counts[idx], fill=WHITE, font=font(17, bold=True))

    draw.rounded_rectangle((90, 202, 315, 238), radius=10, fill=BLUE)
    draw.text((108, 207), "Vector + hierarchy", fill=WHITE, font=font(16, bold=True))
    draw.rounded_rectangle((90, 247, 384, 283), radius=10, fill=GOLD)
    draw.text((108, 252), "+ persisted exact CFR edges", fill=WHITE, font=font(16, bold=True))

    footer(
        draw,
        "Source: successful Databricks job output. Small reviewed set (5 in-scope, 2 out-of-scope); not a production claim.",
    )
    image.save(OUT / "databricks-live-evaluation.png", optimize=True)


def render_retrieval_trace() -> None:
    image = Image.new("RGB", (1600, 1000), WHITE)
    draw = ImageDraw.Draw(image)
    header(
        draw,
        "One-hop CFR retrieval trace",
        "Pinned 2026-07-31 public corpus · deterministic trace of the retrieval path deployed live",
    )

    rounded_panel(draw, (90, 205, 1510, 320))
    draw.text((122, 228), "REVIEWED QUESTION", fill=MUTED, font=font(17, bold=True))
    question = "Which definitions apply to Part 211, and where are they defined?"
    draw.text((122, 267), question, fill=INK, font=font(27, bold=True))

    cards = [
        (90, "1", "VECTOR HIT", "21 CFR 211.3", "The definitions set forth in § 210.3 of this chapter apply in this part."),
        (595, "2", "EXACT EDGE", "§ 211.3 → § 210.3", "The observed citation is normalized, resolved inside the pinned corpus, and traversed once."),
        (1100, "3", "SOURCE EVIDENCE", "21 CFR 210.3", "The following definitions apply to this part and to parts 211, 225, and 226."),
    ]
    for x, number, label, title, body in cards:
        rounded_panel(draw, (x, 365, x + 410, 675))
        draw.ellipse((x + 28, 393, x + 76, 441), fill=INK)
        draw.text((x + 45, 401), number, fill=WHITE, font=font(19, bold=True), anchor="ma")
        draw.text((x + 94, 399), label, fill=MUTED, font=font(17, bold=True))
        draw.text((x + 28, 468), title, fill=INK, font=font(25, bold=True))
        body_font = font(20)
        draw.multiline_text(
            (x + 28, 520),
            wrapped(draw, body, body_font, 350),
            fill=MUTED,
            font=body_font,
            spacing=10,
        )

    for start_x in (510, 1015):
        draw.line((start_x + 18, 520, start_x + 58, 520), fill=GOLD, width=5)
        draw.polygon(
            [(start_x + 58, 510), (start_x + 78, 520), (start_x + 58, 530)],
            fill=GOLD,
        )

    rounded_panel(draw, (90, 725, 1510, 885))
    draw.text((122, 753), "BASELINE", fill=BLUE, font=font(17, bold=True))
    draw.text((122, 790), "PARTIAL", fill=INK, font=font(26, bold=True))
    draw.text(
        (265, 794),
        "Retrieves the pointer in § 211.3, but the referenced § 210.3 evidence is absent.",
        fill=MUTED,
        font=font(20),
    )
    draw.line((122, 832, 1478, 832), fill=LINE, width=2)
    draw.text((122, 849), "+ EXACT CFR EDGE", fill=GOLD, font=font(17, bold=True))
    draw.text((350, 844), "PASS", fill=INK, font=font(26, bold=True))
    draw.text(
        (450, 850),
        "Attaches § 210.3 as separately citable source evidence; both required citations are present.",
        fill=MUTED,
        font=font(20),
    )

    footer(
        draw,
        "Source: reviewed gold record plus pinned official eCFR XML. One exact, in-corpus hop; no generated text is evidence.",
        y=925,
    )
    image.save(OUT / "ecfr-one-hop-retrieval-trace.png", optimize=True)


if __name__ == "__main__":
    render_governed_state()
    render_evaluation()
    render_retrieval_trace()
