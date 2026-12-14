"""Builds the GitHub social preview image: docs/design/social-preview.png (1280x640, GitHub's 2:1).

The top of the full-size cover at its full width: the logo and the fight, without the store badges
at the bottom. GitHub has no API for the image: upload it by hand in Settings > Social preview.

    uv run --group dev python scripts/make_social_preview.py
"""

from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
COVER = ROOT / "docs" / "store" / "cover.png"
OUT = ROOT / "docs" / "design" / "social-preview.png"
SIZE = (1280, 640)
TOP = 70  # cover pixels cut above the logo


def main() -> None:
    cover = Image.open(COVER).convert("RGB")
    crop = cover.crop((0, TOP, cover.width, TOP + cover.width // 2))
    OUT.parent.mkdir(exist_ok=True)
    preview = crop.resize(SIZE, Image.Resampling.LANCZOS)
    # GitHub takes at most 1 MB; a 256-color palette stays well below it.
    preview.quantize(256).save(OUT, optimize=True)
    print(f"Wrote {OUT} ({OUT.stat().st_size / 1024:.0f} KB)")


if __name__ == "__main__":
    main()
