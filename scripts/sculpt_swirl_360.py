#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "shapely>=2.0",
#   "svgpathtools>=1.6",
#   "numpy>=1.26",
#   "pillow>=10.0",
# ]
# ///
"""
Sculpt a seamless 360°+ reinforced woodblock wrap (`assets/swirl-360.svg`) from `assets/emblem.svg`.

Artistically replaces the raw head-on curl collision on the back seam (Face 2) with
hand-crafted, woodcut-matched sweeping currents that wrap continuously across all 6 faces
and bleed seamlessly across the wrapped boards (Face 1 <-> Face 2 <-> Face 3), while
thickening fragile detail lines and weaving tangential curved supports into every cantilever.
"""

from __future__ import annotations

import math
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw
from shapely.affinity import affine_transform, scale as shp_scale, translate as shp_translate
from shapely.geometry import MultiPolygon, Point, Polygon
from shapely.ops import unary_union
from shapely.validation import make_valid
from svgpathtools import parse_path

BASE_SIDE_IN = 10.936
TOP_SIDE_IN = 6.693
FACE_SLANT_H_IN = 89.390
BASE_EMBLEM_W = 60.0
BASE_EMBLEM_V = 44.7


def hw(v: float) -> float:
    return (BASE_SIDE_IN / 2.0) - ((BASE_SIDE_IN - TOP_SIDE_IN) / 2.0) * (v / FACE_SLANT_H_IN)


def eval_cubic(p0, p1, p2, p3, n: int = 64) -> np.ndarray:
    t = np.linspace(0.0, 1.0, n)[:, None]
    mt = 1.0 - t
    p0, p1, p2, p3 = map(lambda p: np.asarray(p, dtype=float), (p0, p1, p2, p3))
    return mt**3 * p0 + 3 * mt**2 * t * p1 + 3 * mt * t**2 * p2 + t**3 * p3


def eval_chain(segments: list[tuple], n_per_seg: int = 56) -> tuple[np.ndarray, np.ndarray]:
    all_pts = []
    for idx, (p0, p1, p2, p3) in enumerate(segments):
        seg_pts = eval_cubic(p0, p1, p2, p3, n=n_per_seg)
        if idx > 0:
            seg_pts = seg_pts[1:]
        all_pts.append(seg_pts)
    pts = np.vstack(all_pts)
    ds = np.linalg.norm(np.diff(pts, axis=0), axis=1)
    s = np.concatenate([[0.0], np.cumsum(ds)])
    return pts, s / max(s[-1], 1e-9)


def calligraphic_stroke(
    pts: np.ndarray,
    s_norm: np.ndarray,
    w_left_fn,
    w_right_fn=None,
    round_end: bool = True,
) -> Polygon:
    """
    Build an asymmetric calligraphic tapered woodcut stroke with pointed/organic tips
    and optional smooth curved offset between left and right edges (matching brush pressure!).
    """
    if w_right_fn is None:
        w_right_fn = w_left_fn
    n = len(pts)
    tangents = np.zeros_like(pts)
    tangents[0] = pts[1] - pts[0]
    tangents[-1] = pts[-1] - pts[-2]
    tangents[1:-1] = pts[2:] - pts[:-2]
    tangents /= np.maximum(np.linalg.norm(tangents, axis=1, keepdims=True), 1e-9)
    normals = np.column_stack([-tangents[:, 1], tangents[:, 0]])

    wl = np.array([max(0.01, float(w_left_fn(float(si)))) for si in s_norm])[:, None]
    wr = np.array([max(0.01, float(w_right_fn(float(si)))) for si in s_norm])[:, None]

    left = pts + normals * wl
    right = pts - normals * wr
    ring = np.vstack([left, right[::-1]])
    poly = make_valid(Polygon(ring))
    if round_end and wl[-1, 0] + wr[-1, 0] > 0.12:
        r_tip = (wl[-1, 0] + wr[-1, 0]) * 0.45
        poly = make_valid(poly.union(Point(pts[-1]).buffer(r_tip, resolution=16)))
    if isinstance(poly, MultiPolygon):
        poly = max(poly.geoms, key=lambda g: g.area)
    return poly


def offset_curve(pts: np.ndarray, s_norm: np.ndarray, offset_fn) -> np.ndarray:
    """Shift a centerline along its normal by offset_fn(s) to carve parallel woodcut brushstroke streaks."""
    tangents = np.zeros_like(pts)
    tangents[0] = pts[1] - pts[0]
    tangents[-1] = pts[-1] - pts[-2]
    tangents[1:-1] = pts[2:] - pts[:-2]
    tangents /= np.maximum(np.linalg.norm(tangents, axis=1, keepdims=True), 1e-9)
    normals = np.column_stack([-tangents[:, 1], tangents[:, 0]])
    offs = np.array([float(offset_fn(float(si))) for si in s_norm])[:, None]
    return pts + normals * offs


def carve_woodcut_streaks(
    pts: np.ndarray,
    s_norm: np.ndarray,
    streak_specs: list[tuple[float, float, float, float]],
) -> list[Polygon]:
    """
    Carve multiple tapered curved brushstroke slits along a stroke centerline.
    Each spec is (s_start, s_end, normal_offset_in, max_half_width_in).
    """
    slits = []
    for s0, s1, off_in, half_w in streak_specs:
        mask = (s_norm >= s0) & (s_norm <= s1)
        if mask.sum() < 4:
            continue
        sub_pts = pts[mask]
        sub_s = (s_norm[mask] - s0) / max(s1 - s0, 1e-6)
        shifted = offset_curve(sub_pts, sub_s, lambda u, o=off_in: o * (0.85 + 0.15 * math.sin(u * math.pi)))
        slit = calligraphic_stroke(
            shifted,
            sub_s,
            lambda u, hw_max=half_w: hw_max * (math.sin(u * math.pi) ** 1.15),
            round_end=False,
        )
        slits.append(slit)
    return slits


def load_base_emblem(svg_path: Path) -> Polygon | MultiPolygon:
    tree = ET.parse(svg_path)
    path_el = [e for e in tree.getroot().iter() if e.tag.endswith("path")][0]
    parsed = parse_path(path_el.attrib["d"])
    polys = []
    for sp in parsed.continuous_subpaths():
        pts = []
        for seg in sp:
            n = max(2, min(8, int(seg.length() / 4.0) + 1))
            for k in range(n):
                pt = seg.point(k / n)
                pts.append((pt.real, pt.imag))
        pts.append((sp[-1].end.real, sp[-1].end.imag))
        if len(pts) >= 3:
            g = make_valid(Polygon(pts))
            if not g.is_empty:
                polys.append(g)
    geom = polys[0]
    for g in polys[1:]:
        geom = geom.symmetric_difference(g)
    geom = make_valid(geom)

    minx, miny, maxx, maxy = geom.bounds
    cx, cy = (minx + maxx) / 2.0, (miny + maxy) / 2.0
    sf = BASE_EMBLEM_W / (maxx - minx)
    geom = shp_translate(geom, -cx, -cy)
    geom = shp_scale(geom, sf, -sf, origin=(0, 0))
    geom = shp_translate(geom, 0.0, BASE_EMBLEM_V)
    return make_valid(geom)


def sculpt_swirl_360(root: Path):
    base = load_base_emblem(root / "assets" / "emblem.svg")

    # 1. Smoothly sculpt away ONLY the two colliding little outer curl tips past the shoulders
    trim_left = Point(-28.5, 52.5).buffer(7.4, resolution=48)
    trim_right = Point(28.0, 48.0).buffer(7.3, resolution=48)
    trimmed = make_valid(base.difference(trim_left).difference(trim_right))

    # 2. Artistic detail-line thickening (+0.12" per edge = +0.24" bolder wood strands!)
    thickened_base = make_valid(trimmed.buffer(0.12, join_style=1))

    added_solids = []
    carved_slits = []

    # -----------------------------------------------------------------------
    # 3A. SOARING UPPER BACK WAVE (continuous organic extension of the sweeping right arm!)
    #     At v=55, half-circ = 25.0". At v=75, half-circ = 22.1" (Face 2 center = X ~ +22.1").
    #     So climbing through X = +21 -> +23.5 -> +21.5 -> +29.5 places the soaring stem right across
    #     Face 1 -> Face 2 center and curls the grand crest across upper Face 2 -> upper Face 3
    #     (zero collision with upper Face 4!).
    # -----------------------------------------------------------------------
    upper_segs = [
        ((17.0, 41.2), (21.5, 44.2), (23.8, 50.0), (23.2, 59.0)),   # Smooth upward curve on Face 1 -> Face 2 left!
        ((23.2, 59.0), (22.4, 68.5), (18.8, 76.5), (23.5, 83.0)),   # Soars high right up the heart of upper Face 2!
        ((23.5, 83.0), (27.8, 87.2), (33.8, 82.8), (32.8, 74.5)),   # Grand Ukiyo-e crest arching across Face 2 -> Face 3!
        ((32.8, 74.5), (32.0, 68.2), (27.2, 66.8), (25.8, 71.5)),   # Curls inward around glowing back-side eddy!
        ((25.8, 71.5), (25.0, 74.0), (27.0, 76.0), (28.5, 74.5)),   # Delicate tapered spiral tip!
    ]
    u_pts, u_s = eval_chain(upper_segs, n_per_seg=48)
    upper_wave = calligraphic_stroke(
        u_pts,
        u_s,
        w_left_fn=lambda s: 2.2 * (1.0 - s) ** 0.75 + 1.35 * math.sin(s * math.pi) ** 1.2 + 0.10,
        w_right_fn=lambda s: 1.9 * (1.0 - s) ** 0.85 + 0.90 * math.sin(s * math.pi) ** 1.4 + 0.08,
        round_end=True,
    )
    added_solids.append(upper_wave)

    carved_slits.extend(
        carve_woodcut_streaks(
            u_pts,
            u_s,
            [
                (0.06, 0.44,  0.70, 0.32),
                (0.10, 0.56, -0.35, 0.36),
                (0.24, 0.70,  0.22, 0.30),
                (0.40, 0.82, -0.50, 0.32),
                (0.50, 0.89,  0.48, 0.26),
                (0.64, 0.94,  0.04, 0.20),
            ],
        )
    )

    # Flowing upper-right crown arch: rises off the upper wave on Face 2/1, arches high across upper Face 1
    # right toward the shaft-to-cap seam (v ~ 85"), and sweeps into the upper-right shoulder of the main swirl!
    crown_r_pts, crown_r_s = eval_chain([
        ((21.5, 72.5), (18.8, 83.5), (13.2, 85.0), (8.2, 70.2)),
    ])
    crown_r = calligraphic_stroke(
        crown_r_pts,
        crown_r_s,
        w_left_fn=lambda s: 1.05 * math.sin(s * math.pi) + 0.40,
        w_right_fn=lambda s: 0.72 * math.sin(s * math.pi) + 0.32,
    )
    added_solids.append(crown_r)
    carved_slits.extend(carve_woodcut_streaks(crown_r_pts, crown_r_s, [(0.18, 0.82, 0.05, 0.22)]))

    # Flowing upper-left crown ribbon: sweeps tangentially out of the top crest back (-3.5, 83.5)
    # smoothly DOWN-LEFT into the main swirl's left upper arc (-19.0, 60.5)
    crown_l_pts, crown_l_s = eval_chain([
        ((-3.5, 83.5), (-11.8, 82.0), (-18.5, 74.5), (-19.2, 60.5)),
    ])
    crown_l = calligraphic_stroke(
        crown_l_pts,
        crown_l_s,
        w_left_fn=lambda s: 1.00 * math.sin(s * math.pi) + 0.38,
        w_right_fn=lambda s: 0.65 * math.sin(s * math.pi) + 0.30,
    )
    added_solids.append(crown_l)
    carved_slits.extend(carve_woodcut_streaks(crown_l_pts, crown_l_s, [(0.18, 0.82, 0.08, 0.22)]))

    # -----------------------------------------------------------------------
    # 3D. CONTINUOUS PYRAMIDION CAP EXTENSIONS (v = 82" -> v = 98.5")
    #     Seamlessly carries the real shaft swirl currents RIGHT ACROSS the v = 89.39"
    #     top seam into all 6 pyramidion cap triangles! At v = 89.39" (v_cap = 0),
    #     6-face circumference = 40.16" (half-circ = 20.08"); by v = 97" (v_cap = 7.6"),
    #     6-face circumference tapers to 15.4" (each cap triangle narrows from 6.69" -> 2.57").
    #     Each rising tongue exits tangentially from a shaft crest and spirals gracefully
    #     up into the pyramidion cap!
    # -----------------------------------------------------------------------
    # 1. Front Main Crest -> spirals RIGHT UP across v=89.39" into Cap Face 5 -> Cap Face 6!
    cap_ext_front_1_pts, cap_ext_front_1_s = eval_chain([
        ((-3.2, 85.0), (-1.2, 89.5), (1.8, 92.8), (0.6, 97.6)),
    ])
    added_solids.append(calligraphic_stroke(
        cap_ext_front_1_pts, cap_ext_front_1_s,
        w_left_fn=lambda s: 1.25 * (1.0 - 0.68 * s) + 0.35 * math.sin(s * math.pi),
        w_right_fn=lambda s: 0.95 * (1.0 - 0.72 * s) + 0.28 * math.sin(s * math.pi),
    ))
    # 2. Front Right Hook Crest -> rises smoothly across Face 6 -> Cap Face 6 -> Cap Face 1!
    cap_ext_front_2_pts, cap_ext_front_2_s = eval_chain([
        ((4.8, 84.0), (6.5, 88.5), (7.2, 92.5), (5.2, 97.4)),
    ])
    added_solids.append(calligraphic_stroke(
        cap_ext_front_2_pts, cap_ext_front_2_s,
        w_left_fn=lambda s: 1.05 * (1.0 - 0.65 * s) + 0.30 * math.sin(s * math.pi),
        w_right_fn=lambda s: 0.85 * (1.0 - 0.68 * s) + 0.24 * math.sin(s * math.pi),
    ))
    # 3. Upper-Left Crown Arch -> sweeps up from Face 4 (-8.5, 82.0) straight into Cap Face 4 -> Cap Face 5!
    cap_ext_left_pts, cap_ext_left_s = eval_chain([
        ((-10.0, 81.2), (-8.4, 87.2), (-6.2, 92.2), (-3.8, 97.4)),
    ])
    added_solids.append(calligraphic_stroke(
        cap_ext_left_pts, cap_ext_left_s,
        w_left_fn=lambda s: 1.15 * (1.0 - 0.65 * s) + 0.32 * math.sin(s * math.pi),
        w_right_fn=lambda s: 0.90 * (1.0 - 0.68 * s) + 0.26 * math.sin(s * math.pi),
    ))
    # 4. Upper Face 1 Arch -> branches TANGENTIALLY off the rising right flank of crown_r (18.8, 78.2),
    #    hugging crown_r's curvature before lifting smoothly up-left across v=89.39" into Cap Face 1!
    cap_ext_f1_pts, cap_ext_f1_s = eval_chain([
        ((19.0, 77.6), (17.6, 82.8), (15.4, 86.2), (13.4, 89.6)),
        ((13.4, 89.6), (11.8, 92.4), (10.5, 95.0), (9.2, 97.3)),
    ])
    added_solids.append(calligraphic_stroke(
        cap_ext_f1_pts, cap_ext_f1_s,
        w_left_fn=lambda s: min(1.0, s * 5.0) * (1.05 * (1.0 - 0.65 * s) + 0.35 * math.sin(s * math.pi)) + 0.08,
        w_right_fn=lambda s: min(1.0, s * 5.0) * (0.80 * (1.0 - 0.68 * s) + 0.25 * math.sin(s * math.pi)) + 0.06,
    ))
    carved_slits.extend(carve_woodcut_streaks(cap_ext_f1_pts, cap_ext_f1_s, [(0.16, 0.72, 0.08, 0.20)]))
    # 5. Soaring Back Wave Crest (Face 2) -> continues organically up from (+22.5, 83.0) into Cap Face 2!
    cap_ext_back_1_pts, cap_ext_back_1_s = eval_chain([
        ((22.2, 82.5), (20.5, 88.2), (17.2, 92.5), (14.2, 97.4)),
    ])
    added_solids.append(calligraphic_stroke(
        cap_ext_back_1_pts, cap_ext_back_1_s,
        w_left_fn=lambda s: 1.20 * (1.0 - 0.65 * s) + 0.35 * math.sin(s * math.pi),
        w_right_fn=lambda s: 0.95 * (1.0 - 0.68 * s) + 0.28 * math.sin(s * math.pi),
    ))
    # 6. Back Crest Spiral (Face 3) -> sweeps tangentially off the back crest (+28.5, 84.5 -> wraps to -12 on Face 3)
    #    straight up across v=89.39" into Cap Face 3!
    cap_ext_back_2_pts, cap_ext_back_2_s = eval_chain([
        ((27.8, 83.8), (26.2, 88.6), (22.8, 92.8), (19.0, 97.4)),
    ])
    added_solids.append(calligraphic_stroke(
        cap_ext_back_2_pts, cap_ext_back_2_s,
        w_left_fn=lambda s: 1.15 * (1.0 - 0.65 * s) + 0.32 * math.sin(s * math.pi),
        w_right_fn=lambda s: 0.90 * (1.0 - 0.68 * s) + 0.26 * math.sin(s * math.pi),
    ))
    # Asymmetric helical pyramidion vortex ribbons wrapping organically across multiple cap triangles
    # (no two cap triangles are identical — Cap 1..6 assemble in exact order above Face 1..6!)
    # Ribbon A: Sweeps out of Front Main Crest (Face 5) across Cap 5 -> Cap 6 -> Cap 1
    cap_helix_a_pts, cap_helix_a_s = eval_chain([
        ((-4.5, 84.5), (-1.0, 88.8), (3.8, 91.5), (7.5, 94.8)),
        ((7.5, 94.8), (9.8, 96.6), (8.2, 98.0), (5.5, 97.2)),
    ])
    added_solids.append(calligraphic_stroke(
        cap_helix_a_pts, cap_helix_a_s,
        w_left_fn=lambda s: 0.78 * (1.0 - 0.65 * s) + 0.25 * math.sin(s * math.pi),
        w_right_fn=lambda s: 0.58 * (1.0 - 0.68 * s) + 0.20 * math.sin(s * math.pi),
    ))
    # Ribbon B: Sweeps out of Back Soaring Wave (Face 2) across Cap 2 -> Cap 3 -> Cap 4
    cap_helix_b_pts, cap_helix_b_s = eval_chain([
        ((21.5, 83.2), (18.8, 88.2), (24.5, 91.8), (28.5, 95.0)),
        ((28.5, 95.0), (31.0, 96.8), (29.2, 98.0), (26.5, 97.2)),
    ])
    added_solids.append(calligraphic_stroke(
        cap_helix_b_pts, cap_helix_b_s,
        w_left_fn=lambda s: 0.78 * (1.0 - 0.65 * s) + 0.25 * math.sin(s * math.pi),
        w_right_fn=lambda s: 0.58 * (1.0 - 0.68 * s) + 0.20 * math.sin(s * math.pi),
    ))
    # Ribbon C: Sweeps out of Upper-Left Crown Arch (Face 4) across Cap 4 -> Cap 5
    cap_helix_c_pts, cap_helix_c_s = eval_chain([
        ((-12.0, 81.0), (-9.8, 87.0), (-5.2, 91.2), (-0.8, 94.8)),
    ])
    added_solids.append(calligraphic_stroke(
        cap_helix_c_pts, cap_helix_c_s,
        w_left_fn=lambda s: 0.68 * (1.0 - 0.55 * s) + 0.22 * math.sin(s * math.pi),
        w_right_fn=lambda s: 0.50 * (1.0 - 0.60 * s) + 0.18 * math.sin(s * math.pi),
    ))

    # Subtle curved inner tie cradling the front top-crest inner hook curl (6.0, 76.2) into the neck (7.5, 68.5)
    hook_pts, hook_s = eval_chain([((5.2, 76.5), (9.2, 74.5), (9.6, 70.8), (6.8, 67.5))])
    added_solids.append(calligraphic_stroke(hook_pts, hook_s, lambda s: 0.42 + 0.22 * math.sin(s * math.pi)))

    # -----------------------------------------------------------------------
    # 3B. CASCADING LOWER BACK PLUME (smooth tangential extension of the left shoulder!)
    #     Exits cleanly from (-20.8, 52.0) sweeping DOWN-LEFT along X = -23 -> -26 -> -36
    #     so at v=45..52 it stays cleanly BELOW & RIGHT of the rising upper wave (which is at X=+23.5 -> wraps to -28.0)
    #     creating a dramatic ~2" luminous glowing yin-yang S-channel right across Face 2!
    # -----------------------------------------------------------------------
    lower_segs = [
        ((-19.2, 54.5), (-23.6, 49.2), (-25.2, 41.0), (-25.8, 31.5)),   # Blends smoothly inside left shoulder!
        ((-25.8, 31.5), (-26.5, 22.0), (-31.5, 13.5), (-38.2, 6.8)),    # Cascades dramatically down Face 2 -> Face 1!
    ]
    l_pts, l_s = eval_chain(lower_segs, n_per_seg=48)
    lower_plume = calligraphic_stroke(
        l_pts,
        l_s,
        w_left_fn=lambda s: min(1.0, s * 10.0) * (2.0 * (1.0 - 0.85 * s) + 1.25 * math.sin(s * math.pi) ** 1.1) + 0.08,
        w_right_fn=lambda s: min(1.0, s * 10.0) * (1.7 * (1.0 - 0.88 * s) + 0.85 * math.sin(s * math.pi) ** 1.2) + 0.06,
        round_end=True,
    )
    added_solids.append(lower_plume)
    carved_slits.extend(
        carve_woodcut_streaks(
            l_pts,
            l_s,
            [
                (0.08, 0.52,  0.65, 0.34),
                (0.12, 0.68, -0.35, 0.36),
                (0.32, 0.86,  0.25, 0.30),
                (0.50, 0.92, -0.45, 0.24),
            ],
        )
    )

    # Outer sweeping wave plume branching smoothly off lower_plume at (-27.4, 34.5) and bleeding into Face 1 / Face 6!
    f1_pts, f1_s = eval_chain([
        ((-27.2, 36.5), (-32.2, 30.8), (-38.8, 24.5), (-43.2, 12.8)),
    ])
    feather_1 = calligraphic_stroke(
        f1_pts,
        f1_s,
        w_left_fn=lambda s: 1.45 * (1.0 - 0.86 * s) + 0.65 * math.sin(s * math.pi) + 0.06,
        w_right_fn=lambda s: 1.15 * (1.0 - 0.88 * s) + 0.45 * math.sin(s * math.pi) + 0.05,
    )
    added_solids.append(feather_1)
    carved_slits.extend(carve_woodcut_streaks(f1_pts, f1_s, [(0.14, 0.84, 0.15, 0.26), (0.28, 0.88, -0.35, 0.20)]))

    # Inner cascading wave feather curving smoothly down-left to kiss the bottom frame on Face 2!
    f2_pts, f2_s = eval_chain([
        ((-26.8, 28.0), (-24.4, 20.5), (-25.2, 12.5), (-30.2, 5.2)),
    ])
    feather_2 = calligraphic_stroke(
        f2_pts,
        f2_s,
        w_left_fn=lambda s: 1.30 * (1.0 - 0.85 * s) + 0.55 * math.sin(s * math.pi) + 0.06,
        w_right_fn=lambda s: 1.05 * (1.0 - 0.85 * s) + 0.40 * math.sin(s * math.pi) + 0.05,
    )
    added_solids.append(feather_2)
    carved_slits.extend(carve_woodcut_streaks(f2_pts, f2_s, [(0.18, 0.82, 0.05, 0.24)]))

    # Graceful S-eddy counter-current linking the lower back plume (-25.5, 39.0) softly inward
    # to the left side of the front tail (-18.5, 25.0) — locks the left lower skirt together organically!
    s_tie_pts, s_tie_s = eval_chain([
        ((-25.8, 39.5), (-20.8, 34.0), (-19.2, 26.8), (-15.5, 23.5)),
    ])
    added_solids.append(
        calligraphic_stroke(
            s_tie_pts,
            s_tie_s,
            w_left_fn=lambda s: 0.72 * math.sin(s * math.pi) + 0.34,
            w_right_fn=lambda s: 0.55 * math.sin(s * math.pi) + 0.30,
        )
    )

    # -----------------------------------------------------------------------
    # 3C. LOWER-RIGHT FLOWING SUPPORT CURRENT (anchoring the front tail tip seamlessly into
    #     the lower wrapped wave feathers on Face 6 & Face 1 — zero awkward T-joints!)
    # -----------------------------------------------------------------------
    tail_arc_pts, tail_arc_s = eval_chain([
        ((4.5, 4.0), (13.8, 5.5), (20.8, 12.8), (22.5, 25.2)),
        ((22.5, 25.2), (23.5, 32.5), (20.2, 37.8), (15.5, 38.8)),
    ])
    tail_arc = calligraphic_stroke(
        tail_arc_pts,
        tail_arc_s,
        w_left_fn=lambda s: 0.95 * math.sin(s * math.pi) + 0.36,
        w_right_fn=lambda s: 0.70 * math.sin(s * math.pi) + 0.30,
    )
    added_solids.append(tail_arc)
    carved_slits.extend(carve_woodcut_streaks(tail_arc_pts, tail_arc_s, [(0.15, 0.65, 0.05, 0.24)]))

    # Second subtle lower-left ribbon tying the sweeping front tail feathers (-19, 14) smoothly
    # into the back plume (-26.5, 11) so no tail feather is ever a loose cantilever!
    skirt_l_pts, skirt_l_s = eval_chain([
        ((-16.5, 16.5), (-20.5, 14.2), (-23.8, 12.2), (-26.8, 12.5)),
    ])
    added_solids.append(calligraphic_stroke(skirt_l_pts, skirt_l_s, lambda s: 0.45 + 0.25 * math.sin(s * math.pi)))

    # Merge everything & carve woodcut slits
    sculpted = make_valid(unary_union([thickened_base, *added_solids]))
    if carved_slits:
        sculpted = make_valid(sculpted.difference(unary_union(carved_slits)))

    # Smooth micro-corners & clean dust specks
    sculpted = make_valid(sculpted.buffer(-0.04, join_style=1).buffer(0.04, join_style=1))
    clean_polys = []
    for p in (sculpted.geoms if isinstance(sculpted, MultiPolygon) else [sculpted]):
        if p.area < 0.18 or p.buffer(-0.06).is_empty:
            continue
        holes = [list(r.coords) for r in p.interiors if Polygon(r).area >= 0.12 and not Polygon(r).buffer(-0.05).is_empty]
        clean_polys.append(make_valid(Polygon(p.exterior.coords, holes)))
    final_geom = make_valid(unary_union(clean_polys).simplify(0.012, preserve_topology=True))

    # Export clean standalone SVG (`assets/swirl-360.svg`)
    px_per_in = 20.0
    minx, miny, maxx, maxy = final_geom.bounds
    pad_in = 2.0
    svg_w = (maxx - minx + 2 * pad_in) * px_per_in
    svg_h = (maxy - miny + 2 * pad_in) * px_per_in

    def to_svg(x, v):
        return ((x - minx + pad_in) * px_per_in, (maxy - v + pad_in) * px_per_in)

    def ring_d(coords):
        pts = [to_svg(x, v) for x, v in coords]
        return "M " + " L ".join(f"{x:.2f},{y:.2f}" for x, y in pts) + " Z"

    all_d = []
    for p in (final_geom.geoms if isinstance(final_geom, MultiPolygon) else [final_geom]):
        all_d.append(ring_d(p.exterior.coords))
        for r in p.interiors:
            all_d.append(ring_d(r.coords))

    out_svg = root / "assets" / "swirl-360.svg"
    out_svg.write_text(
        "\n".join([
            '<?xml version="1.0" encoding="UTF-8"?>',
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{svg_w:.1f}" height="{svg_h:.1f}" viewBox="0 0 {svg_w:.1f} {svg_h:.1f}">',
            '  <title>Swirl 360 Sculpted &amp; Reinforced Master Wrap</title>',
            f'  <path fill="#18121d" fill-rule="evenodd" d="{" ".join(all_d)}"/>',
            '</svg>',
        ]),
        encoding="utf-8",
    )
    cx_phys = (minx + maxx) / 2.0
    cy_phys = (miny + maxy) / 2.0
    print(f"Wrote {out_svg} | widthIn={maxx-minx:.2f}, heightIn={maxy-miny:.2f}, xOffsetIn={cx_phys:.2f}, vCenterIn={cy_phys:.2f}")

    # Render side-by-side 360° WRAPPED FRONT (Faces 4-5-6) & BACK (Faces 1-2-3) preview!
    S = 11
    gap = 12.0
    W_px, H_px = int(6 * gap * S + 80), int(94 * S)
    img = Image.new("RGB", (W_px, H_px), (248, 249, 252))
    draw = ImageDraw.Draw(img)

    hw0 = BASE_SIDE_IN / 2.0
    slope = ((BASE_SIDE_IN - TOP_SIDE_IN) / 2.0) / FACE_SLANT_H_IN
    face_clip = Polygon([(-hw0, 0), (hw0, 0), (TOP_SIDE_IN / 2.0, FACE_SLANT_H_IN), (-TOP_SIDE_IN / 2.0, FACE_SLANT_H_IN)])

    # Order left-to-right showing BACK (Faces 1, 2, 3) then FRONT (Faces 4, 5, 6)!
    for idx_pos, fnum in enumerate([1, 2, 3, 4, 5, 6]):
        base_shift = ((fnum - 5 + 3) % 6) - 3
        parts = []
        for m in (-1, 0, 1):
            sh = base_shift + 6 * m
            part = make_valid(affine_transform(final_geom, [1.0, 2.0 * sh * slope, 0.0, 1.0, -2.0 * sh * hw0, 0.0])).intersection(face_clip)
            if not part.is_empty:
                parts.append(part)
        face_geom = make_valid(unary_union(parts)) if parts else Polygon()

        cx_off = 40 + (idx_pos + 0.5) * gap * S
        def fpx(u, v):
            return (cx_off + u * S, (92 - v) * S)

        draw.polygon([fpx(x, y) for x, y in face_clip.exterior.coords], fill=(255, 255, 255), outline=(190, 200, 215))
        draw.text((cx_off - 22, 8), f"Face {fnum}" + (" (BACK)" if fnum == 2 else (" (FRONT)" if fnum == 5 else "")), fill=(80, 90, 110))
        for poly in (face_geom.geoms if isinstance(face_geom, MultiPolygon) else ([face_geom] if not face_geom.is_empty else [])):
            draw.polygon([fpx(x, y) for x, y in poly.exterior.coords], fill=(26, 30, 48))
            for r in poly.interiors:
                draw.polygon([fpx(x, y) for x, y in r.coords], fill=(255, 255, 255))

    out_prev = root / "previews" / "swirl-360-wrapped-faces.png"
    out_prev.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_prev)
    print(f"Saved 6-face wrapped preview: {out_prev}")


if __name__ == "__main__":
    sculpt_swirl_360(Path(__file__).resolve().parent.parent)
