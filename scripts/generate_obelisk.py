#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "pymupdf>=1.24",
#   "shapely>=2.0",
#   "svgpathtools>=1.6",
#   "ezdxf>=1.3",
#   "numpy>=1.26",
#   "trimesh>=4.4",
#   "mapbox-earcut>=1.0",
#   "pillow>=10.0",
#   "scipy>=1.13",
# ]
# ///
"""
Hexagonal LED Obelisk v2 — Single-Source-of-Truth Build Pipeline.

Reads `designs.json` and the exact framing + zip-tie slots from `original/*.ai`,
then generates synchronized laser-ready cut sheets (SVG, DXF, PDF), 2D previews,
true-scale 3D models (GLB + STL), and `build-manifest.json` for `viewer/index.html`.

Usage:
  uv run scripts/generate_obelisk.py                  # Build all designs in designs.json
  uv run scripts/generate_obelisk.py --design swirl   # Fast rebuild of a single design
  uv run scripts/generate_obelisk.py --thickness 0.1875
"""

from __future__ import annotations

import argparse
import colorsys
import itertools
import json
import math
import struct
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

import ezdxf
import mapbox_earcut
import numpy as np
import pymupdf
import trimesh
from PIL import Image, ImageDraw
from shapely.affinity import (
    affine_transform,
    rotate as shp_rotate,
    scale as shp_scale,
    translate as shp_translate,
)
from shapely.geometry import LineString, MultiPoint, MultiPolygon, Point, Polygon
from shapely.ops import nearest_points, unary_union
from shapely.validation import make_valid
from svgpathtools import parse_path

# ---------------------------------------------------------------------------
# Physical Constants (inches, reverse-engineered from original .ai files)
# ---------------------------------------------------------------------------
SHEET_W_IN = 48.0
SHEET_H_IN = 36.0
PT_PER_IN = 72.0
IN_TO_M = 0.0254
IN_TO_MM = 25.4

BASE_SIDE_IN = 10.936       # Bottom width of each shaft face & hexagon edge
TOP_SIDE_IN = 6.693         # Top width of each shaft face & cap triangle base
FACE_SLANT_H_IN = 89.390    # Altitude of each trapezoidal shaft face
CAP_SLANT_H_IN = 12.337     # Altitude of each triangular pyramidion cap face

R_APOTHEM_BOT = BASE_SIDE_IN * math.sqrt(3) / 2.0   # 9.4709"
R_APOTHEM_TOP = TOP_SIDE_IN * math.sqrt(3) / 2.0    # 5.7963"
H_SHAFT_IN = math.sqrt(FACE_SLANT_H_IN**2 - (R_APOTHEM_BOT - R_APOTHEM_TOP) ** 2)  # 89.314"
H_CAP_IN = math.sqrt(CAP_SLANT_H_IN**2 - R_APOTHEM_TOP**2)                          # 10.891"
H_TOTAL_IN = H_SHAFT_IN + H_CAP_IN                                                  # 100.205"

DEFAULT_FRAME_MARGIN_IN = 0.75
PAPER_INSET_IN = 0.44
MIN_ISLAND_AREA_IN2 = 0.25


def half_width(v: float) -> float:
    return (BASE_SIDE_IN / 2.0) - ((BASE_SIDE_IN - TOP_SIDE_IN) / 2.0) * (v / FACE_SLANT_H_IN)


# Canonical piece corner coordinates in face-local (u, v) space
CANON_3_BOT = [(-half_width(0), 0), (half_width(0), 0), (half_width(25.316), 25.316), (-half_width(27.386), 27.386)]
CANON_3_MID = [(-half_width(27.386), 27.386), (half_width(25.316), 25.316), (half_width(68.333), 68.333), (-half_width(69.970), 69.970)]
CANON_3_TOP = [(-half_width(69.970), 69.970), (half_width(68.333), 68.333), (half_width(FACE_SLANT_H_IN), FACE_SLANT_H_IN), (-half_width(FACE_SLANT_H_IN), FACE_SLANT_H_IN)]

CANON_2_BOT = [(-half_width(0), 0), (half_width(0), 0), (half_width(45.638), 45.638), (-half_width(43.754), 43.754)]
CANON_2_TOP = [(-half_width(43.754), 43.754), (half_width(45.638), 45.638), (half_width(FACE_SLANT_H_IN), FACE_SLANT_H_IN), (-half_width(FACE_SLANT_H_IN), FACE_SLANT_H_IN)]


@dataclass
class ExtractedPiece:
    face_num: int           # 1..6
    piece_name: str         # bot / mid / top
    sheet_outer: Polygon
    canon_outer: Polygon
    R_s2c: np.ndarray
    t_s2c: np.ndarray
    sheet_slots: list[Polygon]
    canon_slots: list[Polygon]
    reg_error: float


# ---------------------------------------------------------------------------
# Rigid Transform & Geometry Helpers
# ---------------------------------------------------------------------------
def fit_rigid_2d(src_pts, dst_pts):
    src = np.asarray(src_pts, dtype=float)
    dst = np.asarray(dst_pts, dtype=float)
    sc, dc = src.mean(axis=0), dst.mean(axis=0)
    H = (src - sc).T @ (dst - dc)
    U, _, Vt = np.linalg.svd(H)
    R = Vt.T @ U.T
    if np.linalg.det(R) < 0:
        Vt[-1, :] *= -1
        R = Vt.T @ U.T
    t = dc - R @ sc
    err = float(np.linalg.norm((src @ R.T + t) - dst, axis=1).max())
    return R, t, err


def apply_rigid_geom(geom, R: np.ndarray, t: np.ndarray):
    mat = [float(R[0, 0]), float(R[0, 1]), float(R[1, 0]), float(R[1, 1]), float(t[0]), float(t[1])]
    return affine_transform(geom, mat)


def inv_rigid(R: np.ndarray, t: np.ndarray):
    R_inv = R.T
    t_inv = -R_inv @ t
    return R_inv, t_inv


def drawing_to_polygon(d) -> Polygon | None:
    pts: list[tuple[float, float]] = []
    for it in d["items"]:
        op = it[0]
        if op == "re":
            r = it[1]
            return Polygon([
                (r.x0 / PT_PER_IN, r.y0 / PT_PER_IN),
                (r.x1 / PT_PER_IN, r.y0 / PT_PER_IN),
                (r.x1 / PT_PER_IN, r.y1 / PT_PER_IN),
                (r.x0 / PT_PER_IN, r.y1 / PT_PER_IN),
            ])
        elif op == "qu":
            q = it[1]
            return Polygon([
                (q.ul.x / PT_PER_IN, q.ul.y / PT_PER_IN),
                (q.ur.x / PT_PER_IN, q.ur.y / PT_PER_IN),
                (q.lr.x / PT_PER_IN, q.lr.y / PT_PER_IN),
                (q.ll.x / PT_PER_IN, q.ll.y / PT_PER_IN),
            ])
        elif op == "l":
            pts.append((it[1].x / PT_PER_IN, it[1].y / PT_PER_IN))
            pts.append((it[2].x / PT_PER_IN, it[2].y / PT_PER_IN))
        elif op == "c":
            p1, p2, p3, p4 = it[1], it[2], it[3], it[4]
            for k in range(9):
                tt = k / 8.0
                mt = 1.0 - tt
                x = (mt**3 * p1.x + 3 * mt**2 * tt * p2.x + 3 * mt * tt**2 * p3.x + tt**3 * p4.x) / PT_PER_IN
                y = (mt**3 * p1.y + 3 * mt**2 * tt * p2.y + 3 * mt * tt**2 * p3.y + tt**3 * p4.y) / PT_PER_IN
                pts.append((x, y))
    if len(pts) < 3:
        return None
    clean = [pts[0]]
    for p in pts[1:]:
        if math.hypot(p[0] - clean[-1][0], p[1] - clean[-1][1]) > 1e-4:
            clean.append(p)
    if len(clean) < 3:
        return None
    poly = make_valid(Polygon(clean))
    if isinstance(poly, Polygon):
        return poly
    if isinstance(poly, MultiPolygon):
        return max(poly.geoms, key=lambda g: g.area)
    return None


def iter_polygons(geom) -> list[Polygon]:
    if geom is None or geom.is_empty:
        return []
    if isinstance(geom, Polygon):
        return [geom]
    if hasattr(geom, "geoms"):
        out = []
        for g in geom.geoms:
            out.extend(iter_polygons(g))
        return out
    return []


# ---------------------------------------------------------------------------
# Stage 1: Extract Exact Frames & Zip-Tie Slots from Original .ai Files
# ---------------------------------------------------------------------------
def extract_shaft_pieces(orig_dir: Path) -> dict[int, list[ExtractedPiece]]:
    faces: dict[int, list[ExtractedPiece]] = {}
    for face_num in range(1, 7):
        ai_path = orig_dir / f"om obelisk - part {face_num}.ai"
        doc = pymupdf.open(ai_path)
        page = doc[0]
        is_3part = (face_num % 2 == 1)
        targets = (
            {"bot": CANON_3_BOT, "mid": CANON_3_MID, "top": CANON_3_TOP}
            if is_3part
            else {"bot": CANON_2_BOT, "top": CANON_2_TOP}
        )

        raw_pieces = []
        for d in page.get_drawings():
            if d.get("fill") == (1.0, 0.0, 0.0):
                pts = []
                for it in d["items"]:
                    if it[0] == "l":
                        pts.append((it[1].x / PT_PER_IN, it[1].y / PT_PER_IN))
                        pts.append((it[2].x / PT_PER_IN, it[2].y / PT_PER_IN))
                hull = MultiPoint(pts).convex_hull
                corners = list(hull.simplify(0.05).exterior.coords)[:-1]
                assert len(corners) == 4, f"Expected 4 corners in {ai_path}, got {len(corners)}"
                best = None
                for name, tgt in targets.items():
                    for perm in itertools.permutations(range(4)):
                        src = [corners[i] for i in perm]
                        R, t, err = fit_rigid_2d(src, tgt)
                        if best is None or err < best[0]:
                            best = (err, name, R, t)
                err, pname, R, t = best
                assert err < 0.005, f"Registration error {err:.4f} in on Part {face_num} {pname}"
                R_inv, t_inv = inv_rigid(R, t)
                canon_poly = Polygon(targets[pname])
                sheet_poly = apply_rigid_geom(canon_poly, R_inv, t_inv)
                raw_pieces.append((sheet_poly, pname, R, t, err))

        assert len(raw_pieces) == len(targets), f"Part {face_num}: expected {len(targets)} pieces"

        piece_slots: dict[str, list[Polygon]] = {p[1]: [] for p in raw_pieces}
        for d in page.get_drawings():
            r = d["rect"]
            w, h = (r.x1 - r.x0) / PT_PER_IN, (r.y1 - r.y0) / PT_PER_IN
            if 0.04 <= min(w, h) <= 0.14 and 0.14 <= max(w, h) <= 0.25:
                cx, cy = (r.x0 + r.x1) / (2 * PT_PER_IN), (r.y0 + r.y1) / (2 * PT_PER_IN)
                pt = Point(cx, cy)
                chosen = min(raw_pieces, key=lambda pc: pc[0].distance(pt))
                if chosen[0].exterior.distance(pt) < 0.55:
                    spoly = drawing_to_polygon(d)
                    if spoly is not None and spoly.area > 0.003:
                        piece_slots[chosen[1]].append(spoly)

        order = ["bot", "mid", "top"] if is_3part else ["bot", "top"]
        extracted = []
        for pname in order:
            sheet_poly, _, R, t, err = [p for p in raw_pieces if p[1] == pname][0]
            s_slots = piece_slots[pname]
            c_slots = [apply_rigid_geom(s, R, t) for s in s_slots]
            extracted.append(
                ExtractedPiece(
                    face_num=face_num,
                    piece_name=pname,
                    sheet_outer=sheet_poly,
                    canon_outer=Polygon(targets[pname]),
                    R_s2c=R,
                    t_s2c=t,
                    sheet_slots=s_slots,
                    canon_slots=c_slots,
                    reg_error=err,
                )
            )
        expected_slots = 70 if is_3part else 64
        got_slots = sum(len(ep.sheet_slots) for ep in extracted)
        assert got_slots == expected_slots, f"Part {face_num}: expected {expected_slots} slots, got {got_slots}"
        faces[face_num] = extracted
    return faces


def extract_top_cap(orig_dir: Path):
    """Extract 6 clean open-window pyramidion cap triangles (stripping Japanese lattice)."""
    doc = pymupdf.open(orig_dir / "om obelisk - top.ai")
    page = doc[0]
    raw_tris = []
    all_slots = []
    all_circles = []
    for d in page.get_drawings():
        r = d["rect"]
        w, h = (r.x1 - r.x0) / PT_PER_IN, (r.y1 - r.y0) / PT_PER_IN
        if max(w, h) > 5.0:
            pts = []
            for it in d["items"]:
                if it[0] == "l":
                    pts.append((it[1].x / PT_PER_IN, it[1].y / PT_PER_IN))
                    pts.append((it[2].x / PT_PER_IN, it[2].y / PT_PER_IN))
            hull = MultiPoint(pts).convex_hull
            raw_tris.append((hull, r.x0 / PT_PER_IN, r.y0 / PT_PER_IN))
        elif 0.50 <= w <= 0.62 and 0.50 <= h <= 0.62:
            cx, cy = (r.x0 + r.x1) / (2 * PT_PER_IN), (r.y0 + r.y1) / (2 * PT_PER_IN)
            all_circles.append(Point(cx, cy).buffer(w / 2.0, resolution=24))
        elif 0.04 <= min(w, h) <= 0.14 and 0.14 <= max(w, h) <= 0.25:
            spoly = drawing_to_polygon(d)
            if spoly is not None:
                all_slots.append(spoly)

    bottom_row = [t for t in raw_tris if t[2] > 20.0]
    bottom_row.sort(key=lambda x: x[1])
    selected = bottom_row[:6]
    assert len(selected) == 6

    canon_tri_pts = [(-TOP_SIDE_IN / 2.0, 0.0), (TOP_SIDE_IN / 2.0, 0.0), (0.0, CAP_SLANT_H_IN)]
    canon_tri = Polygon(canon_tri_pts)

    cap_pieces = []
    for idx, (hull, _, _) in enumerate(selected):
        coords = list(hull.simplify(0.02).exterior.coords)[:-1]
        best_tri = None
        for a, b, c in itertools.combinations(coords, 3):
            area2 = abs((b[0] - a[0]) * (c[1] - a[1]) - (c[0] - a[0]) * (b[1] - a[1]))
            if best_tri is None or area2 > best_tri[0]:
                best_tri = (area2, [a, b, c])
        tri_pts = best_tri[1]

        best = None
        for perm in itertools.permutations(range(3)):
            src = [tri_pts[i] for i in perm]
            R, t, err = fit_rigid_2d(src, canon_tri_pts)
            if best is None or err < best[0]:
                best = (err, R, t)
        err, R, t = best
        assert err < 0.08, f"Top tri {idx} reg err {err:.4f}"
        R_inv, t_inv = inv_rigid(R, t)
        sheet_tri = apply_rigid_geom(canon_tri, R_inv, t_inv)

        t_slots = [s for s in all_slots if hull.buffer(0.05).contains(s.centroid)]
        t_circs = [c for c in all_circles if hull.buffer(0.05).contains(c.centroid)]
        assert len(t_slots) == 9 and len(t_circs) == 1

        c_slots = [apply_rigid_geom(s, R, t) for s in t_slots]
        c_circ = apply_rigid_geom(t_circs[0], R, t)

        circ_y_min = c_circ.bounds[1]
        clip_box = Polygon([(-10, -10), (10, -10), (10, circ_y_min - 0.45), (-10, circ_y_min - 0.45)])
        c_window = canon_tri.buffer(-DEFAULT_FRAME_MARGIN_IN, join_style=2).intersection(clip_box)
        c_window = c_window.buffer(-0.12).buffer(0.12)
        s_window = apply_rigid_geom(c_window, R_inv, t_inv)

        cap_pieces.append({
            "index": idx + 1,
            "sheet_outer": sheet_tri,
            "canon_outer": canon_tri,
            "sheet_window": s_window,
            "canon_window": c_window,
            "sheet_slots": t_slots,
            "canon_slots": c_slots,
            "sheet_apex_circle": t_circs[0],
            "canon_apex_circle": c_circ,
            "R_s2c": R,
            "t_s2c": t,
        })
    return cap_pieces


def extract_bottom_plates(orig_dir: Path):
    doc = pymupdf.open(orig_dir / "om obelisk - bottom.ai")
    page = doc[0]
    outers, holes = [], []
    for d in page.get_drawings():
        poly = drawing_to_polygon(d)
        if poly is None or poly.area < 0.002:
            continue
        r = d["rect"]
        if max((r.x1 - r.x0) / PT_PER_IN, (r.y1 - r.y0) / PT_PER_IN) > 15.0:
            outers.append(poly)
        else:
            holes.append(poly)
    assert len(outers) == 2
    return [
        {"index": i + 1, "outer": hex_poly, "holes": [h for h in holes if hex_poly.contains(h.centroid)]}
        for i, hex_poly in enumerate(sorted(outers, key=lambda p: p.centroid.x))
    ]


# ---------------------------------------------------------------------------
# Stage 2: General SVG Loader, Multi-Mode Wrap, & Structural Bridge Solver
# ---------------------------------------------------------------------------
def load_and_clean_svg(svg_path: Path, cfg: dict):
    """Parse any filled SVG (<path>, <polygon>, <rect>, <circle>, <ellipse>) into cleaned inch geometry."""
    tree = ET.parse(svg_path)
    root = tree.getroot()
    polys = []

    for el in root.iter():
        tag = el.tag.split("}")[-1]
        if tag == "path" and "d" in el.attrib:
            fill = el.attrib.get("fill", "").strip().lower()
            if fill == "none":
                continue
            parsed = parse_path(el.attrib["d"])
            fill_rule = el.attrib.get("fill-rule", "nonzero").strip().lower()
            sub_polys = []
            for sp in parsed.continuous_subpaths():
                pts = []
                for seg in sp:
                    n_steps = max(2, min(8, int(seg.length() / 4.0) + 1))
                    for k in range(n_steps):
                        pt = seg.point(k / n_steps)
                        pts.append((pt.real, pt.imag))
                pts.append((sp[-1].end.real, sp[-1].end.imag))
                if len(pts) >= 3:
                    g = make_valid(Polygon(pts))
                    if not g.is_empty:
                        sub_polys.append(g)
            if not sub_polys:
                continue
            if fill_rule == "evenodd" or len(sub_polys) > 1:
                g_path = sub_polys[0]
                for g in sub_polys[1:]:
                    g_path = g_path.symmetric_difference(g)
                polys.append(make_valid(g_path))
            else:
                polys.append(sub_polys[0])
        elif tag == "circle":
            cx = float(el.attrib.get("cx", 0))
            cy = float(el.attrib.get("cy", 0))
            r = float(el.attrib.get("r", 0))
            if r > 0:
                polys.append(Point(cx, cy).buffer(r, resolution=32))
        elif tag == "rect":
            x = float(el.attrib.get("x", 0))
            y = float(el.attrib.get("y", 0))
            w = float(el.attrib.get("width", 0))
            h = float(el.attrib.get("height", 0))
            if w > 0 and h > 0:
                polys.append(Polygon([(x, y), (x + w, y), (x + w, y + h), (x, y + h)]))
        elif tag == "polygon" and "points" in el.attrib:
            raw = el.attrib["points"].replace(",", " ").split()
            pts = [(float(raw[i]), float(raw[i + 1])) for i in range(0, len(raw) - 1, 2)]
            if len(pts) >= 3:
                polys.append(make_valid(Polygon(pts)))

    assert polys, f"No drawable vector shapes found in {svg_path}"
    geom = make_valid(unary_union(polys))

    # Scale, orient, and position in physical inches
    minx, miny, maxx, maxy = geom.bounds
    cx, cy = (minx + maxx) / 2.0, (miny + maxy) / 2.0
    width_in = float(cfg.get("widthIn", 60.0))
    v_center_in = float(cfg.get("vCenterIn", 44.7))
    x_offset_in = float(cfg.get("xOffsetIn", 0.0))
    rot_deg = float(cfg.get("rotationDeg", 0.0))
    flip_x = bool(cfg.get("flipX", False))
    min_cutout_in = float(cfg.get("minCutoutIn", 0.08))

    scale_factor = width_in / max(1e-6, (maxx - minx))
    geom = shp_translate(geom, xoff=-cx, yoff=-cy)
    geom = shp_scale(geom, xfact=(-scale_factor if flip_x else scale_factor), yfact=-scale_factor, origin=(0, 0))
    if abs(rot_deg) > 1e-4:
        geom = shp_rotate(geom, rot_deg, origin=(0, 0))
    geom = shp_translate(geom, xoff=x_offset_in, yoff=v_center_in)

    # Optional artistic stroke thickening (positive values make woodcut ink strokes bolder)
    thicken_in = float(cfg.get("woodThickenIn", 0.0))
    if abs(thicken_in) > 1e-4:
        geom = make_valid(geom.buffer(thicken_in, join_style=1))

    # Laser-safe cleanup
    geom = make_valid(geom.buffer(0.03, join_style=1).buffer(-0.03, join_style=1))
    cleaned_polys = []
    for p in iter_polygons(geom):
        if p.area < 0.14 or p.buffer(-0.04).is_empty:
            continue
        kept_holes = []
        for ring in p.interiors:
            hp = Polygon(ring)
            if hp.area < 0.08 or hp.buffer(-min_cutout_in / 2.0).is_empty:
                continue
            kept_holes.append(list(ring.coords))
        cleaned_polys.append(make_valid(Polygon(p.exterior.coords, kept_holes)))

    cleaned = make_valid(unary_union(cleaned_polys))
    return make_valid(cleaned.simplify(0.008, preserve_topology=True))


def map_emblem_to_face(emblem_full, face_num: int, cfg: dict):
    """
    Map emblem onto canonical face `face_num` (1..6) using cfg['wrapMode']:
      - '6-face'        : full 360°+ periodic wrap around all 6 faces (supports overlap!)
      - '3-face-repeat' : wraps across 3 faces, repeated front & back
      - '1-face-repeat' : repeated identically on every single face
    """
    wrap_mode = cfg.get("wrapMode", "6-face")
    center_face = int(cfg.get("centerFace", 5))
    hw0 = BASE_SIDE_IN / 2.0
    slope = ((BASE_SIDE_IN - TOP_SIDE_IN) / 2.0) / FACE_SLANT_H_IN
    face_clip = Polygon([(-hw0 - 1.0, -1.0), (hw0 + 1.0, -1.0), (hw0 + 1.0, FACE_SLANT_H_IN + 1.0), (-hw0 - 1.0, FACE_SLANT_H_IN + 1.0)])

    if wrap_mode == "1-face-repeat":
        shifts = [0]
    elif wrap_mode == "3-face-repeat":
        base_shift = ((face_num - center_face + 1) % 3) - 1
        shifts = [base_shift]
    else:  # '6-face' (full 360°+ periodic cylindrical wrap with overlap)
        base_shift = ((face_num - center_face + 3) % 6) - 3
        shifts = [base_shift - 6, base_shift, base_shift + 6]

    wrapped_parts = []
    for shift_idx in shifts:
        a = 1.0
        b = 2.0 * shift_idx * slope
        d = 0.0
        e = 1.0
        xoff = -2.0 * shift_idx * hw0
        yoff = 0.0
        part = make_valid(affine_transform(emblem_full, [a, b, d, e, xoff, yoff])).intersection(face_clip)
        if not part.is_empty:
            wrapped_parts.append(part)

    return make_valid(unary_union(wrapped_parts)) if wrapped_parts else Polygon()


def make_artistic_bridge(p_anchor: Point, p_target: Point, bridge_w: float, curve_sign: float = 1.0) -> Polygon:
    """Create a gently curved, organic Bezier support rib with flared root anchors."""
    dx, dy = p_target.x - p_anchor.x, p_target.y - p_anchor.y
    L = math.hypot(dx, dy)
    if L < 1e-5:
        return Point(p_anchor).buffer(bridge_w / 2.0)
    ux, uy = dx / L, dy / L
    # Extend endpoints 0.18" into both wood anchors so the union is rock-solid
    p0 = np.array([p_anchor.x - ux * 0.18, p_anchor.y - uy * 0.18])
    p2 = np.array([p_target.x + ux * 0.18, p_target.y + uy * 0.18])
    # Bow midpoint gently perpendicular to chord for an organic flowing woodcut curve
    bow = min(0.85, 0.22 * L) * curve_sign
    nx, ny = -uy, ux
    p1 = (p0 + p2) * 0.5 + np.array([nx * bow, ny * bow])
    ts = np.linspace(0.0, 1.0, 16)[:, None]
    pts = (1 - ts) ** 2 * p0 + 2 * (1 - ts) * ts * p1 + ts**2 * p2
    rib = LineString(pts).buffer(bridge_w / 2.0, cap_style=1)
    # Subtle root flare disks at both endpoints for stress-free filleted wood joints
    flare_r = bridge_w * 0.68
    return make_valid(unary_union([rib, Point(p_anchor).buffer(flare_r), Point(p_target).buffer(flare_r)]))


def enforce_single_connected_wood(
    wood_geom, frame_poly: Polygon, outer_poly: Polygon, is_negative: bool, bridge_w: float, min_wood_in: float = 0.16, artistic_bridges: bool = True
) -> Polygon:
    """
    Guarantee EXACTLY 1 connected solid wood component anchored to frame_poly with zero
    floating islands and reinforced pinch points.
    """
    wood = make_valid(wood_geom)
    # Smooth out fragile razor needles (< 0.12" tip radius) while keeping frame crisp
    open_r = max(0.05, min(0.08, min_wood_in * 0.30))
    wood = make_valid(wood.buffer(-open_r, join_style=1).buffer(open_r, join_style=1))
    wood = make_valid(frame_poly.union(wood).intersection(outer_poly))

    # Reinforce any fragile pinch-points (thin wood necks < min_wood_in) so small pieces cannot break off!
    pinch_r = min_wood_in * 0.5
    if pinch_r >= 0.11:
        core = make_valid(wood.buffer(-pinch_r, join_style=1))
        core_comps = [p for p in iter_polygons(core) if p.area > 0.25]
        if len(core_comps) > 1:
            # Find the main frame-anchored core and add curved reinforcement ribs across any fragile necks!
            core_anchor = max(core_comps, key=lambda c: c.intersection(frame_poly).area)
            for idx_c, cc in enumerate([c for c in core_comps if c is not core_anchor]):
                pa, pt = nearest_points(core_anchor, cc)
                dist = pa.distance(pt)
                if dist < 4.5:
                    rib = make_artistic_bridge(pa, pt, max(bridge_w, min_wood_in * 1.15), 1.0 if idx_c % 2 == 0 else -1.0)
                    wood = make_valid(wood.union(rib).intersection(outer_poly))
                    core_anchor = make_valid(core_anchor.union(cc))

    bridge_idx = 0
    for _ in range(80):
        comps = [p for p in iter_polygons(wood) if p.area > 1e-4]
        if len(comps) <= 1:
            break
        anchor = max(comps, key=lambda c: c.intersection(frame_poly).area)
        others = [c for c in comps if c is not anchor]
        keep_others = [c for c in others if c.area >= MIN_ISLAND_AREA_IN2 and not c.buffer(-0.07).is_empty]
        if not keep_others:
            wood = anchor
            break
        keep_others.sort(key=lambda c: c.distance(anchor))
        target = keep_others[0]

        p_anchor, p_target = nearest_points(anchor, target)
        dx, dy = p_target.x - p_anchor.x, p_target.y - p_anchor.y
        L = math.hypot(dx, dy)
        sign = 1.0 if (bridge_idx % 2 == 0) else -1.0
        bridge_idx += 1

        if artistic_bridges:
            bridge = make_artistic_bridge(p_anchor, p_target, bridge_w, sign)
        elif L < 1e-5:
            bridge = Point(p_anchor).buffer(bridge_w / 2.0)
        else:
            ux, uy = dx / L, dy / L
            bridge = LineString([
                (p_anchor.x - ux * 0.15, p_anchor.y - uy * 0.15),
                (p_target.x + ux * 0.15, p_target.y + uy * 0.15),
            ]).buffer(bridge_w / 2.0, cap_style=1)

        bridges = [bridge]
        if target.area > 3.0 and L > 1e-5:
            ux, uy = dx / L, dy / L
            cx, cy = target.centroid.x, target.centroid.y
            ray = LineString([(cx, cy), (cx - ux * 40.0, cy - uy * 40.0)])
            hit_anchor = ray.intersection(anchor)
            hit_target_edge = ray.intersection(target.exterior)
            if not hit_anchor.is_empty and not hit_target_edge.is_empty:
                pa2, pt2 = nearest_points(hit_anchor, hit_target_edge)
                if 1e-5 < pa2.distance(pt2) < 6.0:
                    bridges.append(make_artistic_bridge(pa2, pt2, bridge_w, -sign) if artistic_bridges else LineString([pa2, pt2]).buffer(bridge_w / 2.0, cap_style=1))

        wood = make_valid(unary_union([anchor, *keep_others, *bridges]).intersection(outer_poly))

    # Gentle inner filleting on cutout corners when artistic_bridges is enabled (eliminates sharp stress risers!)
    if artistic_bridges:
        wood = make_valid(wood.buffer(0.05, join_style=1).buffer(-0.05, join_style=1).intersection(outer_poly))
        wood = make_valid(frame_poly.union(wood).intersection(outer_poly))

    final_comps = [p for p in iter_polygons(wood) if p.area > 0.01]
    assert len(final_comps) == 1, f"Expected 1 connected wood component, got {len(final_comps)}"
    main_poly = final_comps[0]
    cleaned_holes = [
        list(ring.coords)
        for ring in main_poly.interiors
        if Polygon(ring).area >= 0.10 and not Polygon(ring).buffer(-0.045).is_empty
    ]
    result = make_valid(Polygon(main_poly.exterior.coords, cleaned_holes))
    return max(result.geoms, key=lambda g: g.area) if isinstance(result, MultiPolygon) else result


def eval_cubic_2d(p0, p1, p2, p3, n: int = 40) -> np.ndarray:
    t = np.linspace(0.0, 1.0, n)[:, None]
    mt = 1.0 - t
    p0, p1, p2, p3 = map(lambda p: np.asarray(p, dtype=float), (p0, p1, p2, p3))
    return mt**3 * p0 + 3 * mt**2 * t * p1 + 3 * mt * t**2 * p2 + t**3 * p3


def make_tapered_curve_poly(pts: np.ndarray, widths: np.ndarray) -> Polygon:
    tangents = np.zeros_like(pts)
    tangents[0] = pts[1] - pts[0]
    tangents[-1] = pts[-1] - pts[-2]
    tangents[1:-1] = pts[2:] - pts[:-2]
    tangents /= np.maximum(np.linalg.norm(tangents, axis=1, keepdims=True), 1e-9)
    normals = np.column_stack([-tangents[:, 1], tangents[:, 0]])
    hw_arr = (widths * 0.5)[:, None]
    ring = np.vstack([pts + normals * hw_arr, (pts - normals * hw_arr)[::-1]])
    poly = make_valid(Polygon(ring))
    return max(poly.geoms, key=lambda g: g.area) if isinstance(poly, MultiPolygon) else poly


def build_cap_swirl_motif(v_top_win: float) -> Polygon:
    """
    Sculpt a flowing calligraphic S-flame & wave-vortex motif inside a pyramidion cap
    triangle's canonical window (base ~4.8" at v=0.75", narrowing to ~1.3" at v=v_top_win).
    Designed to read organically in BOTH Positive (solid wood swirl inside open glowing cap)
    and Negative (glowing rainbow swirl flame cut out of a mostly solid birch-wood cap!).
    """
    # Scale vertical coordinates cleanly to fit the exact window height [0.65, v_top_win]
    y0 = 0.65
    yh = v_top_win - y0

    def pt(u_in: float, frac_y: float) -> tuple[float, float]:
        return (u_in, y0 + frac_y * yh)

    # 1. Primary rising S-swirl flame sweeping from lower-left across center up to a curled apex tip
    p_main_1 = eval_cubic_2d(pt(-2.35, -0.04), pt(-1.65, 0.24), pt(1.45, 0.22), pt(0.95, 0.54), 40)
    p_main_2 = eval_cubic_2d(pt(0.95, 0.54), pt(0.55, 0.78), pt(-0.65, 0.80), pt(0.08, 0.98), 40)
    pts_main = np.vstack([p_main_1, p_main_2[1:]])
    s_main = np.linspace(0.0, 1.0, len(pts_main))
    # Bold flowing body swelling through the middle, tapering into the upper tip
    w_main = 0.92 * (1.0 - 0.55 * s_main) + 0.42 * np.sin(s_main * math.pi)
    main_flame = make_tapered_curve_poly(pts_main, w_main)

    # 2. Companion counter-curl wave sweeping from lower-right up-left to cradle the primary S-flame
    pts_sub = eval_cubic_2d(pt(2.20, -0.02), pt(1.55, 0.14), pt(-0.15, 0.12), pt(-0.95, 0.44), 36)
    s_sub = np.linspace(0.0, 1.0, len(pts_sub))
    w_sub = 0.62 * (1.0 - 0.52 * s_sub) + 0.25 * np.sin(s_sub * math.pi)
    sub_curl = make_tapered_curve_poly(pts_sub, w_sub)

    # 3. Upper-left rising crest wisp echoing the woodcut swirl curls
    pts_wisp = eval_cubic_2d(pt(-1.35, 0.48), pt(-0.75, 0.62), pt(-0.18, 0.68), pt(-0.52, 0.86), 28)
    s_wisp = np.linspace(0.0, 1.0, len(pts_wisp))
    w_wisp = 0.48 * np.sin(s_wisp * math.pi) + 0.20 * (1.0 - 0.5 * s_wisp)
    wisp_curl = make_tapered_curve_poly(pts_wisp, w_wisp)

    motif = make_valid(unary_union([main_flame, sub_curl, wisp_curl]))
    # Smooth corners slightly for clean laser cutting
    return make_valid(motif.buffer(0.04, join_style=1).buffer(-0.04, join_style=1))


def map_emblem_to_cap_face(emblem_full, face_num: int, cfg: dict):
    """
    Map the upper portion of `emblem_full` (v >= FACE_SLANT_H_IN) seamlessly onto
    Pyramidion Cap Triangle `face_num` (1..6) in cap-local coords (u, v_cap = v - 89.39").
    Uses exact tapered pyramidion width hw_cap(v_cap) = (TOP_SIDE_IN/2)*(1 - v_cap/CAP_SLANT_H_IN)
    so curves crossing v = 89.39" from Shaft Face `face_num` enter Cap Triangle `face_num`
    at the EXACT same horizontal coordinate `u`, and wrap seamlessly across all 6 cap slant edges!
    """
    center_face = int(cfg.get("centerFace", 5))
    hw_cap0 = TOP_SIDE_IN / 2.0
    slope_cap = hw_cap0 / CAP_SLANT_H_IN
    # Shift emblem down by FACE_SLANT_H_IN so v=89.39" aligns with v_cap=0!
    emblem_cap = shp_translate(emblem_full, xoff=0.0, yoff=-FACE_SLANT_H_IN)
    cap_clip = Polygon([(-hw_cap0 - 1.0, -0.5), (hw_cap0 + 1.0, -0.5), (hw_cap0 + 1.0, CAP_SLANT_H_IN + 0.5), (-hw_cap0 - 1.0, CAP_SLANT_H_IN + 0.5)])

    wrap_mode = cfg.get("wrapMode", "6-face")
    if wrap_mode == "1-face-repeat":
        shifts = [0]
    elif wrap_mode == "3-face-repeat":
        base_shift = ((face_num - center_face + 1) % 3) - 1
        shifts = [base_shift]
    else:
        base_shift = ((face_num - center_face + 3) % 6) - 3
        shifts = [base_shift - 6, base_shift, base_shift + 6]

    # Because cap circumference shrinks rapidly with v_cap, scale horizontal X proportionally
    # as it enters the pyramidion? Better: exact affine wrap per face keeps exact seam continuity
    # at v_cap = 0 with Shaft Face `face_num` AND across adjacent cap slant edges!
    # Wait: at v_cap = 0, shaft had u = X - 2*shift*hw(89.39) = X - 2*shift*hw_cap0!
    # As v_cap increases, hw_cap(v_cap) = hw_cap0 - slope_cap * v_cap, so:
    # u = X + 2*shift*slope_cap*v_cap - 2*shift*hw_cap0!
    # Wait: let's also scale X radially? No, in affine form, if a stroke in emblem_cap moves from
    # X0 at v_cap=0 toward smaller |X| as v_cap rises, it stays right on its face AND matches v_cap=0!
    wrapped = []
    for shift_idx in shifts:
        a = 1.0
        b = 2.0 * shift_idx * slope_cap
        d = 0.0
        e = 1.0
        xoff = -2.0 * shift_idx * hw_cap0
        yoff = 0.0
        part = make_valid(affine_transform(emblem_cap, [a, b, d, e, xoff, yoff])).intersection(cap_clip)
        if not part.is_empty:
            wrapped.append(part)
    return make_valid(unary_union(wrapped)) if wrapped else Polygon()


def build_variant_cap_pieces(cap_pieces: list[dict], emblem_full, variant: str, cfg: dict) -> list[dict]:
    """
    Build polarity-matched pyramidion cap triangles for a design:
      - topCapStyle == 'open'       : clean open-window triangles
      - topCapStyle == 'swirl'      : repeated sculpted S-flame motif on all 6 triangles
      - topCapStyle == 'continuous' : TRUE continuous continuation of `emblem_full` right across
                                      the v = 89.39" seam onto each individual Cap Triangle 1..6!
    """
    style = cfg.get("topCapStyle", "continuous")
    bridge_w = float(cfg.get("bridgeWidthIn", 0.28))
    min_wood_in = float(cfg.get("minWoodIn", 0.24))
    artistic_bridges = bool(cfg.get("artisticBridges", True))
    neg_wood_thicken = float(cfg.get("negWoodThickenIn", 0.0))

    built_caps = []
    for idx, cap in enumerate(cap_pieces):
        face_num = idx + 1
        outer = cap["canon_outer"]
        window = cap["canon_window"]
        frame = outer.difference(window)
        R_inv, t_inv = inv_rigid(cap["R_s2c"], cap["t_s2c"])

        if style == "open":
            canon_design_cuts = [window]
            wood_no_slots = frame
        else:
            if style == "continuous":
                motif = map_emblem_to_cap_face(emblem_full, face_num, cfg)
            else:
                motif = build_cap_swirl_motif(window.bounds[3])

            if variant == "positive":
                raw_wood = frame.union(motif.intersection(window))
                wood_no_slots = enforce_single_connected_wood(raw_wood, frame, outer, False, bridge_w, min_wood_in, artistic_bridges)
            else:
                inner_safe = window.buffer(-0.10, join_style=2)
                neg_motif = make_valid(motif.intersection(inner_safe))
                if neg_wood_thicken > 1e-4:
                    neg_motif = make_valid(neg_motif.buffer(-neg_wood_thicken * 0.5, join_style=1))
                wood_no_slots = enforce_single_connected_wood(outer.difference(neg_motif), frame, outer, True, bridge_w, min_wood_in, artistic_bridges)
            canon_design_cuts = [Polygon(ring) for ring in wood_no_slots.interiors]

        sheet_design_cuts = [apply_rigid_geom(c, R_inv, t_inv) for c in canon_design_cuts]
        all_holes = unary_union(canon_design_cuts + [cap["canon_apex_circle"], *cap["canon_slots"]])
        canon_wood_full = make_valid(outer.difference(all_holes))
        if isinstance(canon_wood_full, MultiPolygon):
            canon_wood_full = max(canon_wood_full.geoms, key=lambda g: g.area)

        built_caps.append({
            **cap,
            "face_num": face_num,
            "canon_wood_full": canon_wood_full,
            "canon_design_cuts": canon_design_cuts,
            "sheet_design_cuts": sheet_design_cuts,
        })
    return built_caps


def build_variant_piece(ep: ExtractedPiece, emblem_face, variant: str, cfg: dict) -> dict:
    frame_margin = float(cfg.get("frameMarginIn", DEFAULT_FRAME_MARGIN_IN))
    bridge_w = float(cfg.get("bridgeWidthIn", 0.24))
    min_wood_in = float(cfg.get("minWoodIn", 0.16))
    artistic_bridges = bool(cfg.get("artisticBridges", True))
    neg_wood_thicken = float(cfg.get("negWoodThickenIn", 0.0))

    outer = ep.canon_outer
    window = outer.buffer(-frame_margin, join_style=2)
    frame = outer.difference(window)

    for sl in ep.canon_slots:
        assert window.distance(sl) >= 0.12, (
            f"Face {ep.face_num} {ep.piece_name}: slot too close to design window ({window.distance(sl):.3f}\")"
        )

    emblem_in_win = make_valid(emblem_face.intersection(window))
    if variant == "positive":
        wood_no_slots = enforce_single_connected_wood(frame.union(emblem_in_win), frame, outer, False, bridge_w, min_wood_in, artistic_bridges)
    elif variant == "negative":
        # Optional negative-mode solid wood thickening (erodes cutout slits slightly so interior wood ribs are bolder!)
        neg_cut = make_valid(emblem_in_win.buffer(-neg_wood_thicken, join_style=1)) if neg_wood_thicken > 1e-4 else emblem_in_win
        wood_no_slots = enforce_single_connected_wood(outer.difference(neg_cut), frame, outer, True, bridge_w, min_wood_in, artistic_bridges)
    else:
        raise ValueError(variant)

    canon_design_cuts = [Polygon(ring) for ring in wood_no_slots.interiors]
    R_inv, t_inv = inv_rigid(ep.R_s2c, ep.t_s2c)
    sheet_design_cuts = [apply_rigid_geom(c, R_inv, t_inv) for c in canon_design_cuts]

    all_holes = unary_union(canon_design_cuts + ep.canon_slots) if (canon_design_cuts or ep.canon_slots) else None
    canon_wood_full = make_valid(outer.difference(all_holes)) if all_holes else outer
    if isinstance(canon_wood_full, MultiPolygon):
        canon_wood_full = max(canon_wood_full.geoms, key=lambda g: g.area)

    return {
        "piece": ep,
        "canon_wood_no_slots": wood_no_slots,
        "canon_wood_full": canon_wood_full,
        "canon_design_cuts": canon_design_cuts,
        "sheet_design_cuts": sheet_design_cuts,
        "sheet_outer": ep.sheet_outer,
        "sheet_slots": ep.sheet_slots,
    }


# ---------------------------------------------------------------------------
# Stage 3: Laser-Ready Vector Exporters (SVG, DXF, PDF at exact 48"x36")
# ---------------------------------------------------------------------------
def ring_to_svg_d(coords) -> str:
    pts = list(coords)
    if len(pts) < 2:
        return ""
    parts = [f"M {pts[0][0]:.4f},{pts[0][1]:.4f}"]
    parts.extend(f"L {x:.4f},{y:.4f}" for x, y in pts[1:])
    parts.append("Z")
    return " ".join(parts)


def poly_to_svg_paths(poly: Polygon) -> list[str]:
    return [ring_to_svg_d(poly.exterior.coords)] + [ring_to_svg_d(r.coords) for r in poly.interiors]


def export_sheet_svg(out_path: Path, outer_polys: list[Polygon], inner_cuts: list[Polygon], zip_slots: list[Polygon]):
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{SHEET_W_IN}in" height="{SHEET_H_IN}in" '
        f'viewBox="0 0 {SHEET_W_IN} {SHEET_H_IN}">',
        '  <!-- Laser Cut Layer Convention: Cut MAGENTA & GREEN first, RED outer perimeter last -->',
        '  <g id="ZIP_TIE_HOLES" fill="none" stroke="#FF00FF" stroke-width="0.002">',
    ]
    for p in zip_slots:
        for d in poly_to_svg_paths(p):
            lines.append(f'    <path d="{d}"/>')
    lines.append("  </g>")
    lines.append('  <g id="INNER_CUT" fill="none" stroke="#00CC00" stroke-width="0.002">')
    for p in inner_cuts:
        for d in poly_to_svg_paths(p):
            lines.append(f'    <path d="{d}"/>')
    lines.append("  </g>")
    lines.append('  <g id="OUTER_CUT" fill="none" stroke="#FF0000" stroke-width="0.002">')
    for p in outer_polys:
        for d in poly_to_svg_paths(p):
            lines.append(f'    <path d="{d}"/>')
    lines.append("  </g>")
    lines.append("</svg>")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(lines), encoding="utf-8")


def export_sheet_dxf(out_path: Path, outer_polys: list[Polygon], inner_cuts: list[Polygon], zip_slots: list[Polygon]):
    doc = ezdxf.new("R2010")
    doc.header["$INSUNITS"] = 1
    doc.layers.add("ZIP_TIE_HOLES", color=6)
    doc.layers.add("INNER_CUT", color=3)
    doc.layers.add("OUTER_CUT", color=1)
    msp = doc.modelspace()

    def add_poly(p: Polygon, layer: str):
        for ring in [p.exterior, *p.interiors]:
            pts = [(x, SHEET_H_IN - y) for x, y in ring.coords]
            if len(pts) >= 3:
                msp.add_lwpolyline(pts, close=True, dxfattribs={"layer": layer})

    for p in zip_slots:
        add_poly(p, "ZIP_TIE_HOLES")
    for p in inner_cuts:
        add_poly(p, "INNER_CUT")
    for p in outer_polys:
        add_poly(p, "OUTER_CUT")

    out_path.parent.mkdir(parents=True, exist_ok=True)
    doc.saveas(out_path)


def export_sheet_pdf(out_path: Path, outer_polys: list[Polygon], inner_cuts: list[Polygon], zip_slots: list[Polygon]):
    doc = pymupdf.open()
    page = doc.new_page(width=SHEET_W_IN * PT_PER_IN, height=SHEET_H_IN * PT_PER_IN)

    def draw_polys(polys: list[Polygon], color: tuple[float, float, float]):
        shape = page.new_shape()
        for p in polys:
            for ring in [p.exterior, *p.interiors]:
                pts = [pymupdf.Point(x * PT_PER_IN, y * PT_PER_IN) for x, y in ring.coords]
                if len(pts) >= 3:
                    shape.draw_polyline(pts)
        shape.finish(color=color, width=0.072, closePath=False)
        shape.commit()

    draw_polys(zip_slots, (1.0, 0.0, 1.0))
    draw_polys(inner_cuts, (0.0, 0.8, 0.0))
    draw_polys(outer_polys, (1.0, 0.0, 0.0))
    out_path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(out_path)
    doc.close()


def export_paper_templates(orig_dir: Path, paper_out_dir: Path):
    paper_files = [
        ("2 part paper.ai", "2-part-paper", 2),
        ("2 part paper bottom.ai", "2-part-paper-bottom", 2),
        ("2 part paper top.ai", "2-part-paper-top", 3),
        ("3 part paper bottom.ai", "3-part-paper-bottom", 2),
        ("3 part paper middle and top.ai", "3-part-paper-middle-and-top", 4),
        ("om obelisk - top paper.ai", "top-cap-paper", 16),
    ]
    for src_name, dst_stem, expected_count in paper_files:
        doc = pymupdf.open(orig_dir / src_name)
        polys, seen_centroids = [], []
        for d in doc[0].get_drawings():
            r = d["rect"]
            if ((r.x1 - r.x0) / PT_PER_IN) * ((r.y1 - r.y0) / PT_PER_IN) < 10.0:
                continue
            pts = []
            for it in d["items"]:
                if it[0] == "l":
                    pts.extend([(it[1].x / PT_PER_IN, it[1].y / PT_PER_IN), (it[2].x / PT_PER_IN, it[2].y / PT_PER_IN)])
                elif it[0] == "qu":
                    q = it[1]
                    pts.extend([(p.x / PT_PER_IN, p.y / PT_PER_IN) for p in (q.ul, q.ur, q.lr, q.ll)])
                elif it[0] == "re":
                    rr = it[1]
                    pts.extend([
                        (rr.x0 / PT_PER_IN, rr.y0 / PT_PER_IN), (rr.x1 / PT_PER_IN, rr.y0 / PT_PER_IN),
                        (rr.x1 / PT_PER_IN, rr.y1 / PT_PER_IN), (rr.x0 / PT_PER_IN, rr.y1 / PT_PER_IN),
                    ])
            if len(pts) < 3:
                continue
            p = MultiPoint(pts).convex_hull.simplify(0.02)
            if isinstance(p, Polygon) and p.area > 10.0:
                c = p.centroid
                if not any(c.distance(sc) < 0.1 for sc in seen_centroids):
                    seen_centroids.append(c)
                    polys.append(p)
        assert len(polys) == expected_count, f"{src_name}: expected {expected_count} shapes, got {len(polys)}"
        export_sheet_svg(paper_out_dir / f"{dst_stem}.svg", polys, [], [])
        export_sheet_dxf(paper_out_dir / f"{dst_stem}.dxf", polys, [], [])
        export_sheet_pdf(paper_out_dir / f"{dst_stem}.pdf", polys, [], [])


def compute_total_cut_length(polys: list[Polygon]) -> float:
    return sum(p.exterior.length + sum(LineString(r.coords).length for r in p.interiors) for p in polys)


def compute_original_cut_length(orig_dir: Path) -> float:
    total = 0.0
    for face_num in range(1, 7):
        doc = pymupdf.open(orig_dir / f"om obelisk - part {face_num}.ai")
        for d in doc[0].get_drawings():
            for it in d["items"]:
                if it[0] == "l":
                    total += math.hypot(it[2].x - it[1].x, it[2].y - it[1].y) / PT_PER_IN
                elif it[0] == "re":
                    r = it[1]
                    total += 2 * ((r.x1 - r.x0) + (r.y1 - r.y0)) / PT_PER_IN
                elif it[0] == "qu":
                    q = it[1]
                    pts = [q.ul, q.ur, q.lr, q.ll]
                    total += sum(math.hypot(pts[(i + 1) % 4].x - pts[i].x, pts[(i + 1) % 4].y - pts[i].y) for i in range(4)) / PT_PER_IN
                elif it[0] == "c":
                    p1, p2, p3, p4 = it[1], it[2], it[3], it[4]
                    prev = p1
                    for k in range(1, 5):
                        tt = k / 4.0
                        mt = 1 - tt
                        nx = mt**3 * p1.x + 3 * mt**2 * tt * p2.x + 3 * mt * tt**2 * p3.x + tt**3 * p4.x
                        ny = mt**3 * p1.y + 3 * mt**2 * tt * p2.y + 3 * mt * tt**2 * p3.y + tt**3 * p4.y
                        total += math.hypot(nx - prev.x, ny - prev.y) / PT_PER_IN
                        prev = pymupdf.Point(nx, ny)
    return total


# ---------------------------------------------------------------------------
# Stage 4: 2D Visual Previews
# ---------------------------------------------------------------------------
def render_unwrapped_comparison(design_title: str, pos_faces: dict, neg_faces: dict, pos_caps: list, neg_caps: list, out_path: Path):
    scale = 10.5
    gap_x = 12.2
    total_h_in = FACE_SLANT_H_IN + CAP_SLANT_H_IN + 1.0
    panel_w = int(6 * gap_x * scale)
    margin_x, margin_y, mid_gap = 40, 70, 70
    W = margin_x * 2 + panel_w * 2 + mid_gap
    H = margin_y * 2 + int(total_h_in * scale)

    img = Image.new("RGB", (W, H), (18, 20, 26))
    draw = ImageDraw.Draw(img)

    def rainbow_rgb(v_frac: float) -> tuple[int, int, int]:
        r, g, b = colorsys.hsv_to_rgb((v_frac * 0.95) % 1.0, 0.85, 1.0)
        return (int(r * 255), int(g * 255), int(b * 255))

    def draw_obelisk_set(faces_dict: dict, caps_list: list, x_start: int, title: str):
        draw.text((x_start + 10, 18), title, fill=(245, 245, 250))
        for fnum in range(1, 7):
            cx_in = (fnum - 0.5) * gap_x
            draw.text((x_start + cx_in * scale - 28, 44), f"Face/Cap {fnum}", fill=(170, 180, 200))

            def to_px(u, v):
                return (x_start + (cx_in + u) * scale, margin_y + (total_h_in - v) * scale)

            # 1. Draw shaft pieces (v in 0..89.39)
            for item in faces_dict[fnum]:
                ep = item["piece"]
                outer_px = [to_px(x, y) for x, y in ep.canon_outer.exterior.coords]
                draw.polygon(outer_px, fill=(214, 178, 128), outline=(140, 100, 60))
                for cut in item["canon_design_cuts"]:
                    col = rainbow_rgb(cut.centroid.y / total_h_in)
                    draw.polygon([to_px(x, y) for x, y in cut.exterior.coords], fill=col, outline=(255, 255, 255))
                    for ring in cut.interiors:
                        draw.polygon([to_px(x, y) for x, y in ring.coords], fill=(214, 178, 128), outline=(120, 85, 50))
                for sl in ep.canon_slots:
                    draw.polygon([to_px(x, y) for x, y in sl.exterior.coords], fill=(255, 60, 220))
                draw.line(outer_px, fill=(90, 60, 35), width=2)

            # 2. Draw matching Cap Triangle `fnum` directly on top of Shaft Face `fnum`!
            cap = caps_list[fnum - 1]
            v_off = FACE_SLANT_H_IN + 0.6
            c_outer_px = [to_px(x, y + v_off) for x, y in cap["canon_outer"].exterior.coords]
            draw.polygon(c_outer_px, fill=(214, 178, 128), outline=(140, 100, 60))
            for cut in cap["canon_design_cuts"]:
                col = rainbow_rgb((cut.centroid.y + v_off) / total_h_in)
                draw.polygon([to_px(x, y + v_off) for x, y in cut.exterior.coords], fill=col, outline=(255, 255, 255))
                for ring in cut.interiors:
                    draw.polygon([to_px(x, y + v_off) for x, y in ring.coords], fill=(214, 178, 128), outline=(120, 85, 50))
            # Apex circle + slots
            draw.polygon([to_px(x, y + v_off) for x, y in cap["canon_apex_circle"].exterior.coords], fill=(255, 60, 220))
            for sl in cap["canon_slots"]:
                draw.polygon([to_px(x, y + v_off) for x, y in sl.exterior.coords], fill=(255, 60, 220))
            draw.line(c_outer_px, fill=(90, 60, 35), width=2)

    safe_title = design_title.encode("ascii", "ignore").decode("ascii")
    draw_obelisk_set(pos_faces, pos_caps, margin_x, f"{safe_title} | POSITIVE - Solid Wood Swirl / Glowing Open Background")
    draw_obelisk_set(neg_faces, neg_caps, margin_x + panel_w + mid_gap, f"{safe_title} | NEGATIVE - Glowing Cutout Swirl / Solid Wood Panels")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_path)


def render_sheet_contact(title: str, sheets: list[tuple[str, list[Polygon], list[Polygon], list[Polygon]]], out_path: Path):
    s = 12.0
    cw, ch = int(SHEET_W_IN * s), int(SHEET_H_IN * s)
    pad = 24
    cols, rows = 3, 2
    W = pad + cols * (cw + pad)
    H = 50 + pad + rows * (ch + pad + 24)
    img = Image.new("RGB", (W, H), (245, 246, 248))
    draw = ImageDraw.Draw(img)
    safe_title = title.encode("ascii", "ignore").decode("ascii")
    draw.text((pad, 14), f"{safe_title} - 48\" x 36\" Laser Cut Sheets (Red=Outer, Green=Inner Cut, Magenta=Zip-Tie Slots)", fill=(20, 20, 25))

    for idx, (label, outers, inners, slots) in enumerate(sheets):
        r, c = divmod(idx, cols)
        ox = pad + c * (cw + pad)
        oy = 50 + pad + r * (ch + pad + 24)
        draw.rectangle([ox, oy, ox + cw, oy + ch], fill=(255, 255, 255), outline=(180, 185, 195), width=2)
        draw.text((ox + 6, oy - 18), label, fill=(40, 45, 55))

        def draw_list(polys, color, w=1):
            for p in polys:
                for ring in [p.exterior, *p.interiors]:
                    pts = [(ox + x * s, oy + y * s) for x, y in ring.coords]
                    if len(pts) >= 2:
                        draw.line(pts, fill=color, width=w)

        draw_list(inners, (0, 175, 0), w=1)
        draw_list(slots, (220, 0, 220), w=1)
        draw_list(outers, (225, 20, 20), w=2)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_path)


# ---------------------------------------------------------------------------
# Stage 5: True-Scale 3D Assembly (GLB with Rainbow LED Interior + STL)
# ---------------------------------------------------------------------------
def extrude_polygon_2d(poly: Polygon, thickness: float) -> tuple[np.ndarray, np.ndarray]:
    rings_2d, ring_end_indices, all_pts = [], [], []

    def clean_ring(coords, ccw: bool):
        pts = list(coords)[:-1]
        dedup = []
        for p in pts:
            if not dedup or math.hypot(p[0] - dedup[-1][0], p[1] - dedup[-1][1]) > 1e-6:
                dedup.append(p)
        if len(dedup) >= 2 and math.hypot(dedup[0][0] - dedup[-1][0], dedup[0][1] - dedup[-1][1]) < 1e-6:
            dedup.pop()
        if len(dedup) < 3:
            return []
        area = sum(dedup[i][0] * dedup[(i + 1) % len(dedup)][1] - dedup[(i + 1) % len(dedup)][0] * dedup[i][1] for i in range(len(dedup)))
        if (area > 0) != ccw:
            dedup.reverse()
        return dedup

    ext = clean_ring(poly.exterior.coords, ccw=True)
    if len(ext) < 3:
        return np.zeros((0, 3)), np.zeros((0, 3), dtype=np.int64)
    all_pts.extend(ext)
    rings_2d.append(ext)
    ring_end_indices.append(len(all_pts))

    for hole in poly.interiors:
        h = clean_ring(hole.coords, ccw=False)
        if len(h) >= 3:
            all_pts.extend(h)
            rings_2d.append(h)
            ring_end_indices.append(len(all_pts))

    pts_arr = np.asarray(all_pts, dtype=np.float64)
    tri_idx = mapbox_earcut.triangulate_float64(pts_arr, np.asarray(ring_end_indices, dtype=np.uint32)).reshape(-1, 3)

    n = len(all_pts)
    verts = np.vstack([np.column_stack([pts_arr, np.zeros(n)]), np.column_stack([pts_arr, np.full(n, -thickness)])])
    f_front = tri_idx.astype(np.int64)
    f_back = (tri_idx[:, ::-1] + n).astype(np.int64)

    side_faces = []
    offset = 0
    for ring in rings_2d:
        m = len(ring)
        for i in range(m):
            i0, i1 = offset + i, offset + (i + 1) % m
            side_faces.append([i0, i0 + n, i1 + n])
            side_faces.append([i0, i1 + n, i1])
        offset += m

    return verts, np.vstack([f_front, f_back, np.asarray(side_faces, dtype=np.int64)])


def map_uvw_to_obelisk_3d(uvw: np.ndarray, P0: np.ndarray, t_u: np.ndarray, t_v: np.ndarray, n_out: np.ndarray) -> np.ndarray:
    return P0[None, :] + uvw[:, 0:1] * t_u[None, :] + uvw[:, 1:2] * t_v[None, :] + uvw[:, 2:3] * n_out[None, :]


def z_up_in_to_gltf_m(pts_in: np.ndarray) -> np.ndarray:
    m = pts_in * IN_TO_M
    return np.column_stack([m[:, 0], m[:, 2], -m[:, 1]])


def make_birch_texture(size: int = 512) -> Image.Image:
    rng = np.random.default_rng(42)
    y = np.linspace(0, 1, size)[:, None]
    x = np.linspace(0, 1, size)[None, :]
    grain = np.clip(
        0.5
        + 0.25 * np.sin(2 * math.pi * (x * 14.0 + 0.35 * np.sin(2 * math.pi * y * 2.0)))
        + 0.15 * np.sin(2 * math.pi * (x * 31.0 + 0.15 * np.cos(2 * math.pi * y * 3.0)))
        + 0.10 * rng.normal(0, 0.35, (size, size)),
        0.0,
        1.0,
    )
    return Image.fromarray(
        np.stack([(196 + 34 * grain).astype(np.uint8), (158 + 32 * grain).astype(np.uint8), (110 + 26 * grain).astype(np.uint8)], axis=-1),
        mode="RGB",
    )


def make_rainbow_diffuser_texture(width: int = 512, height: int = 1024) -> Image.Image:
    arr = np.zeros((height, width, 3), dtype=np.uint8)
    rng = np.random.default_rng(7)
    paper_noise = rng.normal(0.0, 0.025, (height, width))
    for j in range(height):
        v_frac = 1.0 - j / (height - 1)
        for i in range(width):
            u_frac = i / width
            hue = (v_frac * 1.15 + u_frac * 0.35) % 1.0
            sat = 0.85 + 0.10 * math.sin(v_frac * math.pi)
            val = float(np.clip(0.96 + paper_noise[j, i], 0.80, 1.0))
            r, g, b = colorsys.hsv_to_rgb(hue, sat, val)
            arr[j, i] = (int(r * 255), int(g * 255), int(b * 255))
    return Image.fromarray(arr, mode="RGB")


def inject_led_core_rotation_animation(glb_bytes: bytes, target_node_name: str) -> bytes:
    magic, version, _ = struct.unpack_from("<4sII", glb_bytes, 0)
    assert magic == b"glTF" and version == 2
    json_len, json_type = struct.unpack_from("<II", glb_bytes, 12)
    assert json_type == 0x4E4F534A
    gltf = json.loads(glb_bytes[20 : 20 + json_len].decode("utf-8"))
    bin_off = 20 + json_len
    bin_len, bin_type = struct.unpack_from("<II", glb_bytes, bin_off)
    assert bin_type == 0x004E4942
    bin_data = bytearray(glb_bytes[bin_off + 8 : bin_off + 8 + bin_len])

    node_idx = next((i for i, n in enumerate(gltf.get("nodes", [])) if n.get("name") == target_node_name), None)
    if node_idx is None:
        return glb_bytes

    times = np.array([0.0, 2.0, 4.0, 6.0, 8.0], dtype=np.float32)
    angles = [0.0, math.pi / 2, math.pi, 3 * math.pi / 2, 2 * math.pi]
    quats = np.array([[0.0, math.sin(a / 2), 0.0, math.cos(a / 2)] for a in angles], dtype=np.float32)

    while len(bin_data) % 4 != 0:
        bin_data.append(0)
    t_offset = len(bin_data)
    bin_data.extend(times.tobytes())
    q_offset = len(bin_data)
    bin_data.extend(quats.tobytes())
    while len(bin_data) % 4 != 0:
        bin_data.append(0)

    gltf["buffers"][0]["byteLength"] = len(bin_data)
    bv_t = len(gltf["bufferViews"])
    gltf["bufferViews"].append({"buffer": 0, "byteOffset": t_offset, "byteLength": len(times.tobytes())})
    bv_q = len(gltf["bufferViews"])
    gltf["bufferViews"].append({"buffer": 0, "byteOffset": q_offset, "byteLength": len(quats.tobytes())})

    acc_t = len(gltf["accessors"])
    gltf["accessors"].append({"bufferView": bv_t, "componentType": 5126, "count": len(times), "type": "SCALAR", "min": [0.0], "max": [8.0]})
    acc_q = len(gltf["accessors"])
    gltf["accessors"].append({"bufferView": bv_q, "componentType": 5126, "count": len(quats), "type": "VEC4"})

    gltf.setdefault("animations", []).append({
        "name": "RainbowLedCycle",
        "channels": [{"sampler": 0, "target": {"node": node_idx, "path": "rotation"}}],
        "samplers": [{"input": acc_t, "interpolation": "LINEAR", "output": acc_q}],
    })

    json_bytes = json.dumps(gltf, separators=(",", ":")).encode("utf-8")
    while len(json_bytes) % 4 != 0:
        json_bytes += b" "

    new_total = 12 + 8 + len(json_bytes) + 8 + len(bin_data)
    out = bytearray()
    out.extend(struct.pack("<4sII", b"glTF", 2, new_total))
    out.extend(struct.pack("<II", len(json_bytes), 0x4E4F534A))
    out.extend(json_bytes)
    out.extend(struct.pack("<II", len(bin_data), 0x004E4942))
    out.extend(bin_data)
    return bytes(out)


def build_3d_models(
    design_id: str,
    variant_name: str,
    variant_faces: dict,
    cap_pieces: list[dict],
    bottom_plates: list[dict],
    thickness_in: float,
    models_dir: Path,
    birch_img: Image.Image,
    rainbow_img: Image.Image,
):
    wood_meshes_in = []
    paper_verts_list, paper_faces_list, paper_uvs_list = [], [], []
    paper_v_offset = 0
    z_hat = np.array([0.0, 0.0, 1.0])

    for face_num in range(1, 7):
        theta = math.radians((face_num - 1) * 60.0)
        n_rad = np.array([math.cos(theta), math.sin(theta), 0.0])
        t_u = np.array([-math.sin(theta), math.cos(theta), 0.0])
        t_v = (-(R_APOTHEM_BOT - R_APOTHEM_TOP) / FACE_SLANT_H_IN) * n_rad + (H_SHAFT_IN / FACE_SLANT_H_IN) * z_hat
        n_out = np.cross(t_u, t_v)
        n_out /= np.linalg.norm(n_out)
        P0 = R_APOTHEM_BOT * n_rad

        for item in variant_faces[face_num]:
            uvw, f_idx = extrude_polygon_2d(item["canon_wood_full"], thickness_in)
            if len(uvw) > 0:
                wood_meshes_in.append(trimesh.Trimesh(vertices=map_uvw_to_obelisk_3d(uvw, P0, t_u, t_v, n_out), faces=f_idx, process=False))

            paper_poly = item["piece"].canon_outer.buffer(-PAPER_INSET_IN, join_style=2)
            p_arr = np.asarray(list(paper_poly.exterior.coords)[:-1], dtype=np.float64)
            p_tris = mapbox_earcut.triangulate_float64(p_arr, np.asarray([len(p_arr)], dtype=np.uint32)).reshape(-1, 3)
            p_3d = map_uvw_to_obelisk_3d(np.column_stack([p_arr, np.full(len(p_arr), -(thickness_in + 0.025))]), P0, t_u, t_v, n_out)
            u_uv = (face_num - 1 + (p_arr[:, 0] / np.maximum(1.0, 2.0 * np.vectorize(half_width)(p_arr[:, 1])) + 0.5)) / 6.0
            v_uv = np.clip(p_3d[:, 2] / H_TOTAL_IN, 0.0, 1.0)
            paper_verts_list.append(p_3d)
            paper_faces_list.append(p_tris.astype(np.int64) + paper_v_offset)
            paper_uvs_list.append(np.column_stack([u_uv, v_uv]))
            paper_v_offset += len(p_3d)

    for idx, cap in enumerate(cap_pieces):
        theta = math.radians(idx * 60.0)
        n_rad = np.array([math.cos(theta), math.sin(theta), 0.0])
        t_u = np.array([-math.sin(theta), math.cos(theta), 0.0])
        t_v_cap = (-R_APOTHEM_TOP / CAP_SLANT_H_IN) * n_rad + (H_CAP_IN / CAP_SLANT_H_IN) * z_hat
        n_cap = np.cross(t_u, t_v_cap)
        n_cap /= np.linalg.norm(n_cap)
        P_cap0 = R_APOTHEM_TOP * n_rad + H_SHAFT_IN * z_hat

        cap_wood = cap["canon_wood_full"]
        uvw, f_idx = extrude_polygon_2d(cap_wood, thickness_in)
        wood_meshes_in.append(trimesh.Trimesh(vertices=map_uvw_to_obelisk_3d(uvw, P_cap0, t_u, t_v_cap, n_cap), faces=f_idx, process=False))

        paper_cap = cap["canon_window"].buffer(0.28, join_style=2).intersection(cap["canon_outer"].buffer(-0.35, join_style=2))
        p_arr = np.asarray(list(paper_cap.exterior.coords)[:-1], dtype=np.float64)
        p_tris = mapbox_earcut.triangulate_float64(p_arr, np.asarray([len(p_arr)], dtype=np.uint32)).reshape(-1, 3)
        p_3d = map_uvw_to_obelisk_3d(np.column_stack([p_arr, np.full(len(p_arr), -(thickness_in + 0.025))]), P_cap0, t_u, t_v_cap, n_cap)
        paper_verts_list.append(p_3d)
        paper_faces_list.append(p_tris.astype(np.int64) + paper_v_offset)
        paper_uvs_list.append(np.column_stack([np.full(len(p_3d), (idx + 0.5) / 6.0), np.clip(p_3d[:, 2] / H_TOTAL_IN, 0.0, 1.0)]))
        paper_v_offset += len(p_3d)

    bplate = bottom_plates[0]
    bcx, bcy = bplate["outer"].centroid.x, bplate["outer"].centroid.y
    hex_wood = make_valid(shp_translate(bplate["outer"], -bcx, -bcy).difference(unary_union([shp_translate(h, -bcx, -bcy) for h in bplate["holes"]])))
    if isinstance(hex_wood, MultiPolygon):
        hex_wood = max(hex_wood.geoms, key=lambda g: g.area)
    uvw_b, f_b = extrude_polygon_2d(hex_wood, thickness_in)
    wood_meshes_in.append(trimesh.Trimesh(vertices=np.column_stack([uvw_b[:, 0], uvw_b[:, 1], uvw_b[:, 2] + thickness_in + 0.25]), faces=f_b, process=False))

    wood_combined_in = trimesh.util.concatenate(wood_meshes_in)

    stl_mesh = wood_combined_in.copy()
    stl_mesh.apply_scale(IN_TO_MM)
    stl_path = models_dir / f"{design_id}-{variant_name}.stl"
    stl_path.parent.mkdir(parents=True, exist_ok=True)
    stl_mesh.export(stl_path)

    wood_gltf_verts = z_up_in_to_gltf_m(wood_combined_in.vertices)
    wood_uv = np.column_stack([(wood_gltf_verts[:, 0] + wood_gltf_verts[:, 2]) * 1.4, wood_gltf_verts[:, 1] * 1.4])
    wood_mat = trimesh.visual.material.PBRMaterial(name="BirchPlywood", baseColorTexture=birch_img, roughnessFactor=0.72, metallicFactor=0.0)
    wood_mesh_gltf = trimesh.Trimesh(vertices=wood_gltf_verts, faces=wood_combined_in.faces, visual=trimesh.visual.TextureVisuals(uv=wood_uv, material=wood_mat), process=False)

    paper_verts_gltf = z_up_in_to_gltf_m(np.vstack(paper_verts_list))
    paper_mat = trimesh.visual.material.PBRMaterial(
        name="RainbowDiffuserPaper", baseColorTexture=rainbow_img, emissiveTexture=rainbow_img,
        emissiveFactor=[1.0, 1.0, 1.0], roughnessFactor=0.88, metallicFactor=0.0, doubleSided=True,
    )
    paper_mesh_gltf = trimesh.Trimesh(
        vertices=paper_verts_gltf, faces=np.vstack(paper_faces_list),
        visual=trimesh.visual.TextureVisuals(uv=np.vstack(paper_uvs_list), material=paper_mat), process=False,
    )

    led_cyl = trimesh.creation.cylinder(radius=1.4 * IN_TO_M, height=(H_SHAFT_IN - 6.0) * IN_TO_M, sections=24)
    led_cyl.apply_transform(trimesh.transformations.rotation_matrix(-math.pi / 2.0, [1, 0, 0]))
    led_cyl.apply_translation([0.0, (H_SHAFT_IN / 2.0) * IN_TO_M, 0.0])
    lv = led_cyl.vertices
    led_mat = trimesh.visual.material.PBRMaterial(
        name="RainbowLedCore", baseColorTexture=rainbow_img, emissiveTexture=rainbow_img,
        emissiveFactor=[1.0, 1.0, 1.0], roughnessFactor=0.3, metallicFactor=0.0,
    )
    led_cyl.visual = trimesh.visual.TextureVisuals(
        uv=np.column_stack([(np.arctan2(lv[:, 2], lv[:, 0]) / (2 * math.pi)) % 1.0, np.clip(lv[:, 1] / (H_TOTAL_IN * IN_TO_M), 0.0, 1.0)]),
        material=led_mat,
    )

    scene = trimesh.Scene()
    scene.add_geometry(wood_mesh_gltf, node_name="ObeliskWoodShell", geom_name="ObeliskWoodShell")
    scene.add_geometry(paper_mesh_gltf, node_name="RainbowDiffuserPaper", geom_name="RainbowDiffuserPaper")
    scene.add_geometry(led_cyl, node_name="RainbowLedCore", geom_name="RainbowLedCore")

    glb_path = models_dir / f"{design_id}-{variant_name}.glb"
    glb_path.write_bytes(inject_led_core_rotation_animation(scene.export(file_type="glb"), "RainbowLedCore"))
    return {
        "glb": f"models/{glb_path.name}",
        "stl": f"models/{stl_path.name}",
        "woodTriangles": int(len(wood_combined_in.faces)),
        "bboxIn": [round(float(v), 2) for v in (wood_combined_in.bounds[1] - wood_combined_in.bounds[0])],
    }


# ---------------------------------------------------------------------------
# Main CLI Entrypoint
# ---------------------------------------------------------------------------
def main():
    parser = argparse.ArgumentParser(description="Single-source-of-truth builder for Hexagonal LED Obelisk v2.")
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parent.parent)
    parser.add_argument("--config", type=Path, default=None, help="Path to designs.json (default: <root>/designs.json)")
    parser.add_argument("--design", type=str, default=None, help="Rebuild only a specific design ID from designs.json")
    parser.add_argument("--thickness", type=float, default=None, help="Override plywood thickness in inches")
    args = parser.parse_args()

    root = args.root
    cfg_path = args.config or (root / "designs.json")
    config = json.loads(cfg_path.read_text(encoding="utf-8"))

    thickness_in = args.thickness if args.thickness is not None else float(config.get("woodThicknessIn", 0.25))
    orig_dir = root / "original"
    cut_dir = root / "cut-files"
    models_dir = root / "models"
    previews_dir = root / "previews"
    manifest_path = root / "build-manifest.json"

    print("1) Extracting exact framing & zip-tie slots from original/*.ai...")
    shaft_faces = extract_shaft_pieces(orig_dir)
    cap_pieces = extract_top_cap(orig_dir)
    bottom_plates = extract_bottom_plates(orig_dir)
    orig_cut_len = compute_original_cut_length(orig_dir)
    max_err = max(ep.reg_error for eps in shaft_faces.values() for ep in eps)
    print(f"   15 shaft pieces (max err: {max_err:.4f}\"), 6 cap triangles, 2 base hexagons.")

    # Export shared parts (top-cap, bottom, paper templates)
    print("2) Exporting shared top cap, bottom hexagons, & paper templates...")
    cap_outers = [c["sheet_outer"] for c in cap_pieces]
    cap_inners = [c["sheet_window"] for c in cap_pieces]
    cap_slots = [s for c in cap_pieces for s in c["sheet_slots"]] + [c["sheet_apex_circle"] for c in cap_pieces]
    export_sheet_svg(cut_dir / "shared" / "top-cap.svg", cap_outers, cap_inners, cap_slots)
    export_sheet_dxf(cut_dir / "shared" / "top-cap.dxf", cap_outers, cap_inners, cap_slots)
    export_sheet_pdf(cut_dir / "shared" / "top-cap.pdf", cap_outers, cap_inners, cap_slots)

    bot_outers = [p["outer"] for p in bottom_plates]
    bot_holes = [h for p in bottom_plates for h in p["holes"]]
    export_sheet_svg(cut_dir / "shared" / "bottom.svg", bot_outers, [], bot_holes)
    export_sheet_dxf(cut_dir / "shared" / "bottom.dxf", bot_outers, [], bot_holes)
    export_sheet_pdf(cut_dir / "shared" / "bottom.pdf", bot_outers, [], bot_holes)
    export_paper_templates(orig_dir, cut_dir / "shared" / "paper")

    # Pre-generate shared textures once for fast multi-design 3D builds
    birch_img = make_birch_texture(512)
    rainbow_img = make_rainbow_diffuser_texture(512, 1024)

    # Preserve previously built entries in build-manifest.json if running --design <single>
    existing_designs = {}
    if args.design and manifest_path.exists():
        prev = json.loads(manifest_path.read_text(encoding="utf-8"))
        for entry in prev.get("designs", []):
            existing_designs[entry["id"]] = entry

    selected_cfgs = config["designs"]
    if args.design:
        selected_cfgs = [d for d in selected_cfgs if d["id"] == args.design]
        assert selected_cfgs, f"Design ID '{args.design}' not found in {cfg_path}"

    build_id = str(int(time.time()))
    manifest_designs = []

    for dcfg in config["designs"]:
        did = dcfg["id"]
        if args.design and did != args.design:
            if did in existing_designs:
                manifest_designs.append(existing_designs[did])
            continue

        svg_path = root / dcfg["svg"]
        print(f"\n=== Building design '{did}' ({dcfg['name']}) from {dcfg['svg']} ===")
        emblem = load_and_clean_svg(svg_path, dcfg)
        eb = emblem.bounds
        emblem_w, emblem_h = eb[2] - eb[0], eb[3] - eb[1]
        print(f"   Emblem bounds: {emblem_w:.2f}\" W x {emblem_h:.2f}\" H (v = {eb[1]:.1f}\"..{eb[3]:.1f}\", mode={dcfg.get('wrapMode', '6-face')})")

        variants_data = {}
        variants_caps = {}
        variant_stats = {}
        for variant in ["positive", "negative"]:
            v_faces = {}
            sheet_contact_items = []
            total_cut_len = 0.0
            for face_num in range(1, 7):
                emblem_face = map_emblem_to_face(emblem, face_num, dcfg)
                built_pieces = [build_variant_piece(ep, emblem_face, variant, dcfg) for ep in shaft_faces[face_num]]
                v_faces[face_num] = built_pieces

                outers = [b["sheet_outer"] for b in built_pieces]
                inners = [c for b in built_pieces for c in b["sheet_design_cuts"]]
                slots = [s for b in built_pieces for s in b["sheet_slots"]]
                total_cut_len += compute_total_cut_length(outers) + compute_total_cut_length(inners) + compute_total_cut_length(slots)

                base_out = cut_dir / did / variant
                export_sheet_svg(base_out / "svg" / f"part-{face_num}.svg", outers, inners, slots)
                export_sheet_dxf(base_out / "dxf" / f"part-{face_num}.dxf", outers, inners, slots)
                export_sheet_pdf(base_out / "pdf" / f"part-{face_num}.pdf", outers, inners, slots)
                sheet_contact_items.append((f"Part {face_num} ({'3-piece' if face_num % 2 else '2-piece'})", outers, inners, slots))

            # Build & export polarity-matched pyramidion top cap triangles right into cut-files/<id>/<variant>/
            variant_caps = build_variant_cap_pieces(cap_pieces, emblem, variant, dcfg)
            variants_caps[variant] = variant_caps
            vcap_outers = [c["sheet_outer"] for c in variant_caps]
            vcap_inners = [cut for c in variant_caps for cut in c["sheet_design_cuts"]]
            vcap_slots = [s for c in variant_caps for s in c["sheet_slots"]] + [c["sheet_apex_circle"] for c in variant_caps]
            base_out = cut_dir / did / variant
            export_sheet_svg(base_out / "svg" / "top-cap.svg", vcap_outers, vcap_inners, vcap_slots)
            export_sheet_dxf(base_out / "dxf" / "top-cap.dxf", vcap_outers, vcap_inners, vcap_slots)
            export_sheet_pdf(base_out / "pdf" / "top-cap.pdf", vcap_outers, vcap_inners, vcap_slots)

            savings_pct = (1.0 - total_cut_len / orig_cut_len) * 100.0
            print(f"   {variant.upper()}: 15/15 shaft + 6/6 cap pieces 1-piece connected | cut={total_cut_len:.0f}\" ({savings_pct:.1f}% savings)")
            contact_rel = f"previews/{did}-cut-sheets-{variant}.png"
            render_sheet_contact(f"{dcfg['name']} - {variant.upper()}", sheet_contact_items, root / contact_rel)
            variants_data[variant] = v_faces

            model_info = build_3d_models(did, variant, v_faces, variant_caps, bottom_plates, thickness_in, models_dir, birch_img, rainbow_img)
            variant_stats[variant] = {
                **model_info,
                "cutLengthIn": round(total_cut_len, 1),
                "savingsPct": round(savings_pct, 1),
                "cutSheetPreview": contact_rel,
                "cutDir": f"cut-files/{did}/{variant}",
            }

        unwrapped_rel = f"previews/{did}-unwrapped-comparison.png"
        render_unwrapped_comparison(dcfg["name"], variants_data["positive"], variants_data["negative"], variants_caps["positive"], variants_caps["negative"], root / unwrapped_rel)

        manifest_designs.append({
            "id": did,
            "name": dcfg["name"],
            "description": dcfg.get("description", ""),
            "svg": dcfg["svg"],
            "wrapMode": dcfg.get("wrapMode", "6-face"),
            "centerFace": int(dcfg.get("centerFace", 5)),
            "emblemWidthIn": round(emblem_w, 2),
            "emblemHeightIn": round(emblem_h, 2),
            "vMinIn": round(eb[1], 1),
            "vMaxIn": round(eb[3], 1),
            "unwrappedPreview": unwrapped_rel,
            "variants": variant_stats,
        })

    manifest = {
        "buildId": build_id,
        "woodThicknessIn": thickness_in,
        "obeliskHeightIn": round(H_TOTAL_IN, 2),
        "originalCutLengthIn": round(orig_cut_len, 1),
        "defaultDesign": config.get("defaultDesign", manifest_designs[0]["id"]),
        "designs": manifest_designs,
    }
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(f"\nDONE! Wrote {manifest_path.name} (buildId={build_id}) with {len(manifest_designs)} design(s).")


if __name__ == "__main__":
    main()
