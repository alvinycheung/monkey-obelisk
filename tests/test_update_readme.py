"""
Unit, fault-injection, integration, and E2E tests for the `update-readme` skill.

Run from the repository root:
  uv run --with pytest --with pillow pytest tests/test_update_readme.py -v
"""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import stat
import sys
from pathlib import Path
from unittest import mock

import pytest
from PIL import Image, ImageDraw

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT_PATH = REPO_ROOT / ".agents" / "skills" / "update-readme" / "scripts" / "update_readme.py"
SKILL_MD_PATH = REPO_ROOT / ".agents" / "skills" / "update-readme" / "SKILL.md"


def _load_module():
    spec = importlib.util.spec_from_file_location("update_readme", SCRIPT_PATH)
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(mod)
    return mod


ur = _load_module()


def _sample_manifest() -> dict:
    return {
        "buildId": "1795986352",
        "woodThicknessIn": 0.25,
        "obeliskHeightIn": 100.21,
        "originalCutLengthIn": 21779.8,
        "defaultDesign": "lotus",
        "designs": [
            {
                "id": "lotus",
                "name": "Lotus 360",
                "wrapMode": "6-face",
                "emblemWidthIn": 58.5,
                "emblemHeightIn": 82.0,
                "unwrappedPreview": "previews/lotus-unwrapped-comparison.png",
                "variants": {
                    "positive": {
                        "cutLengthIn": 4100.4,
                        "savingsPct": 81.2,
                        "cutSheetPreview": "previews/lotus-cut-sheets-positive.png",
                        "cutDir": "cut-files/lotus/positive",
                    },
                    "negative": {
                        "cutLengthIn": 3500.2,
                        "savingsPct": 83.9,
                        "cutSheetPreview": "previews/lotus-cut-sheets-negative.png",
                        "cutDir": "cut-files/lotus/negative",
                    },
                },
            }
        ],
    }


def _make_colorful_png(path: Path, size: tuple[int, int] = (1440, 900)):
    path.parent.mkdir(parents=True, exist_ok=True)
    im = Image.new("RGB", size, (10, 12, 20))
    draw = ImageDraw.Draw(im)
    # Draw vivid rainbow vertical stripes across the center band so render-readiness passes
    colors = [(255, 60, 180), (60, 220, 255), (80, 255, 120), (255, 220, 60)]
    w, h = size
    for i, col in enumerate(colors):
        x0 = int(w * (0.34 + i * 0.08))
        x1 = int(w * (0.41 + i * 0.08))
        draw.rectangle([x0, int(h * 0.15), x1, int(h * 0.85)], fill=col)
    # Add fine diagonal noise lines so PNG size comfortably exceeds MIN_PNG_BYTES
    for y in range(0, h, 3):
        draw.line([(0, y), (w, (y * 7) % h)], fill=((y * 13) % 40, (y * 17) % 45, (y * 23) % 55))
    im.save(path, format="PNG")


def _make_valid_readme_fixture(tmp_path: Path, manifest: dict | None = None) -> tuple[Path, dict]:
    m = manifest or _sample_manifest()
    (tmp_path / "designs.json").write_text(json.dumps({"defaultDesign": m["defaultDesign"], "designs": []}), encoding="utf-8")
    (tmp_path / "build-manifest.json").write_text(json.dumps(m), encoding="utf-8")

    # Create referenced 2D preview files + 4 3D showcase PNGs
    for rel in [
        "previews/lotus-unwrapped-comparison.png",
        "previews/lotus-cut-sheets-positive.png",
        "previews/lotus-cut-sheets-negative.png",
    ]:
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 128)
    for rel, _ in ur.SHOT_SPECS:
        _make_colorful_png(tmp_path / rel)
    (tmp_path / "LICENSE").write_text("MIT", encoding="utf-8")

    readme = "\n".join([
        "# Monkey Obelisk",
        "![Front](previews/3d-viewer-render.png)",
        "![Back](previews/3d-viewer-back-overlap.png)",
        "![Cap](previews/3d-viewer-top-cap.png)",
        "![Split](previews/3d-viewer-workshop-split.png)",
        ur.PREVIEW_START,
        "stale preview",
        ur.PREVIEW_END,
        ur.TABLE_START,
        "stale table",
        ur.TABLE_END,
        "```powershell",
        "py -m http.server 8080",
        'powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"',
        "```",
        "```bash",
        "python3 -m http.server 8080",
        "curl -LsSf https://astral.sh/uv/install.sh | sh",
        "uv run scripts/generate_obelisk.py",
        "```",
        "[MIT](LICENSE)",
    ])
    (tmp_path / "README.md").write_text(readme, encoding="utf-8")
    return tmp_path, m


# ---------------------------------------------------------------------------
# Unit Tests: Manifest Schema Validation
# ---------------------------------------------------------------------------
class TestValidateManifest:
    def test_valid_manifest_passes(self):
        m = _sample_manifest()
        assert ur.validate_manifest(m) is m

    @pytest.mark.parametrize("bad_root", [[], "nope", None, 42])
    def test_rejects_non_dict_root(self, bad_root):
        with pytest.raises(ValueError, match="JSON object"):
            ur.validate_manifest(bad_root)

    def test_rejects_duplicate_design_ids(self):
        m = _sample_manifest()
        m["designs"].append(json.loads(json.dumps(m["designs"][0])))
        with pytest.raises(ValueError, match="duplicate design id"):
            ur.validate_manifest(m)

    def test_rejects_unhashable_or_missing_default_design(self):
        m = _sample_manifest()
        m["defaultDesign"] = ["not-a-string"]
        with pytest.raises(ValueError, match="defaultDesign"):
            ur.validate_manifest(m)

        m["defaultDesign"] = "does-not-exist"
        with pytest.raises(ValueError, match="defaultDesign"):
            ur.validate_manifest(m)

    def test_rejects_non_finite_and_out_of_range_numbers(self):
        m = _sample_manifest()
        m["designs"][0]["variants"]["positive"]["cutLengthIn"] = float("nan")
        with pytest.raises(ValueError, match="finite number"):
            ur.validate_manifest(m)

        m = _sample_manifest()
        m["designs"][0]["variants"]["negative"]["savingsPct"] = 105.0
        with pytest.raises(ValueError, match="<= 100.0"):
            ur.validate_manifest(m)

    def test_rejects_unsafe_manifest_paths(self):
        for bad_path in ["../escape.png", r"previews\win.png", "/etc/passwd", "C:/secret.png"]:
            m = _sample_manifest()
            m["designs"][0]["unwrappedPreview"] = bad_path
            with pytest.raises(ValueError):
                ur.validate_manifest(m)


# ---------------------------------------------------------------------------
# Unit Tests: README Marker Sync & Design-Agnostic Rendering
# ---------------------------------------------------------------------------
class TestSyncReadme:
    def test_sync_replaces_markers_with_design_agnostic_copy(self, tmp_path):
        root, m = _make_valid_readme_fixture(tmp_path)
        raw = (root / "README.md").read_text(encoding="utf-8")
        synced = ur.sync_readme_text(raw, m)
        assert "previews/lotus-unwrapped-comparison.png" in synced
        assert "previews/lotus-cut-sheets-positive.png" in synced
        assert "Lotus 360 — Positive (`cut-files/lotus/positive/`)" in synced
        assert "Solid wood emblem" in synced
        assert "swirl" not in synced.lower()
        assert "`4,100\"`" in synced
        assert "**81.2% less cutting**" in synced

    def test_sync_errors_on_missing_markers(self):
        with pytest.raises(ValueError, match="Required marker block not found"):
            ur.sync_readme_text("# No markers here", _sample_manifest())

    def test_sync_errors_on_unknown_design(self, tmp_path):
        root, m = _make_valid_readme_fixture(tmp_path)
        with pytest.raises(KeyError, match="not found"):
            ur.sync_readme_text((root / "README.md").read_text(encoding="utf-8"), m, design_id="ghost")


# ---------------------------------------------------------------------------
# Unit Tests: README Audit & PNG Render-Readiness Validation
# ---------------------------------------------------------------------------
class TestAuditAndPngValidation:
    def test_audit_passes_valid_fixture(self, tmp_path):
        root, m = _make_valid_readme_fixture(tmp_path)
        synced = ur.sync_readme_text((root / "README.md").read_text(encoding="utf-8"), m)
        assert ur.audit_readme(synced, root, check_screenshots=True) == []

    @pytest.mark.parametrize(
        "bad_snippet",
        [
            "cd /Users/alice/project",
            "cd /home/bob/project",
            r"cd C:\Users\alice\project",
            "cd c:/users/alice/project",
            "open file:///tmp/index.html",
        ],
    )
    def test_audit_catches_leaked_local_paths(self, tmp_path, bad_snippet):
        root, m = _make_valid_readme_fixture(tmp_path)
        synced = ur.sync_readme_text((root / "README.md").read_text(encoding="utf-8"), m) + f"\n{bad_snippet}\n"
        errors = ur.audit_readme(synced, root, check_screenshots=False)
        assert any("Hardcoded personal/file path" in e for e in errors)

    def test_audit_catches_broken_link_backslash_and_traversal(self, tmp_path):
        root, m = _make_valid_readme_fixture(tmp_path)
        synced = (
            ur.sync_readme_text((root / "README.md").read_text(encoding="utf-8"), m)
            + "\n[missing](does-not-exist.md)\n"
            + r"[win](previews\3d-viewer-render.png)" + "\n"
            + "[escape](../../etc/passwd)\n"
        )
        errors = ur.audit_readme(synced, root, check_screenshots=False)
        assert any("Broken relative link" in e for e in errors)
        assert any("Backslash" in e for e in errors)
        assert any("Path traversal" in e for e in errors)

    def test_audit_catches_missing_cross_platform_commands(self, tmp_path):
        root, m = _make_valid_readme_fixture(tmp_path)
        synced = ur.sync_readme_text((root / "README.md").read_text(encoding="utf-8"), m).replace("py -m http.server", "")
        errors = ur.audit_readme(synced, root, check_screenshots=False)
        assert any("Windows Python HTTP server" in e for e in errors)

    def test_validate_rendered_png_rejects_blank_wrong_size_and_corrupt(self, tmp_path):
        # Blank dark PNG (stuck loading overlay / dead WebGL)
        blank = tmp_path / "blank.png"
        im = Image.new("RGB", (1440, 900), (8, 10, 15))
        draw = ImageDraw.Draw(im)
        for y in range(0, 900, 2):
            draw.line([(0, y), (1440, y)], fill=(9, 11, 16))
        im.save(blank)
        # Pad file size if PNG compressed too tightly so we specifically test render-readiness
        if blank.stat().st_size < ur.MIN_PNG_BYTES:
            blank.write_bytes(blank.read_bytes() + b"\x00" * ur.MIN_PNG_BYTES)
        with pytest.raises(RuntimeError, match="render-readiness"):
            ur.validate_rendered_png(blank)

        # Wrong Retina 2x dimensions
        retina = tmp_path / "retina.png"
        _make_colorful_png(retina, size=(2880, 1800))
        with pytest.raises(RuntimeError, match="dimensions 2880x1800"):
            ur.validate_rendered_png(retina)

        # Corrupt PNG bytes
        corrupt = tmp_path / "corrupt.png"
        corrupt.write_bytes(b"not a png" * 2000)
        with pytest.raises(RuntimeError, match="unreadable or corrupt"):
            ur.validate_rendered_png(corrupt)


# ---------------------------------------------------------------------------
# Unit & Fault-Injection Tests: Transactional Commit & Rollback + Browser Detect
# ---------------------------------------------------------------------------
class TestTransactionalCommitAndBrowser:
    def test_preserves_file_mode_and_rolls_back_on_mid_commit_failure(self, tmp_path):
        f1 = tmp_path / "first.txt"
        f2 = tmp_path / "second.txt"
        f1.write_text("original-1", encoding="utf-8")
        os.chmod(f1, 0o644)
        f2.write_text("original-2", encoding="utf-8")
        os.chmod(f2, 0o644)

        bk_dir = tmp_path / "bk"
        bk_dir.mkdir()

        real_replace = ur._atomic_replace_bytes
        call_count = 0

        def flaky_replace(dest: Path, data: bytes, mode: int):
            nonlocal call_count
            call_count += 1
            if call_count == 2:
                raise OSError("Simulated disk full on second file")
            return real_replace(dest, data, mode)

        with mock.patch.object(ur, "_atomic_replace_bytes", side_effect=flaky_replace):
            with pytest.raises(OSError, match="Simulated disk full"):
                ur.transactional_commit_files([(f1, b"updated-1"), (f2, b"updated-2")], bk_dir)

        # File 1 MUST be rolled back cleanly to original content & 0644 mode!
        assert f1.read_text(encoding="utf-8") == "original-1"
        assert stat.S_IMODE(f1.stat().st_mode) == 0o644
        assert f2.read_text(encoding="utf-8") == "original-2"

    def test_detect_browser_override_requires_file(self, tmp_path):
        assert ur.detect_browser(str(tmp_path)) is None  # directory is not a file
        fake_bin = tmp_path / "chrome"
        fake_bin.write_text("#!/bin/sh\n", encoding="utf-8")
        assert ur.detect_browser(str(fake_bin)) == str(fake_bin)
        assert ur.detect_browser("/nonexistent/chrome/binary") is None

    def test_cli_conflicting_flags_emit_valid_json(self, capsys):
        rc = ur.main(["--rebuild", "--check", "--json"])
        assert rc == 1
        out = json.loads(capsys.readouterr().out)
        assert out["ok"] is False
        assert any("Conflicting flags" in e for e in out["errors"])


# ---------------------------------------------------------------------------
# Integration & E2E Tests Against Live Repository + SKILL.md Contract Checks
# ---------------------------------------------------------------------------
class TestLiveIntegrationAndE2E:
    def test_skill_md_contract_structure(self):
        text = SKILL_MD_PATH.read_text(encoding="utf-8")
        assert "name: update-readme" in text
        assert "## Contract" in text
        assert "## Phases" in text
        assert "## Output Format" in text
        assert ur.PREVIEW_START in text and ur.PREVIEW_END in text
        assert ur.TABLE_START in text and ur.TABLE_END in text

    def test_live_repo_check_passes_clean_json(self, capsys):
        rc = ur.main(["--root", str(REPO_ROOT), "--check", "--json"])
        captured = capsys.readouterr()
        assert rc == 0, f"Live repo check failed: {captured.out}\n{captured.err}"
        payload = json.loads(captured.out)
        assert payload["ok"] is True
        assert payload["readmeChanged"] is False
        assert payload["errors"] == []

    def test_e2e_sync_from_stale_readme_with_live_browser_if_available(self, tmp_path, capsys):
        """
        Full E2E smoke test: copy repo's live viewer/models/manifest/previews into tmp_path,
        corrupt README auto-blocks, run update_readme.py (with real headless browser if present),
        and verify README is cleanly restored and passes --check --json!
        """
        # Copy minimal runtime tree into isolated temp workspace
        for fname in ("designs.json", "build-manifest.json", "LICENSE", "README.md"):
            shutil.copy2(REPO_ROOT / fname, tmp_path / fname)
        for folder in ("viewer", "models", "assets", "previews"):
            shutil.copytree(REPO_ROOT / folder, tmp_path / folder)

        # Deliberately stale the README auto-blocks
        readme_p = tmp_path / "README.md"
        stale = ur.replace_marker_block(readme_p.read_text(encoding="utf-8"), ur.TABLE_START, ur.TABLE_END, f"{ur.TABLE_START}\nstale\n{ur.TABLE_END}")
        readme_p.write_text(stale, encoding="utf-8")

        # Confirm --check detects staleness first
        assert ur.main(["--root", str(tmp_path), "--check", "--json"]) == 1
        _ = capsys.readouterr()

        browser = ur.detect_browser()
        cli_args = ["--root", str(tmp_path), "--json"]
        if not browser:
            cli_args.append("--skip-screenshots")

        rc = ur.main(cli_args)
        out = json.loads(capsys.readouterr().out)
        assert rc == 0, f"E2E update failed: {out}"
        assert out["ok"] is True
        assert out["readmeChanged"] is True
        if browser:
            assert len(out["screenshots"]) == 4

        # Follow-up --check must pass with zero errors and LF line endings
        rc2 = ur.main(["--root", str(tmp_path), "--check", "--json"])
        out2 = json.loads(capsys.readouterr().out)
        assert rc2 == 0 and out2["ok"] is True and out2["readmeChanged"] is False
        assert b"\r\n" not in readme_p.read_bytes()
        assert stat.S_IMODE(readme_p.stat().st_mode) == 0o644
