"""Deterministic generator for unified HaloHazard ("BUILT ON ROTORHAZARD") brand assets.

Produces:
- Vector SVGs (using authentic Barlow glyph outlines from bundled WOFF fonts so zero external
  fonts are needed in <img>, GitHub README, or WebView2 splash):
  - src/server/static/image/HaloHazard Icon.svg
  - src/server/static/image/HaloHazard Icon-White.svg
  - src/server/static/image/HaloHazard Icon-Black.svg
  - src/server/static/image/HaloHazard Logo.svg
  - src/server/static/image/RotorHazard Icon.svg (unified alias)
  - src/server/static/image/RotorHazard Icon-White.svg
  - src/server/static/image/RotorHazard Icon-Black.svg
  - src/server/static/image/RotorHazard Logo.svg (unified alias)
  - src/server/static/image/safari-pinned-tab.svg
- Inline JS SVG bundle:
  - src/server/static/svgasset.js (updates svg_asset.logo & adds svg_asset.icon)
- Supersampled 4x Lanczos raster icons:
  - src/desktop/halohazard.ico (16, 24, 32, 48, 64, 128, 256)
  - src/server/static/image/favicon.ico (16, 32, 48)
  - src/server/static/image/favicon-16x16.png, favicon-32x32.png
  - src/server/static/image/apple-touch-icon.png (180x180)
  - src/server/static/image/android-chrome-192x192.png, android-chrome-512x512.png
  - src/server/static/image/mstile-70x70.png, mstile-144x144.png, mstile-150x150.png,
    mstile-310x150.png, mstile-310x310.png
"""

from __future__ import annotations

import math
from pathlib import Path
from PIL import Image, ImageDraw
from fontTools.ttLib import TTFont
from fontTools.pens.svgPathPen import SVGPathPen
from fontTools.pens.transformPen import TransformPen

ROOT = Path(__file__).resolve().parents[1]
FONTS_DIR = ROOT / "src" / "server" / "static" / "fonts"
IMG_DIR = ROOT / "src" / "server" / "static" / "image"
SVGASSET_JS = ROOT / "src" / "server" / "static" / "svgasset.js"
DESKTOP_ICO = ROOT / "src" / "desktop" / "halohazard.ico"
DESKTOP_BRAND_H = ROOT / "src" / "desktop" / "brand_svg.h"

# Canonical HaloHazard Brand Palette
NAVY_TOP = "#142038"
NAVY_BOT = "#0a101d"
BADGE_BORDER = "#24385b"
INNER_RING = "#1d304f"
HALO_CYAN_HI = "#00e1ff"
HALO_CYAN_LO = "#0099db"
HALO_CYAN_TEXT = "#00b8ec"
GATE_ORANGE_HI = "#ff9838"
GATE_ORANGE_LO = "#ff6719"
SPIKE_WHITE = "#ffffff"


def text_to_svg_path(
    font: TTFont,
    text: str,
    x0: float,
    baseline_y: float,
    font_size: float,
    tracking: float = 0.0,
) -> tuple[str, float]:
    """Convert text string into an exact SVG <path d='...'> using bundled Barlow font."""
    glyph_set = font.getGlyphSet()
    cmap = font.getBestCmap()
    hmtx = font["hmtx"].metrics
    upm = float(font["head"].unitsPerEm)
    scale = font_size / upm

    kern_pairs: dict[tuple[str, str], float] = {}
    if "kern" in font:
        for table in font["kern"].kernTables:
            if hasattr(table, "kernTable"):
                kern_pairs.update(table.kernTable)

    pen = SVGPathPen(glyph_set)
    cursor_x = x0
    prev_glyph: str | None = None

    for ch in text:
        gname = cmap.get(ord(ch))
        if not gname:
            continue
        if prev_glyph is not None and (prev_glyph, gname) in kern_pairs:
            cursor_x += kern_pairs[(prev_glyph, gname)] * scale

        # Font Y is up, SVG Y is down -> scale Y by -scale and translate to (cursor_x, baseline_y)
        tpen = TransformPen(pen, (scale, 0.0, 0.0, -scale, cursor_x, baseline_y))
        glyph_set[gname].draw(tpen)

        adv_width, _ = hmtx.get(gname, (upm * 0.5, 0))
        cursor_x += adv_width * scale + tracking
        prev_glyph = gname

    return pen.getCommands(), cursor_x - x0


def arc_svg_path(cx: float, cy: float, r: float, deg_start: float, deg_end: float, sweep_cw: bool = True) -> str:
    """Build an SVG circular arc path (angles in degrees, 0=right, 90=down)."""
    a0 = math.radians(deg_start)
    a1 = math.radians(deg_end)
    x0, y0 = cx + r * math.cos(a0), cy + r * math.sin(a0)
    x1, y1 = cx + r * math.cos(a1), cy + r * math.sin(a1)
    delta = (deg_end - deg_start) % 360.0 if sweep_cw else (deg_start - deg_end) % 360.0
    large_arc = 1 if delta > 180.0 else 0
    sweep = 1 if sweep_cw else 0
    return f"M{x0:.2f} {y0:.2f}A{r:.2f} {r:.2f} 0 {large_arc} {sweep} {x1:.2f} {y1:.2f}"


def build_emblem_inner_svg(prefix: str = "hh", offset_x: float = 0.0, offset_y: float = 0.0) -> tuple[str, str]:
    """Return (defs_svg, shapes_svg) for the 64x64 HaloHazard emblem."""
    cx, cy = 32.0 + offset_x, 32.0 + offset_y
    bx, by = 2.0 + offset_x, 2.0 + offset_y

    top_arc = arc_svg_path(cx, cy, 21.2, 152.0, 28.0, sweep_cw=True)     # 236 deg upper RF halo
    bot_arc = arc_svg_path(cx, cy, 21.2, 46.0, 134.0, sweep_cw=True)     # 88 deg lower gate cradle

    # Gate-pass RSSI spike polyline
    pts = [
        (13.5, 37.5),
        (21.8, 37.5),
        (25.8, 33.5),
        (32.0, 16.0),
        (38.2, 33.5),
        (42.2, 37.5),
        (50.5, 37.5),
    ]
    spike_d = "M" + "L".join(f"{px + offset_x:.2f} {py + offset_y:.2f}" for px, py in pts)

    defs = (
        f'<linearGradient id="{prefix}-bg" x1="0" y1="0" x2="0" y2="1">'
        f'<stop offset="0" stop-color="{NAVY_TOP}"/><stop offset="1" stop-color="{NAVY_BOT}"/>'
        f"</linearGradient>"
        f'<linearGradient id="{prefix}-cyan" x1="0" y1="0" x2="1" y2="1">'
        f'<stop offset="0" stop-color="{HALO_CYAN_HI}"/><stop offset="1" stop-color="{HALO_CYAN_LO}"/>'
        f"</linearGradient>"
        f'<linearGradient id="{prefix}-orange" x1="0" y1="0" x2="1" y2="0">'
        f'<stop offset="0" stop-color="{GATE_ORANGE_HI}"/><stop offset="1" stop-color="{GATE_ORANGE_LO}"/>'
        f"</linearGradient>"
    )

    shapes = (
        f'<rect x="{bx:.1f}" y="{by:.1f}" width="60" height="60" rx="14" '
        f'fill="url(#{prefix}-bg)" stroke="{BADGE_BORDER}" stroke-width="1.6"/>'
        f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="14.6" fill="none" stroke="{INNER_RING}" stroke-width="1.3"/>'
        f'<path d="{top_arc}" fill="none" stroke="url(#{prefix}-cyan)" stroke-width="4.4" stroke-linecap="round"/>'
        f'<path d="{bot_arc}" fill="none" stroke="url(#{prefix}-orange)" stroke-width="4.4" stroke-linecap="round"/>'
        f'<path d="{spike_d}" fill="none" stroke="{SPIKE_WHITE}" stroke-width="3.2" '
        f'stroke-linecap="round" stroke-linejoin="round"/>'
        f'<circle cx="{32.0 + offset_x:.1f}" cy="{16.0 + offset_y:.1f}" r="2.6" fill="{GATE_ORANGE_HI}"/>'
    )
    return defs, shapes


def build_icon_svg() -> str:
    defs, shapes = build_emblem_inner_svg(prefix="hhi")
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">'
        f"<defs>{defs}</defs>{shapes}</svg>\n"
    )


def build_monochrome_icon_svg(fill_color: str) -> str:
    """Monochrome silhouette version for Safari pinned tab & Icon-Black/Icon-White."""
    top_arc = arc_svg_path(32.0, 32.0, 22.5, 152.0, 28.0, sweep_cw=True)
    bot_arc = arc_svg_path(32.0, 32.0, 22.5, 46.0, 134.0, sweep_cw=True)
    pts = [(13.5, 37.5), (21.8, 37.5), (25.8, 33.5), (32.0, 16.0), (38.2, 33.5), (42.2, 37.5), (50.5, 37.5)]
    spike_d = "M" + "L".join(f"{px:.2f} {py:.2f}" for px, py in pts)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">'
        f'<path d="{top_arc}" fill="none" stroke="{fill_color}" stroke-width="5.2" stroke-linecap="round"/>'
        f'<path d="{bot_arc}" fill="none" stroke="{fill_color}" stroke-width="5.2" stroke-linecap="round"/>'
        f'<path d="{spike_d}" fill="none" stroke="{fill_color}" stroke-width="4.0" '
        f'stroke-linecap="round" stroke-linejoin="round"/>'
        f'<circle cx="32" cy="16" r="3.2" fill="{fill_color}"/>'
        f"</svg>\n"
    )


def build_logo_svg(font_bold: TTFont, inline_mode: bool) -> str:
    """Build horizontal 'HaloHazard — BUILT ON ROTORHAZARD' lockup SVG.

    - inline_mode=True: uses currentColor for 'Hazard' & subtitle so inline HTML (.rh-logo)
      inherits exact light/dark theme text color seamlessly.
    - inline_mode=False: embeds a tiny prefers-color-scheme media query inside the standalone
      .svg file so <img> and GitHub README render dark text on light backgrounds and light text
      on dark backgrounds automatically!
    """
    defs, emblem_shapes = build_emblem_inner_svg(prefix="hhl", offset_x=0.0, offset_y=2.0)

    x_text = 76.0
    halo_d, halo_w = text_to_svg_path(font_bold, "Halo", x_text, 40.5, font_size=39.0, tracking=0.4)
    hazard_d, hazard_w = text_to_svg_path(
        font_bold, "Hazard", x_text + halo_w + 1.0, 40.5, font_size=39.0, tracking=0.4
    )

    # Small orange hazard triangle badge + "BUILT ON ROTORHAZARD" subtitle
    tri_x = x_text + 1.0
    tri_d = f"M{tri_x + 5.0:.2f} 49.2L{tri_x + 10.0:.2f} 57.8L{tri_x:.2f} 57.8Z"
    sub_d, sub_w = text_to_svg_path(
        font_bold, "BUILT ON ROTORHAZARD", tri_x + 14.5, 57.8, font_size=11.2, tracking=1.35
    )

    total_w = math.ceil(max(x_text + halo_w + 1.0 + hazard_w, tri_x + 14.5 + sub_w) + 6.0)
    total_h = 68

    if inline_mode:
        word_fill = 'fill="currentColor"'
        sub_fill = 'fill="currentColor" opacity=".78"'
        style_tag = ""
    else:
        style_tag = (
            "<style>"
            ".hh-fg{fill:#0f172a}.hh-sub{fill:#334155}"
            "@media(prefers-color-scheme:dark){.hh-fg{fill:#f1f5f9}.hh-sub{fill:#94a3b8}}"
            "</style>"
        )
        word_fill = 'class="hh-fg"'
        sub_fill = 'class="hh-sub"'

    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {total_w} {total_h}">'
        f"<defs>{defs}</defs>{style_tag}"
        f"{emblem_shapes}"
        f'<path d="{halo_d}" fill="{HALO_CYAN_TEXT}" fill-rule="evenodd"/>'
        f'<path d="{hazard_d}" {word_fill} fill-rule="evenodd"/>'
        f'<path d="{tri_d}" fill="{GATE_ORANGE_LO}"/>'
        f'<path d="{sub_d}" {sub_fill} fill-rule="evenodd"/>'
        f"</svg>"
    )


def lerp_rgb(c0: tuple[int, int, int], c1: tuple[int, int, int], t: float) -> tuple[int, int, int]:
    return (
        int(round(c0[0] + (c1[0] - c0[0]) * t)),
        int(round(c0[1] + (c1[1] - c0[1]) * t)),
        int(round(c0[2] + (c1[2] - c0[2]) * t)),
    )


def render_emblem_rgba(size: int, canvas_size: tuple[int, int] | None = None, pad_ratio: float = 0.03) -> Image.Image:
    """Render the exact HaloHazard emblem at 4x supersampled resolution with Lanczos downsampling."""
    cw, ch = canvas_size if canvas_size else (size, size)
    ss = 4
    W, H = cw * ss, ch * ss
    S = size * ss
    ox = (W - S) // 2
    oy = (H - S) // 2

    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # Scale factor from 64x64 SVG coordinate space into SxS pixels (with optional subtle padding)
    inset = S * pad_ratio
    u = (S - 2 * inset) / 64.0
    x_off = ox + inset
    y_off = oy + inset

    def sx(x: float) -> float:
        return x_off + x * u

    def sy(y: float) -> float:
        return y_off + y * u

    # 1. Rounded squircle badge with vertical navy gradient
    bg_mask = Image.new("L", (W, H), 0)
    m_draw = ImageDraw.Draw(bg_mask)
    m_draw.rounded_rectangle(
        [sx(2.0), sy(2.0), sx(62.0), sy(62.0)],
        radius=14.0 * u,
        fill=255,
    )
    grad = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    g_draw = ImageDraw.Draw(grad)
    y_top, y_bot = int(sy(2.0)), max(int(sy(62.0)), int(sy(2.0)) + 1)
    for y in range(y_top, y_bot + 1):
        t = (y - y_top) / max(1, y_bot - y_top)
        rgb = lerp_rgb((20, 32, 56), (10, 16, 29), t)
        g_draw.line([(int(sx(2.0)), y), (int(sx(62.0)), y)], fill=(*rgb, 255))
    img.paste(grad, (0, 0), bg_mask)

    # Subtle badge border
    draw.rounded_rectangle(
        [sx(2.0), sy(2.0), sx(62.0), sy(62.0)],
        radius=14.0 * u,
        outline=(36, 56, 91, 255),
        width=max(1, int(round(1.6 * u))),
    )

    # 2. Inner telemetry ring
    r_in = 14.6 * u
    draw.ellipse(
        [sx(32.0) - r_in, sy(32.0) - r_in, sx(32.0) + r_in, sy(32.0) + r_in],
        outline=(29, 48, 79, 255),
        width=max(1, int(round(1.3 * u))),
    )

    # Helper to draw smooth round-capped circular arcs via dense disks (far cleaner than PIL arc)
    def draw_round_arc(
        deg_a: float,
        deg_b: float,
        radius_u: float,
        width_u: float,
        c_start: tuple[int, int, int],
        c_end: tuple[int, int, int],
    ) -> None:
        span = (deg_b - deg_a) % 360.0
        steps = max(96, int(span * 2.5))
        rad_px = radius_u * u
        half_w = (width_u * u) * 0.5
        for i in range(steps + 1):
            t = i / steps
            ang = math.radians(deg_a + span * t)
            px = sx(32.0) + rad_px * math.cos(ang)
            py = sy(32.0) + rad_px * math.sin(ang)
            col = (*lerp_rgb(c_start, c_end, t), 255)
            draw.ellipse([px - half_w, py - half_w, px + half_w, py + half_w], fill=col)

    # 3. Outer Cyan RF Halo Arc (152 -> 28 deg CW) & Lower Gate Orange Arc (46 -> 134 deg CW)
    draw_round_arc(152.0, 28.0, 21.2, 4.5, (0, 225, 255), (0, 153, 219))
    draw_round_arc(46.0, 134.0, 21.2, 4.5, (255, 103, 25), (255, 152, 56))

    # 4. Center Gate-Pass RSSI Spike Polyline with round caps/joins
    pts = [
        (13.5, 37.5),
        (21.8, 37.5),
        (25.8, 33.5),
        (32.0, 16.0),
        (38.2, 33.5),
        (42.2, 37.5),
        (50.5, 37.5),
    ]
    sw = 3.3 * u
    half_sw = sw * 0.5
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        p0 = (sx(x0), sy(y0))
        p1 = (sx(x1), sy(y1))
        dist = math.hypot(p1[0] - p0[0], p1[1] - p0[1])
        n = max(16, int(dist * 1.5))
        for k in range(n + 1):
            tk = k / n
            qx = p0[0] + (p1[0] - p0[0]) * tk
            qy = p0[1] + (p1[1] - p0[1]) * tk
            draw.ellipse([qx - half_sw, qy - half_sw, qx + half_sw, qy + half_sw], fill=(255, 255, 255, 255))

    # 5. Apex indicator dot
    dot_r = 2.7 * u
    ax, ay = sx(32.0), sy(16.0)
    draw.ellipse([ax - dot_r, ay - dot_r, ax + dot_r, ay + dot_r], fill=(255, 152, 56, 255))

    return img.resize((cw, ch), Image.Resampling.LANCZOS)


def update_svgasset_js(inline_logo_svg: str, inline_icon_svg: str) -> None:
    lines = SVGASSET_JS.read_text(encoding="utf-8").splitlines()
    out_lines: list[str] = []
    replaced_logo = False
    for line in lines:
        if line.lstrip().startswith("logo:"):
            out_lines.append(f"\tlogo: '{inline_logo_svg}',")
            out_lines.append(f"\ticon: '{inline_icon_svg.strip()}',")
            replaced_logo = True
        elif line.lstrip().startswith("icon:"):
            continue
        else:
            out_lines.append(line)
    if not replaced_logo:
        raise RuntimeError("Could not locate 'logo:' entry in svgasset.js")
    SVGASSET_JS.write_text("\n".join(out_lines) + "\n", encoding="utf-8")


def main() -> None:
    font_bold = TTFont(str(FONTS_DIR / "BarlowRH-Bold.woff"))

    icon_svg = build_icon_svg()
    icon_white_svg = build_monochrome_icon_svg("#ffffff")
    icon_black_svg = build_monochrome_icon_svg("#0f172a")
    logo_standalone_svg = build_logo_svg(font_bold, inline_mode=False) + "\n"
    logo_inline_svg = build_logo_svg(font_bold, inline_mode=True)

    # Write canonical HaloHazard SVGs + unified aliases at RotorHazard paths
    (IMG_DIR / "HaloHazard Icon.svg").write_text(icon_svg, encoding="utf-8")
    (IMG_DIR / "HaloHazard Icon-White.svg").write_text(icon_white_svg, encoding="utf-8")
    (IMG_DIR / "HaloHazard Icon-Black.svg").write_text(icon_black_svg, encoding="utf-8")
    (IMG_DIR / "HaloHazard Logo.svg").write_text(logo_standalone_svg, encoding="utf-8")

    (IMG_DIR / "RotorHazard Icon.svg").write_text(icon_svg, encoding="utf-8")
    (IMG_DIR / "RotorHazard Icon-White.svg").write_text(icon_white_svg, encoding="utf-8")
    (IMG_DIR / "RotorHazard Icon-Black.svg").write_text(icon_black_svg, encoding="utf-8")
    (IMG_DIR / "RotorHazard Logo.svg").write_text(logo_standalone_svg, encoding="utf-8")
    (IMG_DIR / "safari-pinned-tab.svg").write_text(icon_black_svg, encoding="utf-8")

    # Update inline svgasset.js & native C++ desktop splash header
    update_svgasset_js(logo_inline_svg, icon_svg)
    DESKTOP_BRAND_H.write_text(
        '// Auto-generated by tools/generate_brand_assets.py — do not edit manually.\n'
        '#pragma once\n\n'
        f'inline constexpr const char *kHaloHazardLogoSvg = R"SVG({logo_inline_svg})SVG";\n',
        encoding="utf-8",
    )

    # Generate PNG favicons, PWA icons, and Windows tile icons
    png_specs = [
        ("favicon-16x16.png", 16, None, 0.0),
        ("favicon-32x32.png", 32, None, 0.0),
        ("apple-touch-icon.png", 180, None, 0.04),
        ("android-chrome-192x192.png", 192, None, 0.03),
        ("android-chrome-512x512.png", 512, None, 0.03),
        ("mstile-70x70.png", 70, None, 0.06),
        ("mstile-144x144.png", 144, None, 0.06),
        ("mstile-150x150.png", 150, None, 0.06),
        ("mstile-310x150.png", 126, (310, 150), 0.04),
        ("mstile-310x310.png", 260, (310, 310), 0.04),
    ]
    for fname, sz, canvas, pad in png_specs:
        im = render_emblem_rgba(sz, canvas_size=canvas, pad_ratio=pad)
        im.save(IMG_DIR / fname, format="PNG")

    # Generate multi-resolution Windows .ico files (desktop exe & web favicon.ico)
    ico_sizes_desktop = [16, 24, 32, 48, 64, 128, 256]
    frames_desktop = [render_emblem_rgba(s, pad_ratio=0.0 if s <= 32 else 0.02) for s in ico_sizes_desktop]
    frames_desktop[-1].save(
        DESKTOP_ICO,
        format="ICO",
        sizes=[(s, s) for s in ico_sizes_desktop],
        append_images=frames_desktop[:-1],
    )

    ico_sizes_web = [16, 32, 48]
    frames_web = [render_emblem_rgba(s, pad_ratio=0.0) for s in ico_sizes_web]
    frames_web[-1].save(
        IMG_DIR / "favicon.ico",
        format="ICO",
        sizes=[(s, s) for s in ico_sizes_web],
        append_images=frames_web[:-1],
    )

    print("Generated all HaloHazard SVGs, svgasset.js, PNG icons, and ICO bundles successfully.")


if __name__ == "__main__":
    main()
