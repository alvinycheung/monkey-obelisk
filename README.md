# Monkey Obelisk — Hexagonal LED Obelisk v2

Open-source, laser-cuttable **8 ft 4 in** hexagonal obelisk designed for zip-tie assembly, glued translucent paper light diffusion, and internal rainbow-fading LEDs.

![3D Interactive Rainbow LED Preview — Positive vs Negative](previews/3d-viewer-render.png)

This repository includes the original 15-sheet Adobe Illustrator framing archive (`original/`), preserves its exact structural framing, staggered panel seams, zip-tie slot geometry, and paper diffuser sizing, strips out the time-consuming Japanese asanoha lattice, and wraps the sculpted 360°+ reinforced swirl emblem (`assets/swirl-360.svg`) seamlessly across all 6 faces in both **Positive** and **Negative** laser-cut variants — along with true-scale 3D models (`.glb`, `.stl`) and an interactive Three.js rainbow-LED 3D viewer.

![Unwrapped 6-Face Positive vs Negative Comparison](previews/swirl-unwrapped-comparison.png)

---

## Specifications & Dimensions

| Property | Measurement |
| --- | --- |
| **Overall Assembled Height** | **100.2"** (~8 ft 4.2 in / 2.545 m) |
| **Shaft Vertical Height** | 89.31" (89.39" face slant height) |
| **Pyramidion Cap Height** | 10.89" (12.34" face slant height) |
| **Base Footprint (Regular Hexagon)** | 10.936" per side · 18.94" flat-to-flat · 21.87" vertex-to-vertex |
| **Top of Shaft (Regular Hexagon)** | 6.693" per side · 11.59" flat-to-flat · 13.39" vertex-to-vertex |
| **Laser Sheet Bed Size** | **48" × 36"** (exact 1:1 physical units across SVG, DXF, and PDF) |
| **Recommended Sheet Stock** | 1/4" (6 mm) or 3/16" (5 mm) birch plywood (default 3D extrusion: `0.25"`) |
| **Perimeter Border Margin** | `0.75"` solid wood frame around all cutouts |
| **Zip-Tie Slots** | `0.177" × 0.053"` (4.5 mm × 1.35 mm) — 70 per 3-part face, 64 per 2-part face, 9 per cap triangle, 18 per hex base |
| **Paper Diffuser Inset** | `~0.44"` from outer wood edge (glues cleanly onto the `0.75"` frame without covering zip-tie slots) |

### Structural Architecture (Staggered Brick-Like Seams)

To fit an 8.3-foot obelisk onto standard 48" × 36" laser sheets without creating a weak horizontal hinge around the middle, the 6 shaft faces alternate between **3-piece** and **2-piece** cuts with angled diagonal seams:

- **Odd Faces (`Part 1`, `Part 3`, `Part 5`) — 3 pieces each:** Bottom (~27.4"), Middle (~44.7"), Top (~21.1").
- **Even Faces (`Part 2`, `Part 4`, `Part 6`) — 2 pieces each:** Lower (~45.6"), Upper (~45.6").
- **Top Pyramidion Cap (`top-cap`):** 6 identical open-window triangles (`6.693"` base × `12.337"` slant height) with zip-tie slots along all three edges and a `0.556"` apex vent/rigging hole.
- **Bottom Base / Internal Baffle (`bottom`):** 2 regular hexagons (`10.936"` side) with a `3.94"` center pass-through hole (for LED wiring/conduit/mast) and three `0.67"` stake/mounting holes.

---

## Positive vs. Negative Variants & Cut-Time Savings

Both variants scale `assets/emblem.svg` to **`60.0" wide × 84.0" tall`** (filling `v = 2.7"` to `86.7"` of the `89.39"` shaft) and wrap it seamlessly **360°+ across all 6 faces** — centered on Face 5 with the outer left & right curls wrapping all the way around to interlock on Face 2. Every cut piece is programmatically verified to be **1-piece structurally connected** (zero detached floating wood islands) with laser-safe minimums (`>= 0.08"` cutout width, `>= 0.16"` wood webs, `0.24"` stencil bridges where needed).

| Variant | What Stays Wood | What Glows (Cut Out) | Total Shaft Cut Path | Savings vs. Original Lattice |
| --- | --- | --- | --- | --- |
| **Original Om + Lattice** | Frame + Om + asanoha web | Thousands of lattice triangles | `21,780"` | — |
| **Positive (`cut-files/positive/`)** | Frame + monumental swirling emblem strokes | Background windows + giant central tunnel + brushstroke slits | `4,036"` | **81.5% less cutting** |
| **Negative (`cut-files/negative/`)** | Frame + shaft panels + bridged tunnel center & woodcut ribs | Monumental swirling emblem woodcut strokes | `3,392"` | **84.4% less cutting** |

---

## Repository Layout (Single Source of Truth)

Everything is driven from **`designs.json`** via `scripts/generate_obelisk.py`. Both the laser cut files (`cut-files/<design-id>/`) and the live 3D viewer (`viewer/index.html`, via `build-manifest.json`) stay 100% in sync from that single config.

```text
v2/
├── designs.json                    # Single source of truth: SVGs, wrap modes, scales, laser tolerances
├── build-manifest.json             # Auto-generated metadata + cache-busted paths read by viewer/index.html
├── README.md                       # This documentation & build guide
├── assets/
│   └── emblem.svg                  # Source vector SVGs (drop new SVGs here)
├── original/                       # Unmodified 15 original .ai files from obelisk-cut-files.zip
├── scripts/
│   └── generate_obelisk.py         # Reproducible uv Python pipeline (laser cuts + 3D GLB/STL + previews)
├── cut-files/
│   ├── <design-id>/                # Per-design laser cut sheets (e.g., cut-files/swirl/)
│   │   ├── positive/{svg,dxf,pdf}/ # 48"×36" sheets: solid wood emblem, glowing open windows
│   │   └── negative/{svg,dxf,pdf}/ # 48"×36" sheets: glowing cutout emblem, solid wood panels
│   └── shared/                     # Common parts shared across every design
│       ├── top-cap.{svg,dxf,pdf}   # 6 clean open-window pyramidion cap triangles (no lattice)
│       ├── bottom.{svg,dxf,pdf}    # 2 hexagonal base/baffle plates
│       └── paper/                  # Paper diffuser templates (SVG/DXF/PDF converted from original .ai)
├── models/
│   ├── <design-id>-positive.glb    # 3D PBR model (birch wood + backlit rainbow diffuser + animated LED core)
│   ├── <design-id>-negative.glb    # 3D PBR model (birch wood + backlit rainbow diffuser + animated LED core)
│   ├── <design-id>-positive.stl    # Watertight wood mesh (mm) for CAD or scale 3D printing
│   └── <design-id>-negative.stl    # Watertight wood mesh (mm) for CAD or scale 3D printing
├── previews/
│   ├── <design-id>-unwrapped-comparison.png
│   ├── <design-id>-cut-sheets-positive.png
│   └── <design-id>-cut-sheets-negative.png
└── viewer/
    └── index.html                  # Manifest-driven Three.js 3D viewer (auto-loads all designs + live Reload)
```

---

## Adding New Designs or Tweaking Existing Ones

1. Drop a new `.svg` file into `assets/` (or edit an existing entry in **`designs.json`**).
2. Add/update its entry in **`designs.json`** (supports `wrapMode`: `"6-face"` for 360°+ overlap, `"3-face-repeat"`, or `"1-face-repeat"`, plus `widthIn`, `vCenterIn`, `centerFace`, `rotationDeg`, `flipX`, `bridgeWidthIn`, etc.).
3. Rebuild (takes ~6 seconds):
   ```bash
   # Rebuild all designs in designs.json
   uv run scripts/generate_obelisk.py

   # Or fast-rebuild just one design
   uv run scripts/generate_obelisk.py --design swirl
   ```
4. Click **↻ Reload** in the top-left of the 3D viewer (`http://127.0.0.1:8080/viewer/`) — it automatically pulls the fresh `build-manifest.json`, switches designs via the dropdown, and cache-busts the updated `.glb` models.

---

## Laser-Cutting Instructions

All sheets in `cut-files/` are laid out at exact **1:1 scale on a 48" × 36" artboard**. Choose **either** `cut-files/positive/` **or** `cut-files/negative/` for the 6 shaft sheets, plus the shared cap, base, and paper sheets in `cut-files/shared/`.

### Layer & Cut Order Convention

Configure your laser cutter (LightBurn, Epilog, Boss, Universal, or Illustrator print driver) to cut internal paths **before** outer perimeters so pieces cannot shift:

1. **Magenta (`#FF00FF` / layer `ZIP_TIE_HOLES`)** — Cut first: zip-tie slots & mounting holes.
2. **Green (`#00CC00` / layer `INNER_CUT`)** — Cut second: emblem & open-window cutouts.
3. **Red (`#FF0000` / layer `OUTER_CUT`)** — Cut last: outer panel perimeters.

### Bill of Materials (Per Obelisk)

- **Wood (`48" × 36"` plywood sheets):**
  - 6 sheets for `part-1` through `part-6` (Positive or Negative)
  - 1 sheet for `shared/top-cap` (6 triangles; fits in ~half a sheet)
  - 1 sheet for `shared/bottom` (2 hexagonal plates)
- **Diffuser Paper (`48" × 36"` translucent vellum, heavy rice paper, or Tyvek/shoji paper):**
  - 3× `2-part-paper` sets (for Faces 2, 4, 6)
  - 3× `3-part-paper-bottom` + `3-part-paper-middle-and-top` sets (for Faces 1, 3, 5)
  - 6× trapezoids from `top-cap-paper` (sheet contains 16)
- **Hardware & Lighting:**
  - ~250–300 heavy-duty 4"–6" zip ties (4 mm wide, fitting the `0.177" × 0.053"` slots)
  - Wood glue or spray adhesive (for gluing diffuser paper to the interior side of each wood piece)
  - Addressable RGB/RGBW LED strips (e.g., WS2812B / SK6812) mounted on a central core mast/PVC pipe through the `3.94"` base center hole, driven by WLED / microcontroller for rainbow fading.

---

## Physical Assembly Guide

1. **Dry-fit & label pieces** as they come off the laser bed (`Face 1 bot/mid/top` through `Face 6 bot/top`).
2. **Glue diffuser paper to the back (interior face) of each wood piece** *before* zip-tying:
   - Align each paper cutout centered on its matching wood piece. The paper is inset `~0.44"` from the outer wood edges so it overlaps the `0.75"` wood border for strong glue contact while leaving every zip-tie slot completely unobstructed.
   - Glue the 6 `top-cap-paper` trapezoids onto the backs of the 6 `top-cap` triangles (below the `0.556"` apex circle).
3. **Assemble each of the 6 vertical faces** by zip-tying the diagonal horizontal seams (`bot → mid → top` on odd faces; `bot → top` on even faces), keeping zip-tie heads tucked on the inside.
4. **Mount the LED core & base:** Fasten the central LED mast/strip column through the `3.94"` center hole in `bottom` (use the second hexagon as an upper/mid internal baffle or spare base).
5. **Join the 6 faces around the hexagonal base:** Zip-tie Faces `1 → 2 → 3 → 4 → 5 → 6 → 1` along their vertical seams and tie the bottom edges to the base hexagon. The staggered horizontal seams lock the hexagonal shaft rigid.
6. **Attach the pyramidion cap:** Zip-tie the 6 `top-cap` triangles together along their slant edges and tie their bases to the top slots of Faces 1–6.

---

## Viewing the 3D Rainbow-LED Obelisks

### Interactive 3D Web Viewer (Recommended)

Because browsers block loading local `.glb` files over `file://`, start a local static server from the repository root:

```bash
python3 -m http.server 8080
```

Then open **http://localhost:8080/viewer/** in your browser:
- Compare **Positive** and **Negative** side-by-side or individually.
- Switch between live animated rainbow LED patterns (**Rainbow Wave**, **Spiral Flow**, **Spectrum Fade**, **Aurora Pulse**), adjust brightness & speed, and switch between **Night**, **Dusk**, and **Workshop** lighting.
- Drag the **Layer Split** slider to inspect the wood shell, glued paper diffuser layer, and internal LED core separately.

### Standalone 3D Files

- **macOS Quick Look / Blender / Three.js:** Open `models/obelisk-positive.glb` or `models/obelisk-negative.glb` directly (scale: 1 unit = 1 meter, Y-up, with birch wood texture, backlit rainbow emissive paper diffuser, and animated internal LED core).
- **CAD / 3D Printing a Scale Miniature:** Open `models/obelisk-positive.stl` or `models/obelisk-negative.stl` (units: millimeters, Z-up; scale to e.g. `10%` in your slicer for a ~10-inch tabletop test print).

---

## Regenerating Cut Files & 3D Models

All outputs are deterministically generated from `original/*.ai` and `assets/emblem.svg` via `uv`:

```bash
# Default 0.25" (1/4") plywood thickness for 3D models
uv run scripts/generate_obelisk.py

# Custom plywood thickness (e.g. 0.1875" for 3/16" or 0.125" for 1/8")
uv run scripts/generate_obelisk.py --thickness 0.1875
```

---

## License

Released under the [MIT License](LICENSE).

