"""Animated vector clip generator for Parsa (stdlib only, CPU friendly, no model files).

Builds a looping animated SVG scene (CSS + SMIL animations) from the same vector
art engine as the image studio: drifting clouds, flying birds, rain/snow, twinkling
stars, waves, shooting stars, fireflies, moving light trails...  It is an animated
illustration, NOT a neural/AI video generator (no diffusion model, no real footage).
"""
from __future__ import annotations

import hashlib
import math
import random

from . import creative
from .creative import CreativeError, _esc, _has, _lighten, _darken, _mix, _norm, _seed_for


def _parse_opts(options: dict) -> dict:
    o = dict(options or {})
    size = o.get("size")
    if not size:
        o["size"] = "landscape"
    elif isinstance(size, str) and size == "square":
        pass
    return o


def _duration(options: dict) -> float:
    try:
        d = float((options or {}).get("duration", 10))
    except Exception:
        d = 10.0
    return max(4.0, min(20.0, d))


def _animated_stars(rng, W, H, n, color, ymax=None, big=6.0, tmin=1.8, tmax=4.2):
    ymax = ymax or H
    out = [f'<g fill="{color}">']
    for _ in range(n):
        x = rng.uniform(0, W)
        y = rng.uniform(0, ymax)
        r = rng.choice([0.7, 0.95, 1.2, 1.6, 2.0, 2.5]) * (big / 6.0)
        op = rng.uniform(0.55, 0.95)
        dur = rng.uniform(tmin, tmax)
        begin = -rng.uniform(0, dur)
        out.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{r:.2f}" opacity="{op:.2f}">'
                   f'<animate attributeName="opacity" values="{op:.2f};0.12;{op:.2f}" dur="{dur:.2f}s" '
                   f'begin="{begin:.2f}s" repeatCount="indefinite"/></circle>')
    out.append('</g>')
    return "".join(out)


def _drift_clouds(rng, W, H, P, count, T, ymax=0.36, op=0.8):
    out = []
    for _ in range(count):
        y = H * rng.uniform(0.06, ymax)
        s = W * rng.uniform(0.05, 0.095)
        dur = T * rng.uniform(0.75, 1.35) * rng.uniform(1.4, 2.4)
        begin = -rng.uniform(0, dur)
        x0, x1 = -W * 0.22, W + W * 0.22
        out.append(f'<g opacity="{rng.uniform(op * 0.5, op):.2f}">'
                   f'<g>{creative._cloud_svg(0, y, s, P["cloud"], 1.0)}'
                   f'<animateTransform attributeName="transform" type="translate" from="{x0:.1f} 0" to="{x1:.1f} 0" '
                   f'dur="{dur:.1f}s" begin="{begin:.1f}s" repeatCount="indefinite"/></g></g>')
    return "".join(out)


def _flying_birds(rng, W, H, color, count, T, ymin=0.14, ymax=0.42, size=None):
    out = []
    base = size or max(15.0, W * 0.022)
    for i in range(count):
        s = base * rng.uniform(0.7, 1.25)
        y = H * rng.uniform(ymin, ymax)
        dur = T * rng.uniform(0.55, 0.95) * (1.0 + i * 0.18)
        begin = -rng.uniform(0, dur)
        y2 = y + H * rng.uniform(-0.07, 0.07)
        left_to_right = i % 2 == 0
        xa, xb = (-W * 0.12, W * 1.12) if left_to_right else (W * 1.12, -W * 0.12)
        up = (f"M {-s:.1f} 0 Q {-s * 0.5:.1f} {-s * 0.72:.1f} 0 {-s * 0.08:.1f} "
              f"Q {s * 0.5:.1f} {-s * 0.72:.1f} {s:.1f} 0")
        down = (f"M {-s:.1f} 0 Q {-s * 0.5:.1f} {s * 0.38:.1f} 0 {-s * 0.02:.1f} "
                f"Q {s * 0.5:.1f} {s * 0.38:.1f} {s:.1f} 0")
        flap = rng.uniform(0.32, 0.48)
        mir = "" if left_to_right else f' transform="scale(-1,1)"'
        out.append(f'<g opacity="0.9"><g>'
                   f'<animateTransform attributeName="transform" type="translate" '
                   f'values="{xa:.1f} {y:.1f};{xb:.1f} {y2:.1f}" dur="{dur:.1f}s" begin="{begin:.1f}s" repeatCount="indefinite"/>'
                   f'<g{mir}><path d="{up}" fill="none" stroke="{color}" stroke-width="{max(2.0, s * 0.16):.1f}" '
                   f'stroke-linecap="round" stroke-linejoin="round">'
                   f'<animate attributeName="d" values="{up};{down};{up}" dur="{flap:.2f}s" repeatCount="indefinite"/>'
                   f'</path></g></g></g>')
    return "".join(out)


def _rain_anim(rng, W, H, color, count, speed=780.0, opacity=0.5):
    span = H * 2
    lines = []
    for _ in range(count):
        x = rng.uniform(-W * 0.1, W * 1.1)
        y = rng.uniform(0, span)
        ln = rng.uniform(20, 42)
        sl = 0.26
        op = rng.uniform(opacity * 0.45, opacity)
        sw = rng.uniform(1.0, 2.0)
        lines.append(f'<line x1="{x:.1f}" y1="{y - span:.1f}" x2="{x + ln * sl:.1f}" y2="{y - span + ln:.1f}" '
                     f'stroke-width="{sw:.2f}" opacity="{op:.2f}"/>')
    dur = span / speed
    return (f'<g stroke="{color}" stroke-linecap="round">'
            f'<g><animateTransform attributeName="transform" type="translate" from="0 0" to="0 {H:.1f}" '
            f'dur="{dur:.2f}s" repeatCount="indefinite"/>{"".join(lines)}</g></g>')


def _snow_anim(rng, W, H, color, count, speed=95.0, opacity=0.9):
    span = H * 2
    flakes = []
    for _ in range(count):
        x = rng.uniform(-W * 0.05, W * 1.05)
        y = rng.uniform(0, span)
        r = rng.uniform(1.2, 4.2)
        op = rng.uniform(opacity * 0.4, opacity)
        flakes.append(f'<circle cx="{x:.1f}" cy="{y - span:.1f}" r="{r:.2f}" opacity="{op:.2f}"/>')
    dur = span / speed
    drift = rng.uniform(18, 40)
    sway = rng.uniform(2.6, 4.6)
    return (f'<g fill="{color}">'
            f'<g><animateTransform attributeName="transform" type="translate" from="0 0" to="0 {H:.1f}" '
            f'dur="{dur:.1f}s" repeatCount="indefinite"/>'
            f'<g><animateTransform attributeName="transform" type="translate" values="{-drift:.1f} 0;{drift:.1f} 0;{-drift:.1f} 0" '
            f'dur="{sway:.1f}s" repeatCount="indefinite" additive="sum"/>{"".join(flakes)}</g></g></g>')


def _wave_band(y, amp, wavelength, color, opacity, phase=0.0, bottom=None, W=1280, dur=9.0, reverse=False):
    """A seamless horizontally-looping wave band that fills down to the bottom."""
    bottom = bottom if bottom is not None else y + 400
    wl = wavelength
    n = int(math.ceil((W * 2 + wl) / wl)) + 1
    pts = []
    half = wl / 2.0
    for i in range(n * 2 + 1):
        x = -wl + (wl / 2.0) * i
        yy = y + (amp if i % 2 == 0 else -amp) * (1.0 if phase == 0 else 0.9)
        pts.append((x, yy))
    d = f"M {pts[0][0]:.1f} {pts[0][1]:.1f}"
    for i in range(1, len(pts)):
        px, py = pts[i - 1]
        cx, cy = pts[i]
        d += f" Q {(px + cx) / 2 - 2:.1f} {(py + cy) / 2 + (amp * 0.9 if i % 2 else -amp * 0.9):.1f} {cx:.1f} {cy:.1f}"
    d += f" L {pts[-1][0]:.1f} {bottom:.1f} L {pts[0][0]:.1f} {bottom:.1f} Z"
    if reverse:
        vals = f"{-wl:.1f} 0;0 0"
    else:
        vals = f"0 0;{-wl:.1f} 0"
    return (f'<g opacity="{opacity:.2f}"><g>'
            f'<animateTransform attributeName="transform" type="translate" values="{vals}" dur="{dur:.1f}s" repeatCount="indefinite"/>'
            f'<path d="{d}" fill="{color}"/></g></g>')


def _shooting_star(W, H, color, dx, dy, T):
    dur = max(5.0, T * 0.7)
    return (f'<g class="shoot" style="--dx:{dx:.1f}px;--dy:{dy:.1f}px;animation-duration:{dur:.1f}s">'
            f'<line x1="0" y1="0" x2="{-dx * 0.22:.1f}" y2="{-dy * 0.22:.1f}" stroke="{color}" '
            f'stroke-width="{max(2.0, W * 0.0028):.1f}" stroke-linecap="round" opacity="0.85"/>'
            f'<circle cx="0" cy="0" r="{max(2.4, W * 0.004):.1f}" fill="#ffffff"/></g>')


def _fireflies_anim(rng, W, H, color, count, T):
    out = []
    for i in range(count):
        x = rng.uniform(W * 0.05, W * 0.95)
        y = rng.uniform(H * 0.55, H * 0.93)
        r = rng.uniform(2.2, 4.2)
        dx, dy = rng.uniform(-40, 40), rng.uniform(-26, 26)
        dur = rng.uniform(2.4, 4.8)
        begin = -rng.uniform(0, dur)
        out.append(f'<g><circle cx="{x:.1f}" cy="{y:.1f}" r="{r * 2.4:.1f}" fill="{color}" opacity="0.35" filter="url(#fBlur6)"/>'
                   f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{r * 0.42:.1f}" fill="#fffbe6" opacity="0.95"/>'
                   f'<animateTransform attributeName="transform" type="translate" values="0 0;{dx:.1f} {dy:.1f};0 0" '
                   f'dur="{dur:.1f}s" begin="{begin:.1f}s" repeatCount="indefinite"/>'
                   f'<animate attributeName="opacity" values="0.25;1;0.3;0.9;0.25" dur="{dur * 0.7:.1f}s" '
                   f'begin="{begin:.1f}s" repeatCount="indefinite"/></g>')
    return "".join(out)


def _butterflies_anim(rng, W, H, P, count):
    out = []
    for i in range(count):
        x = rng.uniform(W * 0.1, W * 0.9)
        y = rng.uniform(H * 0.5, H * 0.8)
        s = W * rng.uniform(0.014, 0.022)
        col = rng.choice([P["accent"], P["glow"], "#ffffff", "#ffd6e7", P["sun"]])
        dx, dy = rng.uniform(-70, 70), rng.uniform(-50, 30)
        dur = rng.uniform(3.0, 5.5)
        begin = -rng.uniform(0, dur)
        flap = rng.uniform(0.22, 0.34)
        wing_open = (f"M 0 0 C {-s * 1.5:.1f} {-s * 1.4:.1f} {-s * 1.7:.1f} {s * 0.4:.1f} 0 {s * 0.35:.1f} "
                     f"C {s * 1.7:.1f} {s * 0.4:.1f} {s * 1.5:.1f} {-s * 1.4:.1f} 0 0 Z")
        wing_half = (f"M 0 0 C {-s * 1.0:.1f} {-s * 1.0:.1f} {-s * 0.9:.1f} {s * 0.3:.1f} 0 {s * 0.35:.1f} "
                     f"C {s * 0.9:.1f} {s * 0.3:.1f} {s * 1.0:.1f} {-s * 1.0:.1f} 0 0 Z")
        out.append(f'<g><g><animateTransform attributeName="transform" type="translate" '
                   f'values="0 0;{dx:.1f} {dy:.1f};0 0" dur="{dur:.1f}s" begin="{begin:.1f}s" repeatCount="indefinite"/>'
                   f'<path d="{wing_open}" fill="{col}" opacity="0.9">'
                   f'<animate attributeName="d" values="{wing_open};{wing_half};{wing_open}" dur="{flap:.2f}s" repeatCount="indefinite"/>'
                   f'</path></g>'
                   f'<ellipse cx="0" cy="0" rx="{s * 0.14:.1f}" ry="{s * 0.55:.1f}" fill="#1f2937"/></g>')
    return "".join(out)


def _fog_anim(rng, W, H, P, T):
    out = []
    for i in range(4):
        y = H * rng.uniform(0.38, 0.86)
        rx = W * rng.uniform(0.38, 0.65)
        ry = H * rng.uniform(0.035, 0.07)
        x = W * rng.uniform(0.15, 0.85)
        dx = W * rng.uniform(0.05, 0.12)
        dur = T * rng.uniform(1.0, 1.8)
        begin = -rng.uniform(0, dur)
        out.append(f'<g opacity="{rng.uniform(0.12, 0.24):.2f}">'
                   f'<ellipse cx="{x:.1f}" cy="{y:.1f}" rx="{rx:.1f}" ry="{ry:.1f}" fill="{P["cloud"]}" filter="url(#fBlur)">'
                   f'<animateTransform attributeName="transform" type="translate" values="0 0;{dx:.1f} 0;0 0" '
                   f'dur="{dur:.1f}s" begin="{begin:.1f}s" repeatCount="indefinite"/></ellipse></g>')
    return "".join(out)


def _city_traffic(rng, W, H, P, T, ground):
    out = []
    for i in range(5):
        y = ground + (H - ground) * rng.uniform(0.22, 0.86)
        w = W * rng.uniform(0.06, 0.14)
        h = max(2.6, H * 0.006)
        col = rng.choice([P["win"], "#ff5d73", "#7dd3fc", "#ffffff"])
        right = i % 2 == 0
        xa, xb = (-w * 1.2, W + w * 1.2) if right else (W + w * 1.2, -w * 1.2)
        dur = T * rng.uniform(0.35, 0.7) * (1.0 + i * 0.15)
        begin = -rng.uniform(0, dur)
        op = rng.uniform(0.55, 0.9)
        out.append(f'<g opacity="{op:.2f}"><g>'
                   f'<animateTransform attributeName="transform" type="translate" values="{xa:.1f} {y:.1f};{xb:.1f} {y:.1f}" '
                   f'dur="{dur:.1f}s" begin="{begin:.1f}s" repeatCount="indefinite"/>'
                   f'<rect x="0" y="{-h / 2:.1f}" width="{w:.1f}" height="{h:.1f}" rx="{h / 2:.1f}" fill="{col}" filter="url(#fBlur6)"/>'
                   f'<rect x="{w * 0.12:.1f}" y="{-h * 0.3:.1f}" width="{w * 0.76:.1f}" height="{h * 0.6:.1f}" rx="{h * 0.3:.1f}" fill="{_lighten(col, 0.45)}"/>'
                   f'</g></g>')
    return "".join(out)


def _puff_smoke(rng, x, base, W, H, T, color):
    out = []
    for i in range(4):
        r = W * rng.uniform(0.018, 0.034)
        dur = rng.uniform(2.6, 4.2)
        begin = -rng.uniform(0, dur)
        out.append(f'<circle cx="{x:.1f}" cy="{base:.1f}" r="{r:.1f}" fill="{color}" opacity="0">'
                   f'<animate attributeName="cy" values="{base:.1f};{base - H * 0.2:.1f}" dur="{dur:.1f}s" begin="{begin:.1f}s" repeatCount="indefinite"/>'
                   f'<animate attributeName="cx" values="{x:.1f};{x + rng.uniform(-40, 40):.1f}" dur="{dur:.1f}s" begin="{begin:.1f}s" repeatCount="indefinite"/>'
                   f'<animate attributeName="r" values="{r * 0.5:.1f};{r * 1.6:.1f}" dur="{dur:.1f}s" begin="{begin:.1f}s" repeatCount="indefinite"/>'
                   f'<animate attributeName="opacity" values="0;0.32;0" dur="{dur:.1f}s" begin="{begin:.1f}s" repeatCount="indefinite"/></circle>')
    return "".join(out)


def build_video_svg(spec: dict, duration: float) -> str:
    W, H = spec["size"]
    P = spec["palette"]
    scene = spec.get("scene") if spec.get("scene") in creative._SCENE_FUNCS else "mountain"
    seed = int(spec.get("seed", 1))
    scene_salt = int(hashlib.md5((scene + ":vid").encode("utf-8")).hexdigest()[:8], 16)
    rng = random.Random((seed ^ scene_salt ^ 0xA11CE) & 0x7FFFFFFF)
    fn = creative._SCENE_FUNCS[scene]
    base_layers = fn(rng, spec, W, H, P)
    base = "".join(base_layers)
    if spec.get("style") == "painterly" and scene != "abstract":
        base = f'<rect x="-40" y="-40" width="{W + 80}" height="{H + 80}" fill="{P["sky"][1]}"/><g filter="url(#fPainterly)">{base}</g>'
    T = duration
    night_like = spec.get("time") in ("night", "sunset", "dawn") or scene in ("space",)
    weather = list(spec.get("weather") or [])
    extras = set(spec.get("extras") or [])
    horizon_map = {"mountain": 0.66, "sea": 0.56, "forest": 0.7, "desert": 0.7, "city": 0.8, "garden": 0.72, "space": 0.0, "abstract": 0.7}
    horizon = H * horizon_map.get(scene, 0.65)

    overlays = []
    # --- depth: subtle slow pan/zoom over the entire painting
    kb_dur = max(5.0, T * 0.9)
    kb_scale = 1.055
    kb_x = W * (0.012 if rng.random() < 0.5 else -0.012)
    kb_y = H * 0.009
    css = (
        "@keyframes kb { 0% { transform: scale(1.0) translate(0px, 0px); } "
        f"100% {{ transform: scale({kb_scale}) translate({kb_x:.1f}px, {-kb_y:.1f}px); }} }}\n"
        f".kb {{ animation: kb {kb_dur:.1f}s ease-in-out infinite alternate; transform-box: view-box; transform-origin: 50% 50%; }}\n"
        "@keyframes shoot { 0% { transform: translate(0px, 0px); opacity: 0; } 3% { opacity: 1; } "
        "16% { transform: translate(var(--dx), var(--dy)); opacity: 0; } 100% { transform: translate(var(--dx), var(--dy)); opacity: 0; } }\n"
        ".shoot { animation: shoot 6s linear infinite; }\n"
        "@keyframes glowpulse { 0% { opacity: 0.55; } 100% { opacity: 1; } }\n"
        f".pulse {{ animation: glowpulse {max(2.2, T * 0.3):.1f}s ease-in-out infinite alternate; }}\n"
    )
    base_wrapped = f'<g class="kb"><g>{base}</g></g>'

    # --- animated fog / mist
    if "fog" in weather or scene in ("mountain", "forest") and rng.random() < 0.45:
        overlays.append(_fog_anim(rng, W, H, P, T))

    # --- twinkling stars
    if scene == "space":
        overlays.append(_animated_stars(rng, W, H, {"low": 24, "normal": 44, "high": 66}.get(spec.get("density"), 44), P["star"], big=7.5))
    elif spec.get("time") == "night" or "stars" in extras:
        overlays.append(_animated_stars(rng, W, H, 28, P["star"], ymax=horizon * 0.9))

    # --- drifting clouds
    if scene not in ("space", "abstract") and spec.get("style") != "minimal":
        nclouds = {"low": 1, "normal": 2, "high": 4}.get(spec.get("density"), 2) + (1 if "clouds" in weather else 0)
        overlays.append(_drift_clouds(rng, W, H, P, nclouds, T, ymax=0.34, op=0.75))

    # --- birds
    if scene in ("sea", "mountain", "forest", "garden", "desert", "city", "abstract"):
        nbirds = 4 if ("birds" in extras or spec.get("style") == "cartoon") else rng.choice([2, 3])
        if scene in ("desert", "garden") and "birds" not in extras:
            nbirds = rng.choice([2, 3])
        bcol = _darken(P["near"], 0.25) if scene not in ("space", "desert") else _darken(P["sand"][1], 0.35)
        if scene == "garden":
            bcol = _darken(P["far"], 0.25)
        overlays.append(_flying_birds(rng, W, H, bcol, nbirds, T, ymin=0.12, ymax=0.36))

    # --- scene specifics
    if scene == "sea":
        wy = H * 0.60
        overlays.append(_wave_band(wy, H * 0.012, W * 0.16, _lighten(P["water"][0], 0.28), 0.26, W=W, bottom=H, dur=max(6.0, T * 0.75)))
        overlays.append(_wave_band(wy + H * 0.07, H * 0.016, W * 0.22, _lighten(P["water"][1], 0.18), 0.34, W=W, bottom=H, dur=max(5.0, T * 0.60), reverse=True))
        overlays.append(_wave_band(wy + H * 0.16, H * 0.02, W * 0.26, P["water"][1], 0.42, W=W, bottom=H, dur=max(4.0, T * 0.45)))
        overlays.append(_wave_band(wy + H * 0.26, H * 0.024, W * 0.30, _darken(P["water"][1], 0.2), 0.5, W=W, bottom=H, dur=max(3.4, T * 0.36), reverse=True))
        # shimmering sun glitter on the water
        for _ in range(8):
            x = W * rng.uniform(0.32, 0.68)
            y = horizon + (H - horizon) * rng.uniform(0.08, 0.42)
            rx = W * rng.uniform(0.018, 0.05)
            dur = rng.uniform(1.6, 3.2)
            begin = -rng.uniform(0, dur)
            overlays.append(f'<ellipse cx="{x:.1f}" cy="{y:.1f}" rx="{rx:.1f}" ry="{max(1.8, H * 0.003):.1f}" fill="{P["glow"]}" opacity="0.35">'
                            f'<animate attributeName="opacity" values="0.08;0.55;0.08" dur="{dur:.1f}s" begin="{begin:.1f}s" repeatCount="indefinite"/>'
                            f'<animate attributeName="rx" values="{rx * 0.5:.1f};{rx * 1.3:.1f};{rx * 0.5:.1f}" dur="{dur:.1f}s" begin="{begin:.1f}s" repeatCount="indefinite"/></ellipse>')
        # fish jumping
        if "fish" in extras or spec.get("style") == "cartoon":
            fx, fy = W * rng.uniform(0.25, 0.75), H * rng.uniform(0.72, 0.82)
            s = W * 0.035
            fish_d = (f"M 0 0 Q {s:.1f} {-s * 0.75:.1f} {s * 2:.1f} 0 Q {s:.1f} {s * 0.35:.1f} 0 0 Z")
            dur = max(4.0, T * 0.6)
            overlays.append(f'<g><g>'
                            f'<animateTransform attributeName="transform" type="translate" values="{fx:.1f} {fy:.1f};{fx + s * 1.4:.1f} {fy - s * 1.5:.1f};{fx + s * 2.8:.1f} {fy:.1f}" '
                            f'keyTimes="0;0.5;1" dur="{dur:.1f}s" repeatCount="indefinite"/>'
                            f'<g opacity="0"><animate attributeName="opacity" values="0;1;1;0" keyTimes="0;0.1;0.9;1" dur="{dur:.1f}s" repeatCount="indefinite"/>'
                            f'<path d="{fish_d}" fill="{_mix(P["accent"], P["sun"], 0.35)}"/>'
                            f'<path d="M 0 0 L {-s * 0.7:.1f} {-s * 0.55:.1f} L {-s * 0.6:.1f} {s * 0.4:.1f} Z" fill="{P["accent"]}"/></g></g></g>')
    if scene == "city":
        ground = H * 0.8
        overlays.append(_city_traffic(rng, W, H, P, T, ground))
        # neon sign flickers on a couple of buildings
        for _ in range(3):
            x, y = W * rng.uniform(0.1, 0.9), H * rng.uniform(0.42, 0.72)
            col = rng.choice([P["accent"], P["glow"], P["win"], "#ff5d73"])
            ww = W * rng.uniform(0.03, 0.08)
            dur = rng.uniform(1.4, 3.0)
            begin = -rng.uniform(0, dur)
            overlays.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{ww:.1f}" height="{max(3.0, H * 0.008):.1f}" rx="2" fill="{col}" filter="url(#fBlur6)">'
                            f'<animate attributeName="opacity" values="0.2;1;0.35;0.9;0.2" dur="{dur:.1f}s" begin="{begin:.1f}s" repeatCount="indefinite"/></rect>')
    if scene == "space":
        # shooting star
        overlays.append(_shooting_star(W, H, P["star"], W * rng.uniform(0.28, 0.46), H * rng.uniform(0.12, 0.22), T))
        # orbiting moon around the big ringed planet area
        cx, cy = W * rng.uniform(0.66, 0.76), H * rng.uniform(0.34, 0.44)
        orb_r = W * rng.uniform(0.28, 0.34)
        mr = W * rng.uniform(0.016, 0.024)
        odur = max(8.0, T * 1.6)
        overlays.append(f'<g><g><animateTransform attributeName="transform" type="rotate" from="0 {cx:.1f} {cy:.1f}" '
                        f'to="360 {cx:.1f} {cy:.1f}" dur="{odur:.1f}s" repeatCount="indefinite"/>'
                        f'<circle cx="{cx + orb_r:.1f}" cy="{cy:.1f}" r="{mr * 2.2:.1f}" fill="url(#gGlow)" opacity="0.35"/>'
                        f'<circle cx="{cx + orb_r:.1f}" cy="{cy:.1f}" r="{mr:.1f}" fill="{_lighten(P["accent"], 0.25)}"/></g></g>')
        # pulsing nebula glow
        overlays.append(f'<circle cx="{W * 0.3:.1f}" cy="{H * 0.72:.1f}" r="{W * 0.3:.1f}" fill="url(#gGlow)" opacity="0.25" class="pulse" filter="url(#fBlur)"/>')
    if scene in ("forest", "garden"):
        if spec.get("time") == "night":
            overlays.append(_fireflies_anim(rng, W, H, P["glow"], 16, T))
        if scene == "garden" or "flowers" in extras:
            overlays.append(_butterflies_anim(rng, W, H, P, 4 if scene == "garden" else 2))
        # falling petals
        if scene == "garden" and spec.get("time") != "night":
            petals = []
            span = H * 2
            for _ in range(18):
                x = rng.uniform(0, W)
                y = rng.uniform(0, span)
                r = rng.uniform(2.5, 5.5)
                col = rng.choice(["#ffd6e7", "#ffc2d4", "#ffffff", P["accent"]])
                petals.append(f'<ellipse cx="{x:.1f}" cy="{y - span:.1f}" rx="{r:.1f}" ry="{r * 0.55:.1f}" fill="{col}" opacity="0.75"/>')
            pdur = max(7.0, T * 0.8)
            overlays.append(f'<g><g><animateTransform attributeName="transform" type="translate" values="0 0;-{W * 0.06:.1f} {H:.1f}" dur="{pdur:.1f}s" repeatCount="indefinite"/>{"".join(petals)}</g></g>')
    if scene == "desert":
        # drifting sand streaks
        for _ in range(10):
            y = horizon + (H - horizon) * rng.uniform(0.15, 0.95)
            w = W * rng.uniform(0.1, 0.25)
            dur = rng.uniform(3.5, 7.0) * (T / 10.0)
            begin = -rng.uniform(0, dur)
            overlays.append(f'<g opacity="0.35"><g>'
                            f'<animateTransform attributeName="transform" type="translate" values="{-w:.1f} 0;{W + w:.1f} 0" dur="{dur:.1f}s" begin="{begin:.1f}s" repeatCount="indefinite"/>'
                            f'<ellipse cx="0" cy="{y:.1f}" rx="{w:.1f}" ry="{max(1.6, H * 0.003):.1f}" fill="{_lighten(P["sand"][0], 0.4)}"/></g></g>')
    if scene == "abstract":
        # floating geometric sparkles
        for _ in range(8):
            x, y = rng.uniform(0, W), rng.uniform(0, H)
            r = W * rng.uniform(0.006, 0.018)
            col = rng.choice([P["accent"], P["glow"], P["sun"], "#ffffff"])
            dur = rng.uniform(2.5, 5.0)
            begin = -rng.uniform(0, dur)
            dx, dy = rng.uniform(-30, 30), rng.uniform(-30, 30)
            overlays.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{r:.1f}" fill="{col}" opacity="0.75">'
                            f'<animateTransform attributeName="transform" type="translate" values="0 0;{dx:.1f} {dy:.1f};0 0" dur="{dur:.1f}s" begin="{begin:.1f}s" repeatCount="indefinite"/>'
                            f'<animate attributeName="opacity" values="0.25;0.85;0.25" dur="{dur * 0.8:.1f}s" begin="{begin:.1f}s" repeatCount="indefinite"/></circle>')

    # --- glowing pulsing sun/moon aura (simple overlay near the top)
    if scene not in ("space",):
        if spec.get("time") == "night":
            ax, ay, ar = W * 0.74, H * 0.17, W * 0.3
        elif spec.get("time") in ("sunset", "dawn"):
            ax, ay, ar = W * 0.5, horizon - H * 0.02, W * 0.4
        else:
            ax, ay, ar = W * 0.76, H * 0.16, W * 0.3
        overlays.append(f'<circle cx="{ax:.1f}" cy="{ay:.1f}" r="{ar:.1f}" fill="url(#gGlow)" opacity="0.3" class="pulse"/>')

    # --- weather particles (animated)
    if "rain" in weather:
        overlays.append(_rain_anim(rng, W, H, "#dbeafe", 90 if W < 900 else 130))
    if "snow" in weather:
        overlays.append(_snow_anim(rng, W, H, P.get("snow", "#ffffff"), 80 if W < 900 else 110))

    # --- vignette, grain, border, optional caption
    post = spec.get("post") or {}
    overlays.append(f'<rect x="0" y="0" width="{W}" height="{H}" fill="url(#gVig)"/>')
    overlays.append(f'<rect x="0" y="0" width="{W}" height="{H}" filter="url(#fGrain)" opacity="0.04"/>')
    cap = (spec.get("caption") or "").strip()
    if cap:
        overlays.append(creative._captions_svg([cap], W, H, P, False))

    view = f"0 0 {W} {H}"
    defs = (creative._base_defs(spec, W, H)
            + f'<clipPath id="vidClip"><rect x="0" y="0" width="{W}" height="{H}"/></clipPath>')
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{view}" width="{W}" height="{H}" '
           f'preserveAspectRatio="xMidYMid meet">'
           f'<style>{css}</style>{defs}'
           f'<g clip-path="url(#vidClip)">'
           f'{base_wrapped}{"".join(overlays)}</g></svg>')
    return svg


def generate_video(prompt: str, options: dict | None = None) -> dict:
    options = options or {}
    prompt = " ".join(str(prompt or "").split())
    if not prompt:
        raise CreativeError("برای ساختن کلیپ، صحنه‌اش را توصیف کن؛ مثلاً «غروب کنار دریا با قایق و پرنده‌های در حال پرواز».")
    opts = _parse_opts(options)
    spec = creative.parse_brief(prompt, opts)
    duration = _duration(options)
    caption = ""
    caps, _clear = creative._extract_captions(prompt)
    if caps:
        caption = caps[0]
    elif (options.get("caption") or "").strip():
        caption = " ".join(str(options["caption"]).split())[:90]
    spec["caption"] = caption
    svg = build_video_svg(spec, duration)
    W, H = spec["size"]
    dur_txt = creative.fa_digits(int(round(duration))) if abs(duration - round(duration)) < 0.05 else creative.fa_digits(f"{duration:.1f}")
    summary = (f"کلیپ متحرک برداری · {creative._describe_spec(spec)} · {dur_txt} ثانیه · "
               f"{creative.fa_digits(W)}×{creative.fa_digits(H)}")
    msg = (f"کلیپ متحرک «{prompt[:60]}» را ساختم ({summary}).\n\n"
           "این یک انیمیشن برداری است که در همان صفحه پخش و تکرار می‌شود (ابرهای روان، پرنده‌های در حال پرواز، بارش، ستاره‌های چشمک‌زن و...). "
           "روی دکمهٔ دانلود بزن تا فایل SVG متحرک را داشته باشی و بتوانی در مرورگر هم بازش کنی.\n"
           "توجه: این انیمیشن برداری آفلاین است، نه ویدیوی هوش مصنوعی مانند Sora یا Veo؛ روی CPU معمولی و بدون اینترنت ساخته می‌شود.")
    return {"type": "video", "mime": "image/svg+xml", "ext": "svg", "data": svg, "prompt": prompt,
            "title": prompt[:80], "summary": summary, "message": msg,
            "meta": {"spec": spec, "width": W, "height": H, "seed": spec["seed"], "duration": duration,
                     "scene": spec["scene"], "animated": True}}
