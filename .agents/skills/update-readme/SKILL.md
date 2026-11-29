---
name: update-readme
version: 1.2.0
description: |
  Refresh all Monkey Obelisk 3D showcase screenshots, sync README.md metrics and
  preview galleries from build-manifest.json, visually inspect every rendered
  image, verify all links and cross-platform instructions (Windows/macOS/Linux),
  and optionally commit/release to GitHub. Use when the user asks to update the
  README, refresh screenshots, prep the repo for release, or sync docs after
  adding or editing an obelisk design.
triggers:
  - "update the readme"
  - "refresh readme screenshots"
  - "sync readme with the latest design"
  - "prep the readme for release"
  - "get new screenshots for the readme"
tools:
  - run_command
  - read_file
  - write_file
  - edit_file
mutating: true
---

# Update README — Monkey Obelisk Visual & Docs Sync Skill

## Contract

Running this skill guarantees:

1. **Transactional multi-file updates with rollback:** All four `1440 × 900` 3D showcase screenshots (`previews/3d-viewer-*.png`) are captured into a temporary staging directory over an ephemeral localhost port (zero port collisions), verified for dimensions and non-blank rainbow WebGL content, and committed together with `README.md` (LF `\n` line endings, preserving original POSIX file permissions) inside a backup-and-rollback transaction. Any failure restores all prior files untouched.
2. **Exact manifest-driven numbers:** The `README.md` auto-managed blocks (`<!-- AUTO:DESIGN_PREVIEWS:START -->` … `<!-- AUTO:DESIGN_PREVIEWS:END -->` and `<!-- AUTO:CUT_SAVINGS_TABLE:START -->` … `<!-- AUTO:CUT_SAVINGS_TABLE:END -->`) are generated directly from a strictly validated `build-manifest.json` using design-agnostic copy — never hand-copied or hardcoded to one design.
3. **Mandatory visual inspection gate:** Every newly captured screenshot AND the featured design's unwrapped 2D preview are visually inspected via `read_file` before any commit so rendering defects (clipping, stuck `Loading…` overlay, washed-out bloom, misaligned seams, or broken layer splits) are caught before publishing.
4. **Automated link, security & cross-platform hygiene:** Automated checks fail fast on broken relative links/images, empty files, backslashes in Markdown links, path traversal outside repo root, leaked local paths (`/Users/...`, `/home/...`, `C:\Users\...`, `C:/Users/...`, `file:///`), or missing Windows/macOS/Linux quick-start commands.

---

## Phases

### Phase 1: Pre-Flight State Check

1. Inspect `git status --short`, `git branch --show-current`, `designs.json`, and `build-manifest.json`.
2. Determine whether designs need rebuilding before refreshing docs:
   - If any custom SVG-sculpting script under `scripts/` changed, run it first so its output SVG under `assets/` is up to date.
   - If `designs.json`, `assets/*.svg`, or `scripts/generate_obelisk.py` changed (or `build-manifest.json` is missing), pass `--rebuild` in Phase 2 so cut sheets, 3D `.glb`/`.stl` models, 2D previews, and `build-manifest.json` regenerate first.
3. Note network requirement: `viewer/index.html` loads Three.js ES modules from `unpkg.com`. Ensure internet access is available when capturing 3D screenshots (otherwise use `--skip-screenshots` for offline docs-only sync).

### Phase 2: Capture 3D Screenshots & Sync `README.md`

Run the deterministic script from the repo root (works on Windows PowerShell/CMD, macOS, and Linux):

```bash
# Sync README + transactionally capture fresh 3D showcase screenshots (add --rebuild if designs changed)
uv run .agents/skills/update-readme/scripts/update_readme.py
```

Supported flags:
- `--rebuild` — Runs `uv run scripts/generate_obelisk.py` before capturing screenshots (mutually exclusive with `--check`).
- `--design <id>` — Feature a specific design ID instead of `defaultDesign` in `designs.json`.
- `--browser <path>` — Explicit Chrome / Chromium / Edge executable path (also honors `OBELISK_BROWSER` env var).
- `--budget-ms <int>` — Headless virtual time budget in ms (default: `2500`; raise to `4500` on slow machines).
- `--timeout-s <int>` — Per-screenshot browser timeout in seconds (default: `35`).
- `--software-gl` — Force SwiftShader software WebGL (script also auto-retries with a fresh profile dir and SwiftShader if GPU capture fails).
- `--skip-screenshots` — Sync tables/links and run audit without launching a browser.
- `--check` — Dry-run CI verification (exits non-zero if `README.md` is stale, has broken links, or screenshots fail render checks).
- `--json` — Always emits clean structured JSON (even on runtime error or with `--rebuild`).

The script captures and validates four `1440 × 900` views (with `--force-device-scale-factor=1` and isolated `--user-data-dir` per attempt):
1. `previews/3d-viewer-render.png` — Front hero (`?design=<id>&cam=front&orbit=0`)
2. `previews/3d-viewer-back-overlap.png` — Back 360° wrap (`?design=<id>&cam=back&orbit=0`)
3. `previews/3d-viewer-top-cap.png` — Pyramidion cap close-up (`?design=<id>&cam=top&orbit=0`)
4. `previews/3d-viewer-workshop-split.png` — Workshop lighting + 85% Layer Split (`?design=<id>&variant=positive&cam=diagonal&env=studio&split=0.85&orbit=0`)

### Phase 3: Mandatory Visual Inspection (Do Not Skip)

Open **every** captured image via `read_file` and verify visually before proceeding:
- `previews/3d-viewer-render.png`
- `previews/3d-viewer-back-overlap.png`
- `previews/3d-viewer-top-cap.png`
- `previews/3d-viewer-workshop-split.png`
- `previews/<design-id>-unwrapped-comparison.png`

Explicit visual checklist:
- No `Loading…` overlay or error modal stuck on screen.
- Rich rainbow LED backlit color & crisp dark birch-wood contrast (not blown out to white).
- Clean shaft-to-cap seam alignment and clean 3-layer separation in `3d-viewer-workshop-split.png` (paper stays behind wood shell).
- HUD metadata (`width × height`, `wrapMode`, cut savings %) matches `build-manifest.json`.

If any visual defect is found, **do not commit**: fix the underlying geometry or `viewer/index.html`, rebuild, and re-run Phase 2 & Phase 3. (If you need to discard only the newly captured screenshots without touching any unrelated `README.md` edits, revert specifically `git checkout -- previews/3d-viewer-*.png`.)

### Phase 4: Prose & Cross-Platform Check

Review non-automated sections of `README.md` whenever capabilities or repo layout change:
- Confirm **Quick Start** retains copy-pasteable commands for **Windows** (`py -m http.server 8080`, `npx serve`, `irm https://astral.sh/uv/install.ps1 | iex`), **macOS**, and **Linux** (`python3 -m http.server 8080`, `curl -LsSf https://astral.sh/uv/install.sh | sh`).
- Confirm **Materials Needed**, **Assembly Steps** (including `Cap 1`–`Cap 6` ordering), and **Repository Structure** reflect the current repository contents.

### Phase 5: Final Verification & Safe Commit / Release

1. Run full dry-run verification to prove zero drift, valid screenshots, and clean links:
   ```bash
   uv run .agents/skills/update-readme/scripts/update_readme.py --check --json
   ```
2. Only when the user asks to commit or release:
   - Inspect `git status --short`, `git diff --stat`, and `git branch --show-current` to verify you are on the intended branch with no unintended edits.
   - Stage **only** the allowlisted updated files (never blind `git add -A` on a dirty working tree): e.g. `git add README.md previews/3d-viewer-*.png` (plus any explicitly rebuilt `cut-files/`, `models/`, `build-manifest.json`, `designs.json`).
   - Commit cleanly and push the active branch (`git push origin <current-branch>`; if `git branch --show-current` is empty, stop and ask the user before pushing from a detached HEAD). Create an annotated tag (`git tag -a vX.Y.Z -m "..."`) **only** when the user explicitly requests a release tag.

---

## Output Format

Report concisely to the user:
- Synced design ID & `buildId`.
- List of refreshed screenshots (clickable `file://` links) with visual-inspection confirmation.
- `--check --json` audit verdict (`ok: true`, zero errors).
- Commit hash, branch, and GitHub URL (if committed).

---

## Failure Modes & Recovery

| Symptom | Cause | Fix |
| --- | --- | --- |
| `No Chrome/Chromium/Edge binary found` | Non-standard install path or headless server | Pass `--browser <path>`, set `OBELISK_BROWSER`, or pass `--skip-screenshots` for docs-only sync. |
| `failed render-readiness check` | Stuck `Loading…` overlay, offline `unpkg.com` CDN, or GPU driver block | Verify internet access, re-run with `--budget-ms 4500 --software-gl`, or inspect viewer manually. |
| `Required marker block not found` | `<!-- AUTO:DESIGN_PREVIEWS:START/END -->` or `<!-- AUTO:CUT_SAVINGS_TABLE:START/END -->` was removed | Restore the exact marker pair in `README.md` and re-run. |
| `Hardcoded personal/file path detected` | `/Users/...`, `/home/...`, `C:\Users\...`, `C:/Users/...`, or `file:///` crept into `README.md` | Replace with repo-relative commands/paths and re-run `--check`. |
| Visual defect spotted in Phase 3 | Geometry or viewer shader/camera regression | Discard only the bad captures (`git checkout -- previews/3d-viewer-*.png`), fix root cause, and re-run from Phase 2. |
