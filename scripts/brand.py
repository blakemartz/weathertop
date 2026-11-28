"""The brand assets, from one set of proportions: the mountain mark and the name "Weathertop".

The lockup:
- The mark is Lucide "mountain" (ISC license) as drawn, at Lucide's own line weight (1.5 in its 24-unit box).
- Its second peak is at the cap height of the W and its flat base on the baseline (both by the line's outer
  edge); the summit rises above the cap line.
- The W's ink starts GAP x the cap height after the mark's ink.
- The name is Roboto Regular (SIL OFL 1.1), drawn as outlines so it looks the same everywhere.

The site header (ui/src/components/Logo.tsx) uses the same numbers in CSS on live text.

Writes:
  docs/images/logo.svg                                      the README's lockup, in a mid grey that reads in both of
                                                            GitHub's themes (a <picture> switch follows the OS theme,
                                                            not GitHub's, and can show the wrong one)
  docs/images/logo-light.svg, docs/images/logo-dark.svg    dark ink for light backgrounds, light ink for dark ones
  ui/public/favicon.svg                                     the mark alone
  ui/public/apple-touch-icon.png                            180 x 180, for iOS and link previews
  ui/public/og-image.png                                    1200 x 630, the link-preview image

Run from the repository root (the font is downloaded to .run/brand/; Playwright's Chromium renders the PNGs,
CHROME=<path> to use another):
  uv run --no-project --with fonttools --with uharfbuzz --with playwright python scripts/brand.py
"""

from __future__ import annotations

import os
import pathlib
import urllib.request

MARK_STROKE = 1.5  # Lucide units, Lucide's own weight
CAP_PEAK_Y = 6  # the second peak, in Lucide units: its outer edge is on the cap line
GAP = 0.36  # x cap height
INK_LIGHT, INK_DARK, MUTED = "#1f2328", "#e6edf3", "#59636e"
INK_MID = "#6e7781"  # 4.5:1 on white, 4.2:1 on GitHub's dark background
TAGLINE = "Current and past list prices of AI providers, and the cost of usage."
FONT_URL = "https://github.com/google/fonts/raw/main/ofl/roboto/Roboto%5Bwdth,wght%5D.ttf"
MARK_PATH = "m8 3 4 8 5-5 5 15H2L8 3z"  # in Lucide's 24-unit box: x 2..22, y 3..21

ROOT = pathlib.Path(__file__).resolve().parent.parent
WORK = ROOT / ".run" / "brand"


def mark_geometry(s: float = MARK_STROKE) -> tuple[float, tuple[float, float, float, float]]:
    """The mark's stroke width and its stroked bounds (x, y, w, h) in Lucide units."""
    return s, (2 - s / 2, 3 - s / 2, 20 + s, 18 + s)


def cap_span(s: float = MARK_STROKE) -> float:
    """Lucide units from the cap line (the second peak's outer edge) to the baseline (the base's outer edge)."""
    return (21 + s / 2) - (CAP_PEAK_Y - s / 2)


def mark_svg(ink: str, size: float | None = None, extra: str = "") -> str:
    s, (x, y, w, h) = mark_geometry()
    side = max(w, h)  # a square box, the mark centred
    vb = f"{x - (side - w) / 2:.4f} {y - (side - h) / 2:.4f} {side:.4f} {side:.4f}"
    dims = f' width="{size}" height="{size}"' if size else ""
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{vb}"{dims} fill="none" stroke="{ink}" '
            f'stroke-width="{s:.4f}" stroke-linecap="round" stroke-linejoin="round">{extra}'
            f'<path d="{MARK_PATH}"/></svg>')


def font_files() -> tuple[pathlib.Path, pathlib.Path]:
    from fontTools.ttLib import TTFont
    from fontTools.varLib.instancer import instantiateVariableFont

    WORK.mkdir(parents=True, exist_ok=True)
    var = WORK / "Roboto-var.ttf"
    if not var.exists():
        urllib.request.urlretrieve(FONT_URL, var)
    regular = WORK / "Roboto-400.ttf"
    if not regular.exists():
        instantiateVariableFont(TTFont(var), {"wght": 400, "wdth": 100}).save(regular)
    return var, regular


def lockup(font: pathlib.Path, ink: str) -> tuple[str, float, float]:
    """The lockup's SVG content in font units, with its width and height (cap height plus the p's descender)."""
    import uharfbuzz as hb
    from fontTools.pens.boundsPen import BoundsPen
    from fontTools.pens.svgPathPen import SVGPathPen
    from fontTools.pens.transformPen import TransformPen
    from fontTools.ttLib import TTFont

    tt = TTFont(font)
    cap = tt["OS/2"].sCapHeight
    gs, order = tt.getGlyphSet(), tt.getGlyphOrder()
    face = hb.Face(hb.Blob.from_file_path(str(font)))
    buf = hb.Buffer()
    buf.add_str("Weathertop")
    buf.guess_segment_properties()
    hb.shape(hb.Font(face), buf, {"kern": True})

    pen, x, lsb, right, bottom = SVGPathPen(gs), 0, None, 0.0, 0.0
    for info, pos in zip(buf.glyph_infos, buf.glyph_positions, strict=True):
        name = order[info.codepoint]
        bounds = BoundsPen(gs)
        gs[name].draw(bounds)
        if bounds.bounds:
            lsb = bounds.bounds[0] if lsb is None else lsb
            right = max(right, x + pos.x_offset + bounds.bounds[2])
            bottom = min(bottom, bounds.bounds[1] + pos.y_offset)
        gs[name].draw(TransformPen(pen, (1, 0, 0, -1, x + pos.x_offset, cap - pos.y_offset)))
        x += pos.x_advance

    s, (mx, my, mw, mh) = mark_geometry()
    k = cap / cap_span()
    over = (CAP_PEAK_Y - s / 2 - my) * k  # how far the summit rises above the cap line
    shift = mw * k + GAP * cap - lsb
    margin = 0.04 * cap  # clear space, so curves at the edge keep their anti-aliasing
    body = (f'<g transform="translate({margin:.2f} {over + margin:.2f})">'
            f'<g transform="scale({k:.5f}) translate({-mx:.4f} {-(CAP_PEAK_Y - s / 2):.4f})" fill="none" '
            f'stroke="{ink}" stroke-width="{s:.4f}" stroke-linecap="round" stroke-linejoin="round">'
            f'<path d="{MARK_PATH}"/></g>'
            f'<path transform="translate({shift:.2f} 0)" fill="{ink}" d="{pen.getCommands()}"/></g>')
    return body, shift + right + 2 * margin, over + cap - bottom + 2 * margin


def logo_file(font: pathlib.Path, ink: str, theme: str, height: int = 56) -> str:
    body, w, h = lockup(font, ink)
    width = round(height * w / h)  # height: the whole lockup, descender included
    return (f'<!-- Weathertop, {theme}: scripts/brand.py. Lucide "mountain" (ISC); the name in '
            f'Roboto Regular outlines (SIL OFL 1.1). -->\n'
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {w:.0f} {h:.0f}" '
            f'role="img" aria-label="Weathertop">{body}</svg>\n')


def render_png(html: str, out: pathlib.Path, width: int, height: int) -> None:
    from playwright.sync_api import sync_playwright

    page_file = WORK / f"{out.stem}.html"
    page_file.write_text(html)
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=os.environ.get("CHROME") or None)
        page = browser.new_page(viewport={"width": width, "height": height})
        page.goto(page_file.as_uri())
        page.wait_for_timeout(300)
        page.screenshot(path=str(out), omit_background=False)
        browser.close()


def main() -> None:
    var, regular = font_files()
    (ROOT / "docs/images/logo.svg").write_text(logo_file(regular, INK_MID, "for either background"))
    (ROOT / "docs/images/logo-light.svg").write_text(logo_file(regular, INK_LIGHT, "for light backgrounds"))
    (ROOT / "docs/images/logo-dark.svg").write_text(logo_file(regular, INK_DARK, "for dark backgrounds"))

    dark_css = "<style>@media (prefers-color-scheme: dark) { svg { stroke: #fff; } }</style>"
    (ROOT / "ui/public/favicon.svg").write_text(
        '<!-- The Weathertop mark (scripts/brand.py): Lucide "mountain" (ISC), black, white on a dark theme. -->\n'
        + mark_svg("#000", extra=dark_css) + "\n")

    s, (_, _, mw, mh) = mark_geometry()
    icon_h = 180 * 0.56
    render_png(f'<body style="margin:0;width:180px;height:180px;display:grid;place-items:center;background:#fff">'
               f'{mark_svg(INK_LIGHT, size=icon_h)}</body>', ROOT / "ui/public/apple-touch-icon.png", 180, 180)

    body, w, h = lockup(regular, INK_LIGHT)
    from fontTools.ttLib import TTFont
    cap_units = TTFont(regular)["OS/2"].sCapHeight
    lock_h = 96  # px: the cap height on the card
    render_png(
        f'<style>@font-face {{ font-family: Roboto; src: url("{var.as_uri()}"); }}</style>'
        f'<body style="margin:0;width:1200px;height:630px;background:#fff;display:grid;place-content:center;'
        f'justify-items:center;gap:44px;font-family:Roboto">'
        f'<svg height="{lock_h * h / cap_units:.1f}" viewBox="0 0 {w:.0f} {h:.0f}">{body}</svg>'
        f'<p style="margin:0;max-width:980px;text-align:center;font-size:36px;line-height:1.35;'
        f'text-wrap:balance;color:{MUTED}">'
        f'{TAGLINE}</p></body>',
        ROOT / "ui/public/og-image.png", 1200, 630)

    print(f"mark: stroke {s} in a {mw} x {mh} box (viewBox {2 - s / 2} {3 - s / 2} {mw} {mh})")
    print(f"header: mark height {mh / cap_span():.4f} x cap height, width {mw / cap_span():.4f} x cap height, "
          f"base on the baseline, gap {GAP} x cap height")


if __name__ == "__main__":
    main()
