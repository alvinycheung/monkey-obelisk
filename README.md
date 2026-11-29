# Monkey Obelisk

An open-source, laser-cuttable **8 ft 4 in** hexagonal LED obelisk built from birch plywood, zip ties, glued translucent diffuser paper, and internal rainbow-fading LEDs.

Everything in this repo is ready to **cut immediately** (48" × 36" laser sheets in SVG, DXF, and Illustrator-editable PDF) **or customize** with your own SVG artwork in ~6 seconds from a single config file (`designs.json`).

![Monkey Obelisk 3D Rainbow LED Viewer — Front View](previews/3d-viewer-render.png)

---

## What You Get When You Run This Repo

### 1. Interactive 3D Rainbow-LED Web Viewer (`viewer/`)
Orbit the assembled 8 ft 4 in obelisk in real time, compare **Positive** vs. **Negative** side-by-side, switch rainbow LED animations, inspect the sculpted 360° back wrap and continuous pyramidion cap flow, and pull apart the physical layers (**birch wood shell → glued paper diffuser → internal LED core**).

| Back 360° Sculpted Wrap (`?cam=back`) | Continuous Pyramidion Cap (`?cam=top`) |
| --- | --- |
| ![Back 360° Sculpted Wrap](previews/3d-viewer-back-overlap.png) | ![Continuous Pyramidion Cap Close-Up](previews/3d-viewer-top-cap.png) |

![Workshop Lighting + Exploded 3-Layer View](previews/3d-viewer-workshop-split.png)

### 2. Laser-Ready 48" × 36" Cut Files — Positive & Negative (`cut-files/`)
Every panel keeps the original obelisk's outer edges, staggered brick-like horizontal seams, and `0.177" × 0.053"` zip-tie slots while stripping out the slow Japanese asanoha lattice (**~80% faster laser cutting**). Every single piece is automatically verified as **1-piece structurally connected** with thickened woodcut lines and curved filleted supports so fragile fingers don't snap off during handling or transport.

<!-- AUTO:DESIGN_PREVIEWS:START -->
![Unwrapped 6-Face Positive vs Negative Comparison](previews/swirl-unwrapped-comparison.png)

| Positive 48" × 36" Sheets (Solid Wood Emblem · Glowing Open Windows) | Negative 48" × 36" Sheets (Glowing Cutout Emblem · Solid Wood Panels) |
| --- | --- |
| ![Positive 48x36 Laser Cut Sheets](previews/swirl-cut-sheets-positive.png) | ![Negative 48x36 Laser Cut Sheets](previews/swirl-cut-sheets-negative.png) |
<!-- AUTO:DESIGN_PREVIEWS:END -->

### 3. True-Scale 3D Models (`models/`)
- **`.glb` (glTF 2.0):** Opens directly in **Windows 3D Viewer**, **macOS Quick Look**, **Blender**, or Three.js — includes birch wood texture, backlit rainbow emissive diffuser paper, and an animated internal LED core.
- **`.stl`:** Watertight millimeter mesh of the wood shell for CAD inspection or 3D-printing a tabletop scale miniature (e.g., scale to `10%` in your slicer for a ~10-inch desk model).

---

## Quick Start: Run the 3D Viewer on Your Computer

You do **not** need to build anything to view the 3D obelisks or cut the laser sheets — all cut files and 3D models are already committed in the repo.

### Step 1: Download the Repo

**Option A — Using Git (Windows, macOS, Linux):**
```bash
git clone https://github.com/alvinycheung/monkey-obelisk.git
cd monkey-obelisk
```

**Option B — No Git installed?**
Click the green **Code** button on GitHub → **Download ZIP**, unzip it, and open a terminal inside the unzipped `monkey-obelisk` folder.

---

### Step 2: Launch the Interactive 3D Viewer

Browsers block loading local `.glb` files directly via double-clicking (`file://`), so start a tiny local web server from the repo folder:

#### Windows (PowerShell or Command Prompt)
```powershell
# If Python is installed from python.org / Microsoft Store:
py -m http.server 8080

# (Alternative if `py` isn't found:)
python -m http.server 8080

# (Alternative if you have Node.js instead of Python:)
npx serve -l 8080 .
```

#### macOS & Linux (Terminal)
```bash
python3 -m http.server 8080
```

Then open your web browser and go to:

> **http://localhost:8080/viewer/**

*(Press `Ctrl + C` in the terminal window whenever you want to stop the server.)*

---

## Quick Start: Customize or Add Your Own SVG Design

Everything (laser cut SVGs/DXFs/PDFs, 3D GLB/STL models, and the 3D viewer) is driven from **one file: [`designs.json`](designs.json)**.

### 1. Install `uv` (one-time, automatically installs Python + all packages)

- **Windows (PowerShell):**
  ```powershell
  powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
  ```
  *(Close and reopen PowerShell after installing.)*
- **macOS & Linux:**
  ```bash
  curl -LsSf https://astral.sh/uv/install.sh | sh
  ```

### 2. Drop in an SVG & Edit `designs.json`

1. Put any filled vector `.svg` file into `assets/` (for example `assets/my-design.svg`).
2. Add a block to `designs.json` (choose `"wrapMode"`: `"6-face"` for a full 360°+ wrap, `"3-face-repeat"` for front & back, or `"1-face-repeat"` for every face):
   ```json
   {
     "id": "my-design",
     "name": "My Custom Obelisk",
     "description": "Custom 360° wraparound design.",
     "svg": "assets/my-design.svg",
     "wrapMode": "6-face",
     "widthIn": 60.0,
     "vCenterIn": 44.7,
     "centerFace": 5,
     "frameMarginIn": 0.75,
     "bridgeWidthIn": 0.30,
     "minCutoutIn": 0.10,
     "minWoodIn": 0.24,
     "artisticBridges": true
   }
   ```
3. Run the generator (takes ~6 seconds per design):
   ```bash
   # Build all designs in designs.json
   uv run scripts/generate_obelisk.py

   # Fast-rebuild just one design
   uv run scripts/generate_obelisk.py --design swirl

   # Custom plywood thickness for 3D models (default is 0.25" = 1/4")
   uv run scripts/generate_obelisk.py --thickness 0.1875
   ```
4. Click **↻ Reload** in the top-left corner of the 3D viewer (`http://localhost:8080/viewer/`) — your new design appears in the **Design** dropdown immediately with cache-busted 3D models and updated cut stats.

*(To tweak the custom 360° sculpted back-wrap curves on the default swirl design, edit `scripts/sculpt_swirl_360.py` and run `uv run scripts/sculpt_swirl_360.py` before running `generate_obelisk.py`.)*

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
| **Recommended Plywood** | 1/4" (6 mm) or 3/16" (5 mm) birch plywood |
| **Solid Perimeter Frame** | `0.75"` border around all cutouts |
| **Zip-Tie Slots** | `0.177" × 0.053"` (4.5 mm × 1.35 mm) — 70 per 3-part face, 64 per 2-part face, 9 per cap triangle, 18 per hex base |
| **Paper Diffuser Inset** | `~0.44"` from outer wood edge (glues onto the `0.75"` frame without blocking zip-tie slots) |

### Cut-Time Savings vs. Original Japanese Lattice

<!-- AUTO:CUT_SAVINGS_TABLE:START -->
| Design / Variant | Layout & Style | Total Shaft Cut Path | Savings vs. Original |
| --- | --- | --- | --- |
| **Original Om + Lattice (`original/`)** | Frame + Om + asanoha geometric web | `21,780"` | — |
| **Swirl 360° Sculpted & Reinforced — Positive (`cut-files/swirl/positive/`)** | Solid wood emblem · glowing open windows (`78.08" × 95.3"`, `6-face`) | `4,429"` | **79.7% less cutting** |
| **Swirl 360° Sculpted & Reinforced — Negative (`cut-files/swirl/negative/`)** | Glowing cutout emblem · solid wood panels (`78.08" × 95.3"`, `6-face`) | `4,023"` | **81.5% less cutting** |
| **Swirl (Original Raw Overlap) — Positive (`cut-files/swirl-raw/positive/`)** | Solid wood emblem · glowing open windows (`60.0" × 83.96"`, `6-face`) | `4,037"` | **81.5% less cutting** |
| **Swirl (Original Raw Overlap) — Negative (`cut-files/swirl-raw/negative/`)** | Glowing cutout emblem · solid wood panels (`60.0" × 83.96"`, `6-face`) | `3,388"` | **84.4% less cutting** |
<!-- AUTO:CUT_SAVINGS_TABLE:END -->

---

## Laser-Cutting & Physical Assembly Guide

### Laser Layer & Cut Order Convention

All sheets in `cut-files/` are at exact **1:1 scale on a 48" × 36" bed** (SVG for LightBurn/Inkscape, DXF for CAD/lasers, PDF for Adobe Illustrator). Set your laser cutter to cut internal paths **before** outer perimeters so wood pieces cannot shift:

1. **Magenta (`#FF00FF` / `ZIP_TIE_HOLES`)** — Cut first: zip-tie slots & mounting holes.
2. **Green (`#00CC00` / `INNER_CUT`)** — Cut second: emblem & open-window cutouts.
3. **Red (`#FF0000` / `OUTER_CUT`)** — Cut last: outer panel perimeters.

### Materials Needed (Per Obelisk)

- **Wood (`48" × 36"` plywood sheets):**
  - 6 sheets for `part-1` through `part-6` + 1 sheet for the polarity-matched swirled `top-cap` (choose either `cut-files/swirl/positive/` or `cut-files/swirl/negative/`; a plain open-window cap is also available in `cut-files/shared/top-cap`)
  - 1 sheet for `cut-files/shared/bottom` (2 hexagonal base/baffle plates)
- **Diffuser Paper (`48" × 36"` translucent vellum, heavy shoji/rice paper, or Tyvek):**
  - 3× `2-part-paper` sets (`cut-files/shared/paper/` — for even Faces 2, 4, 6)
  - 3× `3-part-paper-bottom` + `3-part-paper-middle-and-top` sets (for odd Faces 1, 3, 5)
  - 6× trapezoids from `top-cap-paper`
- **Hardware & Lighting:**
  - ~250–300 standard 4"–6" zip ties (4 mm wide)
  - Wood glue or spray adhesive (for gluing paper behind the wood panels)
  - Addressable RGB/RGBW LED strips (e.g., WS2812B / SK6812 + WLED controller) mounted on a central mast/PVC pipe passing through the `3.94"` base center hole

### Step-by-Step Assembly

1. **Label pieces** off the laser bed (`Face 1 bot/mid/top` through `Face 6 bot/top`). Odd faces (1, 3, 5) have 3 pieces and even faces (2, 4, 6) have 2 pieces — this staggers the horizontal seams like brickwork so the 8 ft tower locks rigid.
2. **Glue diffuser paper to the back (interior) of each wood piece *before* zip-tying.** The paper templates are inset `~0.44"` from the outer wood edge so they overlap the `0.75"` solid wood border for strong glue contact without blocking any zip-tie slots.
3. **Zip-tie each vertical face together** along its diagonal horizontal seams (tuck zip-tie heads inside).
4. **Mount the LED mast** through the `3.94"` center hole in `bottom` (the second hexagon serves as an internal baffle or spare base).
5. **Zip-tie all 6 faces around the hexagon** (`1 → 2 → 3 → 4 → 5 → 6 → 1`) and tie the bottom edges to the hexagonal base plate.
6. **Attach the pyramidion cap:** Label the 6 `top-cap` triangles `Cap 1` through `Cap 6` left-to-right off the laser sheet (each triangle continues the unique swirl curves rising out of its matching shaft face!). Glue `top-cap-paper` behind their windows, zip-tie `Cap 1 → 2 → 3 → 4 → 5 → 6 → 1` along their slant edges, and tie each cap base onto the matching top edge of Faces 1–6.

---

## Repository Structure

```text
monkey-obelisk/
├── designs.json                    # Single source of truth for all designs & laser parameters
├── build-manifest.json             # Auto-generated metadata read by viewer/index.html
├── README.md                       # This guide
├── LICENSE                         # MIT License
├── assets/
│   ├── swirl-360.svg               # Sculpted 360°+ reinforced swirl master SVG (default)
│   └── emblem.svg                  # Original source emblem SVG
├── original/                       # Unmodified 15 original .ai framing & paper templates
├── scripts/
│   ├── generate_obelisk.py         # Main uv pipeline (laser cuts + 3D GLB/STL + previews)
│   └── sculpt_swirl_360.py         # Generates sculpted seamless back-wrap swirl-360.svg
├── cut-files/
│   ├── swirl/                      # Default sculpted & reinforced design (positive & negative)
│   ├── swirl-raw/                  # Baseline un-sculpted overlap comparison
│   └── shared/                     # Open-window top cap, hexagonal base plates, & paper templates
├── models/                         # Assembled 3D .glb (rainbow backlit) & .stl meshes
├── previews/                       # 3D viewer renders, unwrapped comparisons, & cut-sheet contact sheets
├── .agents/skills/update-readme/   # Reusable agent skill & script to refresh 3D screenshots + sync README
├── tests/
│   └── test_update_readme.py       # Unit, fault-injection, integration, & E2E tests for update-readme
└── viewer/
    └── index.html                  # Interactive Three.js 3D rainbow-LED viewer
```

---

## License

Released under the [MIT License](LICENSE).
