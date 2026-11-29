#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "pillow>=10.0",
# ]
# ///
"""
Deterministic, Transactional README & 3D Showcase Screenshot Updater for Monkey Obelisk.

Syncs `README.md` with `build-manifest.json` (generated from `designs.json`),
optionally rebuilds designs and captures fresh headless-Chrome/Edge/Chromium 3D
viewer screenshots over an ephemeral localhost HTTP server, validates every
rendered frame and README link/hygiene rule, and commits all modified files
atomically with automatic backup & rollback on failure.

Usage:
  uv run .agents/skills/update-readme/scripts/update_readme.py
  uv run .agents/skills/update-readme/scripts/update_readme.py --rebuild --design swirl
  uv run .agents/skills/update-readme/scripts/update_readme.py --check --json
"""

from __future__ import annotations

import argparse
import functools
import http.server
import json
import math
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import urllib.parse
from pathlib import Path

from PIL import Image, UnidentifiedImageError

SHOT_SPECS: list[tuple[str, str]] = [
    ("previews/3d-viewer-render.png", "cam=front&orbit=0"),
    ("previews/3d-viewer-back-overlap.png", "cam=back&orbit=0"),
    ("previews/3d-viewer-top-cap.png", "cam=top&orbit=0"),
    ("previews/3d-viewer-workshop-split.png", "variant=positive&cam=diagonal&env=studio&split=0.85&orbit=0"),
]

WINDOW_W = 1440
WINDOW_H = 900
MIN_PNG_BYTES = 10_000
DEFAULT_FILE_MODE = 0o644

PREVIEW_START = "<!-- AUTO:DESIGN_PREVIEWS:START -->"
PREVIEW_END = "<!-- AUTO:DESIGN_PREVIEWS:END -->"
TABLE_START = "<!-- AUTO:CUT_SAVINGS_TABLE:START -->"
TABLE_END = "<!-- AUTO:CUT_SAVINGS_TABLE:END -->"

FENCED_CODE_RE = re.compile(r"```.*?```", re.DOTALL)
LINK_RE = re.compile(r"!?\[[^\]]*\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
LOCAL_PATH_PATTERNS = [
    re.compile(r"/Users/[A-Za-z0-9._-]+/"),
    re.compile(r"/home/[A-Za-z0-9._-]+/"),
    re.compile(r"[A-Za-z]:\\Users\\[A-Za-z0-9._-]+\\", re.IGNORECASE),
    re.compile(r"[A-Za-z]:/Users/[A-Za-z0-9._-]+/", re.IGNORECASE),
    re.compile(r"file:///", re.IGNORECASE),
]
REQUIRED_CROSS_PLATFORM_SNIPPETS: list[tuple[str, str]] = [
    ("py -m http.server", "Windows Python HTTP server command"),
    ("python3 -m http.server", "macOS/Linux Python HTTP server command"),
    ("astral.sh/uv/install.ps1", "Windows uv installer command"),
    ("astral.sh/uv/install.sh", "macOS/Linux uv installer command"),
    ("uv run scripts/generate_obelisk.py", "Regeneration command"),
]


def find_repo_root(start: Path | None = None) -> Path:
    """Locate repo root containing designs.json & README.md, preferring cwd (worktree-safe)."""
    search_starts: list[Path] = []
    if start is not None:
        search_starts.append(start.resolve())
    else:
        search_starts.append(Path.cwd().resolve())
        search_starts.append(Path(__file__).resolve().parent)

    for base in search_starts:
        for candidate in [base, *base.parents]:
            if (candidate / "designs.json").exists() and (candidate / "README.md").exists():
                return candidate
    raise FileNotFoundError("Could not locate repo root containing designs.json and README.md")


def _require_nonempty_str(val: object, field: str) -> str:
    if not isinstance(val, str) or not val.strip():
        raise ValueError(f"build-manifest.json invalid {field}: expected non-empty string")
    return val


def _require_safe_rel_path(val: object, field: str) -> str:
    s = _require_nonempty_str(val, field)
    if "\\" in s or s.startswith("/") or re.match(r"^[A-Za-z]:", s):
        raise ValueError(f"build-manifest.json {field} must be a clean POSIX repo-relative path: '{s}'")
    if ".." in Path(s).parts:
        raise ValueError(f"build-manifest.json {field} cannot contain '..': '{s}'")
    return s


def _require_finite_number(val: object, field: str, lo: float | None = None, hi: float | None = None) -> float:
    if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(float(val)):
        raise ValueError(f"build-manifest.json invalid {field}: expected finite number")
    num = float(val)
    if lo is not None and num < lo:
        raise ValueError(f"build-manifest.json {field} must be >= {lo} (got {num})")
    if hi is not None and num > hi:
        raise ValueError(f"build-manifest.json {field} must be <= {hi} (got {num})")
    return num


def validate_manifest(manifest: object) -> dict:
    """Validate strict schema, types, finite ranges, unique IDs, and safe relative paths."""
    if not isinstance(manifest, dict):
        raise ValueError("build-manifest.json root must be a JSON object")
    _require_nonempty_str(manifest.get("buildId"), "buildId")
    _require_finite_number(manifest.get("originalCutLengthIn"), "originalCutLengthIn", lo=1.0)

    designs = manifest.get("designs")
    if not isinstance(designs, list) or not designs:
        raise ValueError("build-manifest.json 'designs' must be a non-empty list")

    seen_ids: set[str] = set()
    for idx, d in enumerate(designs):
        if not isinstance(d, dict):
            raise ValueError(f"build-manifest.json designs[{idx}] must be an object")
        did = _require_nonempty_str(d.get("id"), f"designs[{idx}].id")
        if did in seen_ids:
            raise ValueError(f"build-manifest.json duplicate design id: '{did}'")
        seen_ids.add(did)

        _require_nonempty_str(d.get("name"), f"designs[{idx}].name")
        _require_nonempty_str(d.get("wrapMode"), f"designs[{idx}].wrapMode")
        _require_finite_number(d.get("emblemWidthIn"), f"designs[{idx}].emblemWidthIn", lo=0.1)
        _require_finite_number(d.get("emblemHeightIn"), f"designs[{idx}].emblemHeightIn", lo=0.1)
        _require_safe_rel_path(d.get("unwrappedPreview"), f"designs[{idx}].unwrappedPreview")

        variants = d.get("variants")
        if not isinstance(variants, dict):
            raise ValueError(f"build-manifest.json design '{did}' has invalid 'variants'")
        for v_key in ("positive", "negative"):
            v = variants.get(v_key)
            if not isinstance(v, dict):
                raise ValueError(f"build-manifest.json design '{did}' missing variant '{v_key}'")
            _require_finite_number(v.get("cutLengthIn"), f"designs['{did}'].variants.{v_key}.cutLengthIn", lo=0.0)
            _require_finite_number(v.get("savingsPct"), f"designs['{did}'].variants.{v_key}.savingsPct", lo=-1000.0, hi=100.0)
            _require_safe_rel_path(v.get("cutSheetPreview"), f"designs['{did}'].variants.{v_key}.cutSheetPreview")
            _require_safe_rel_path(v.get("cutDir"), f"designs['{did}'].variants.{v_key}.cutDir")

    default_id = manifest.get("defaultDesign")
    if default_id is not None:
        if not isinstance(default_id, str) or default_id not in seen_ids:
            raise ValueError(f"build-manifest.json defaultDesign '{default_id}' must be a valid design id in designs")

    return manifest


def _resolve_browser_candidate(path_or_cmd: str) -> str | None:
    p = Path(path_or_cmd)
    if p.is_file():
        return str(p)
    found = shutil.which(path_or_cmd)
    if found and Path(found).is_file():
        return found
    return None


def detect_browser(override: str | None = None) -> str | None:
    """Locate Chrome, Chromium, or Edge executable on macOS, Windows (system + per-user), or Linux."""
    if override is not None:
        return _resolve_browser_candidate(override)
    env_browser = os.environ.get("OBELISK_BROWSER")
    if env_browser:
        resolved = _resolve_browser_candidate(env_browser)
        if resolved:
            return resolved

    local_app_data = os.environ.get("LOCALAPPDATA", "")
    candidates = [
        # macOS
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "/Applications/Chromium.app/Contents/MacOS/Chromium",
        "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
        # Windows system-wide
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    ]
    if local_app_data:
        candidates.extend([
            str(Path(local_app_data) / "Google" / "Chrome" / "Application" / "chrome.exe"),
            str(Path(local_app_data) / "Microsoft" / "Edge" / "Application" / "msedge.exe"),
        ])

    for path_str in candidates:
        if Path(path_str).is_file():
            return path_str

    for cmd in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "microsoft-edge", "msedge", "chrome"):
        found = shutil.which(cmd)
        if found and Path(found).is_file():
            return found
    return None


def validate_rendered_png(png_path: Path, expected_size: tuple[int, int] = (WINDOW_W, WINDOW_H)) -> dict:
    """
    Verify a 3D showcase PNG exists, is valid PNG data meeting size & exact dimensions,
    and actually rendered colorful 3D geometry (not a blank WebGL canvas or stuck dark overlay).
    """
    if not png_path.exists():
        raise RuntimeError(f"Screenshot missing: {png_path}")
    byte_size = png_path.stat().st_size
    if byte_size < MIN_PNG_BYTES:
        raise RuntimeError(f"Screenshot {png_path.name} too small ({byte_size} bytes < {MIN_PNG_BYTES})")

    try:
        with Image.open(png_path) as im:
            w, h = im.size
            if (w, h) != expected_size:
                raise RuntimeError(
                    f"Screenshot {png_path.name} has dimensions {w}x{h}, expected {expected_size[0]}x{expected_size[1]}"
                )
            rgb = im.convert("RGB")
            crop = rgb.crop((int(w * 0.28), int(h * 0.12), int(w * 0.72), int(h * 0.88)))
            raw = crop.resize((120, 120)).tobytes()
    except (UnidentifiedImageError, OSError) as exc:
        raise RuntimeError(f"Screenshot {png_path.name} is unreadable or corrupt PNG: {exc}") from exc

    n_px = len(raw) // 3
    bright_colored = 0
    lumas = []
    for i in range(0, len(raw), 3):
        r, g, b = raw[i], raw[i + 1], raw[i + 2]
        mx = r if r >= g and r >= b else (g if g >= b else b)
        mn = r if r <= g and r <= b else (g if g <= b else b)
        lumas.append(0.299 * r + 0.587 * g + 0.114 * b)
        if mx >= 85 and (mx - mn) >= 28:
            bright_colored += 1

    mean_luma = sum(lumas) / n_px
    var_luma = sum((x - mean_luma) ** 2 for x in lumas) / n_px
    colored_ratio = bright_colored / n_px

    if var_luma < 60.0 or colored_ratio < 0.015:
        raise RuntimeError(
            f"Screenshot {png_path.name} failed render-readiness check "
            f"(luma_var={var_luma:.1f}, colored_ratio={colored_ratio:.3f}); "
            "likely a blank WebGL canvas, offline unpkg.com CDN failure, or stuck Loading overlay "
            "(try increasing --budget-ms or passing --software-gl)."
        )

    return {
        "bytes": byte_size,
        "size": [w, h],
        "lumaVariance": round(var_luma, 1),
        "coloredRatio": round(colored_ratio, 4),
    }


def render_design_previews_block(design: dict) -> str:
    unwrapped = design["unwrappedPreview"]
    pos_sheet = design["variants"]["positive"]["cutSheetPreview"]
    neg_sheet = design["variants"]["negative"]["cutSheetPreview"]
    return "\n".join([
        PREVIEW_START,
        f"![Unwrapped 6-Face Positive vs Negative Comparison]({unwrapped})",
        "",
        '| Positive 48" × 36" Sheets (Solid Wood Emblem · Glowing Open Windows) | Negative 48" × 36" Sheets (Glowing Cutout Emblem · Solid Wood Panels) |',
        "| --- | --- |",
        f"| ![Positive 48x36 Laser Cut Sheets]({pos_sheet}) | ![Negative 48x36 Laser Cut Sheets]({neg_sheet}) |",
        PREVIEW_END,
    ])


def render_cut_savings_table_block(manifest: dict) -> str:
    orig_len = round(float(manifest["originalCutLengthIn"]))
    rows = [
        TABLE_START,
        "| Design / Variant | Layout & Style | Total Shaft Cut Path | Savings vs. Original |",
        "| --- | --- | --- | --- |",
        f'| **Original Om + Lattice (`original/`)** | Frame + Om + asanoha geometric web | `{orig_len:,}"` | — |',
    ]
    for d in manifest["designs"]:
        name = d["name"]
        dims = f'{d["emblemWidthIn"]}" × {d["emblemHeightIn"]}"'
        mode = d["wrapMode"]
        for v_key, label, style_desc in [
            ("positive", "Positive", "Solid wood emblem · glowing open windows"),
            ("negative", "Negative", "Glowing cutout emblem · solid wood panels"),
        ]:
            v = d["variants"][v_key]
            cut_in = round(float(v["cutLengthIn"]))
            savings = float(v["savingsPct"])
            cut_dir = v["cutDir"].rstrip("/") + "/"
            rows.append(
                f'| **{name} — {label} (`{cut_dir}`)** | {style_desc} (`{dims}`, `{mode}`) | `{cut_in:,}"` | **{savings:.1f}% less cutting** |'
            )
    rows.append(TABLE_END)
    return "\n".join(rows)


def replace_marker_block(text: str, start_marker: str, end_marker: str, replacement: str) -> str:
    pattern = re.compile(re.escape(start_marker) + r".*?" + re.escape(end_marker), re.DOTALL)
    if not pattern.search(text):
        raise ValueError(f"Required marker block not found in README.md: {start_marker} ... {end_marker}")
    return pattern.sub(lambda _: replacement, text, count=1)


def sync_readme_text(readme_text: str, manifest: dict, design_id: str | None = None) -> str:
    validate_manifest(manifest)
    target_id = design_id or manifest.get("defaultDesign") or manifest["designs"][0]["id"]
    design = next((d for d in manifest["designs"] if d["id"] == target_id), None)
    if design is None:
        raise KeyError(f"Design '{target_id}' not found in build-manifest.json")

    updated = replace_marker_block(readme_text, PREVIEW_START, PREVIEW_END, render_design_previews_block(design))
    updated = replace_marker_block(updated, TABLE_START, TABLE_END, render_cut_savings_table_block(manifest))
    return updated


def audit_readme(
    readme_text: str,
    root: Path,
    check_screenshots: bool = True,
    staged_files: dict[str, Path] | None = None,
) -> list[str]:
    """
    Validate relative links/images, path safety, cross-platform snippets, and showcase PNGs.
    If `staged_files` maps repo-relative paths (e.g. 'previews/3d-viewer-render.png') to
    staged temp files, those staged paths are validated before atomic commit.
    """
    errors: list[str] = []
    root_resolved = root.resolve()
    staged_lookup = staged_files or {}

    for pat in LOCAL_PATH_PATTERNS:
        for match in pat.finditer(readme_text):
            errors.append(f"Hardcoded personal/file path detected in README.md: '{match.group(0)}'")

    for snippet, label in REQUIRED_CROSS_PLATFORM_SNIPPETS:
        if snippet not in readme_text:
            errors.append(f"Missing required cross-platform snippet in README.md ({label}): '{snippet}'")

    prose_only = FENCED_CODE_RE.sub("", readme_text)
    seen_targets: set[str] = set()
    for match in LINK_RE.finditer(prose_only):
        raw_target = match.group(1).strip().strip("<>")
        if raw_target.startswith(("http://", "https://", "mailto:", "#")):
            continue
        if "\\" in raw_target:
            errors.append(f"Backslash in Markdown link (breaks web/POSIX): '{raw_target}'")
            continue
        clean_target = raw_target.split("#", 1)[0].split("?", 1)[0]
        if not clean_target:
            continue
        resolved = (root_resolved / clean_target).resolve()
        try:
            rel_posix = resolved.relative_to(root_resolved).as_posix()
        except ValueError:
            errors.append(f"Path traversal outside repository root in README.md: '{clean_target}'")
            continue
        if rel_posix in seen_targets:
            continue
        seen_targets.add(rel_posix)
        check_path = staged_lookup.get(rel_posix, resolved)
        if not check_path.exists():
            errors.append(f"Broken relative link/image in README.md: '{clean_target}'")
        elif check_path.is_file() and check_path.stat().st_size == 0:
            errors.append(f"Empty referenced file in README.md: '{clean_target}'")

    if check_screenshots:
        for rel_path, _ in SHOT_SPECS:
            if rel_path not in seen_targets:
                errors.append(f"Showcase screenshot not referenced in README.md: '{rel_path}'")
                continue
            target_png = staged_lookup.get(rel_path, root_resolved / rel_path)
            try:
                validate_rendered_png(target_png)
            except RuntimeError as exc:
                errors.append(str(exc))

    return errors


def _build_chrome_cmd(
    browser: str,
    profile_dir: Path,
    out_path: Path,
    url: str,
    budget_ms: int,
    software_gl: bool = False,
) -> list[str]:
    cmd = [
        browser,
        "--headless=new",
        f"--user-data-dir={profile_dir}",
        "--force-device-scale-factor=1",
        f"--window-size={WINDOW_W},{WINDOW_H}",
        "--hide-scrollbars",
        f"--virtual-time-budget={budget_ms}",
        "--enable-webgl",
        "--ignore-gpu-blocklist",
        "--no-first-run",
        "--no-default-browser-check",
    ]
    if software_gl:
        cmd.extend(["--use-gl=angle", "--use-angle=swiftshader", "--enable-unsafe-swiftshader"])
    if sys.platform.startswith("linux") and hasattr(os, "geteuid") and os.geteuid() == 0:
        cmd.append("--no-sandbox")
    cmd.extend([f"--screenshot={out_path}", url])
    return cmd


def capture_3d_screenshots_staged(
    root: Path,
    design_id: str,
    browser: str,
    staging_dir: Path,
    budget_ms: int = 2500,
    timeout_s: int = 35,
    software_gl: bool = False,
) -> list[dict]:
    """
    Serve `root` over an ephemeral localhost port and capture all 4 showcase PNGs into
    `staging_dir` (transactional — does NOT touch `previews/` until every shot validates!).
    """
    class QuietHandler(http.server.SimpleHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

    handler = functools.partial(QuietHandler, directory=str(root))
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    port = srv.server_address[1]
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()

    encoded_id = urllib.parse.quote(design_id, safe="")
    results: list[dict] = []
    try:
        for idx, (rel_path, query) in enumerate(SHOT_SPECS):
            staged_path = staging_dir / f"shot_{idx}.png"
            url = f"http://127.0.0.1:{port}/viewer/index.html?design={encoded_id}&{query}"

            last_err: Exception | None = None
            attempts = [software_gl] if software_gl else [False, True]
            metrics: dict | None = None
            for attempt_idx, use_sw in enumerate(attempts):
                profile_dir = staging_dir / f"profile_{idx}_{attempt_idx}_{'sw' if use_sw else 'hw'}"
                profile_dir.mkdir(parents=True, exist_ok=True)
                cmd = _build_chrome_cmd(browser, profile_dir, staged_path, url, budget_ms, software_gl=use_sw)
                try:
                    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout_s)
                    if proc.returncode != 0:
                        raise RuntimeError(f"Browser capture failed for {rel_path} (rc={proc.returncode}): {proc.stderr[:300]}")
                    metrics = validate_rendered_png(staged_path)
                    last_err = None
                    break
                except Exception as exc:
                    last_err = exc
                    if staged_path.exists():
                        staged_path.unlink()
            if last_err is not None or metrics is None:
                raise RuntimeError(f"Failed capturing {rel_path}: {last_err}")

            results.append({
                "path": rel_path,
                "stagedPath": str(staged_path),
                "url": url,
                **metrics,
            })
    finally:
        srv.shutdown()
        srv.server_close()

    return results


def _target_mode(dest: Path) -> int:
    return stat.S_IMODE(dest.stat().st_mode) if dest.exists() else DEFAULT_FILE_MODE


def _atomic_replace_bytes(dest: Path, data: bytes, mode: int):
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{dest.name}.", suffix=".tmp", dir=str(dest.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.chmod(tmp_path, mode)
        os.replace(tmp_path, dest)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink()
        raise


def transactional_commit_files(operations: list[tuple[Path, bytes]], backup_dir: Path):
    """
    Commit multiple file replacements atomically as a transaction:
    snapshots every existing target file (contents + permissions) first, then replaces
    each file via same-directory atomic os.replace; on ANY error, rolls back every
    already-replaced file to its exact prior state (and deletes newly created files).
    """
    backups: list[tuple[Path, Path | None, int]] = []
    committed: list[tuple[Path, Path | None, int]] = []

    for idx, (dest, _) in enumerate(operations):
        mode = _target_mode(dest)
        if dest.exists():
            bk_path = backup_dir / f"backup_{idx}"
            shutil.copy2(dest, bk_path)
            backups.append((dest, bk_path, mode))
        else:
            backups.append((dest, None, mode))

    try:
        for (dest, data), (_, bk_path, mode) in zip(operations, backups):
            _atomic_replace_bytes(dest, data, mode)
            committed.append((dest, bk_path, mode))
    except Exception as commit_exc:
        rollback_errors: list[str] = []
        for dest, bk_path, mode in reversed(committed):
            try:
                if bk_path is not None and bk_path.exists():
                    _atomic_replace_bytes(dest, bk_path.read_bytes(), mode)
                elif dest.exists():
                    dest.unlink()
            except Exception as rb_exc:
                rollback_errors.append(f"{dest}: {rb_exc}")
        if rollback_errors:
            raise RuntimeError(
                f"Commit failed ({commit_exc}) AND rollback had errors: {'; '.join(rollback_errors)}"
            ) from commit_exc
        raise


def run_generator(root: Path, design_id: str | None = None, quiet: bool = False):
    cmd = ["uv", "run", str(root / "scripts" / "generate_obelisk.py")]
    if design_id:
        cmd.extend(["--design", design_id])
    proc = subprocess.run(cmd, cwd=str(root), capture_output=quiet, text=quiet)
    if proc.returncode != 0:
        detail = f": {(proc.stderr or proc.stdout or '').strip()[:400]}" if quiet else ""
        raise RuntimeError(f"generate_obelisk.py failed with exit code {proc.returncode}{detail}")


def emit_report(report: dict, as_json: bool):
    if as_json:
        print(json.dumps(report, indent=2))
        return
    if report.get("screenshots"):
        print(f"Captured {len(report['screenshots'])} 3D showcase screenshots for '{report.get('design')}':")
        for s in report["screenshots"]:
            print(f"  - {s['path']} ({s['size'][0]}x{s['size'][1]}, {s['bytes']:,} bytes, var={s['lumaVariance']})")
    if report.get("design"):
        state = (
            "OUT OF SYNC"
            if (report.get("checkOnly") and report.get("readmeChanged"))
            else ("UPDATED" if report.get("readmeChanged") else "UP TO DATE")
        )
        print(f"README.md: {state} (design={report.get('design')}, buildId={report.get('buildId')})")
    if report.get("errors"):
        print("Audit / Runtime ERRORS:")
        for e in report["errors"]:
            print(f"  ! {e}")
    else:
        print("Audit PASSED: all showcase screenshots, relative links, and cross-platform checks passed.")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Transactional Monkey Obelisk README & 3D showcase updater.")
    parser.add_argument("--root", type=Path, default=None, help="Repository root (auto-detected from cwd/script)")
    parser.add_argument("--design", type=str, default=None, help="Featured design ID (default: manifest defaultDesign)")
    parser.add_argument("--rebuild", action="store_true", help="Run scripts/generate_obelisk.py before syncing README")
    parser.add_argument("--skip-screenshots", action="store_true", help="Skip headless browser 3D screenshot capture")
    parser.add_argument("--browser", type=str, default=None, help="Explicit path to Chrome/Chromium/Edge binary")
    parser.add_argument("--budget-ms", type=int, default=2500, help="Headless virtual time budget in ms (default: 2500)")
    parser.add_argument("--timeout-s", type=int, default=35, help="Per-screenshot browser timeout in seconds (default: 35)")
    parser.add_argument("--software-gl", action="store_true", help="Force SwiftShader software WebGL rendering")
    parser.add_argument("--check", action="store_true", help="Dry-run verification: fail if README/screenshots are stale or invalid")
    parser.add_argument("--json", action="store_true", help="Print structured JSON summary to stdout")
    args = parser.parse_args(argv)

    report: dict = {
        "ok": False,
        "root": None,
        "design": None,
        "buildId": None,
        "readmeChanged": False,
        "checkOnly": args.check,
        "screenshots": [],
        "errors": [],
    }

    try:
        if args.rebuild and args.check:
            raise ValueError("Conflicting flags: --rebuild cannot be combined with --check")

        root = args.root.resolve() if args.root else find_repo_root()
        report["root"] = str(root)
        manifest_path = root / "build-manifest.json"
        readme_path = root / "README.md"

        if args.rebuild:
            run_generator(root, args.design, quiet=args.json)

        if not manifest_path.exists():
            raise FileNotFoundError(f"{manifest_path} not found. Run `uv run scripts/generate_obelisk.py` first.")

        manifest = validate_manifest(json.loads(manifest_path.read_text(encoding="utf-8")))
        target_design = args.design or manifest.get("defaultDesign") or manifest["designs"][0]["id"]
        report["design"] = target_design
        report["buildId"] = manifest.get("buildId")

        current_readme = readme_path.read_text(encoding="utf-8")
        updated_readme = sync_readme_text(current_readme, manifest, target_design)
        changed = updated_readme != current_readme
        report["readmeChanged"] = changed

        if args.check:
            errors = audit_readme(current_readme, root, check_screenshots=not args.skip_screenshots)
            if changed:
                errors.insert(0, "README.md auto-managed blocks are out of sync with build-manifest.json (run update_readme.py to sync)")
            report["errors"] = errors
            report["ok"] = len(errors) == 0
            emit_report(report, args.json)
            return 0 if report["ok"] else 1

        with tempfile.TemporaryDirectory(prefix="obelisk-readme-stage-") as tmp_dir:
            tmp_root = Path(tmp_dir)
            stage_dir = tmp_root / "stage"
            backup_dir = tmp_root / "backup"
            stage_dir.mkdir()
            backup_dir.mkdir()

            staged_shots: list[dict] = []
            staged_map: dict[str, Path] = {}
            if not args.skip_screenshots:
                browser = detect_browser(args.browser)
                if not browser:
                    raise RuntimeError(
                        "No Chrome/Chromium/Edge binary found. Pass --browser <path>, set OBELISK_BROWSER, or pass --skip-screenshots."
                    )
                staged_shots = capture_3d_screenshots_staged(
                    root,
                    target_design,
                    browser,
                    stage_dir,
                    budget_ms=args.budget_ms,
                    timeout_s=args.timeout_s,
                    software_gl=args.software_gl,
                )
                staged_map = {s["path"]: Path(s["stagedPath"]) for s in staged_shots}

            pre_errors = audit_readme(
                updated_readme,
                root,
                check_screenshots=not args.skip_screenshots,
                staged_files=staged_map,
            )
            if pre_errors:
                report["errors"] = pre_errors
                report["ok"] = False
                emit_report(report, args.json)
                return 1

            # Build full multi-file commit list and apply transactionally with rollback!
            ops: list[tuple[Path, bytes]] = []
            for shot in staged_shots:
                ops.append((root / shot["path"], Path(shot["stagedPath"]).read_bytes()))
            if changed:
                ops.append((readme_path, updated_readme.replace("\r\n", "\n").encode("utf-8")))

            if ops:
                transactional_commit_files(ops, backup_dir)

            report["screenshots"] = [{k: v for k, v in s.items() if k != "stagedPath"} for s in staged_shots]
            report["errors"] = []
            report["ok"] = True
            emit_report(report, args.json)
            return 0

    except Exception as exc:
        report["errors"].append(str(exc))
        report["ok"] = False
        emit_report(report, args.json)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
