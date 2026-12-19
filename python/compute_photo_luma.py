#!/usr/bin/env python3
"""
Precompute perceptual brightness (Rec.709 luma, 0.0..1.0) for all photos in
assets/uploads/ and store them in assets/uploads/.photo_luma.json.

Formula matches the client-side browser uploader:
  64x36 RGB downsample -> Rec.709 luma = (0.2126*R + 0.7152*G + 0.0722*B) / 255
  effective_luma = 0.65 * mean(luma) + 0.35 * p90(luma)

Run on Raspberry Pi using system python3 (which has python3-pil / Pillow):
  python3 python/compute_photo_luma.py [uploads_dir]
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

from PIL import Image

SUPPORTED_EXTS = {".jpg", ".jpeg", ".png", ".webp"}


def compute_image_luma(path: Path) -> float:
    with Image.open(path) as img:
        rgb = img.convert("RGB").resize((64, 36), Image.BILINEAR)
        pixels = list(rgb.getdata())
    if not pixels:
        return 0.45
    lumas = [
        (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255.0
        for (r, g, b) in pixels
    ]
    lumas.sort()
    mean_l = sum(lumas) / len(lumas)
    p90_idx = min(len(lumas) - 1, int(len(lumas) * 0.90))
    p90_l = lumas[p90_idx]
    return round(max(0.0, min(1.0, 0.65 * mean_l + 0.35 * p90_l)), 4)


def main() -> int:
    root = Path(__file__).resolve().parent.parent
    uploads_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else (root / "assets" / "uploads")
    if not uploads_dir.is_dir():
        sys.stderr.write(f"Directory not found: {uploads_dir}\n")
        return 1

    out_path = uploads_dir / ".photo_luma.json"
    existing: dict[str, float] = {}
    if out_path.is_file() and "--force" not in sys.argv:
        try:
            existing = json.loads(out_path.read_text(encoding="utf-8"))
        except Exception:
            existing = {}

    t0 = time.time()
    result: dict[str, float] = {}
    computed = 0
    reused = 0
    errors = 0

    for entry in sorted(uploads_dir.iterdir()):
        if not entry.is_file() or entry.name.startswith("."):
            continue
        if entry.suffix.lower() not in SUPPORTED_EXTS:
            continue
        if entry.name in existing and isinstance(existing[entry.name], (int, float)):
            result[entry.name] = round(float(existing[entry.name]), 4)
            reused += 1
            continue
        try:
            result[entry.name] = compute_image_luma(entry)
            computed += 1
        except Exception as exc:
            sys.stderr.write(f"Warning: failed to read {entry.name}: {exc}\n")
            errors += 1

    tmp = out_path.with_suffix(".tmp")
    tmp.write_text(json.dumps(result, ensure_ascii=False, sort_keys=True), encoding="utf-8")
    os.chmod(tmp, 0o644)
    tmp.replace(out_path)

    dt = time.time() - t0
    vals = list(result.values())
    avg = (sum(vals) / len(vals)) if vals else 0.0
    print(
        f"Wrote {out_path} ({len(result)} photos: {computed} computed, {reused} cached, "
        f"{errors} errors) in {dt:.2f}s | min={min(vals) if vals else 0:.3f} avg={avg:.3f} max={max(vals) if vals else 0:.3f}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
