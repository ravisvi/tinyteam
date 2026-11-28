"""Unit tests for TinyTeam zero-dependency PNG visual diff & composite generator."""

from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from visual_diff import (  # noqa: E402
    DIVIDER_WIDTH_PX,
    RgbaImage,
    compare_directories,
    read_png_rgba,
    write_png_rgba,
)


def _solid_image(width: int, height: int, rgba: tuple) -> RgbaImage:
    """Create a solid-color :class:`RgbaImage` fixture.

    Args:
        width: Image width in pixels.
        height: Image height in pixels.
        rgba: 4-tuple of ``(r, g, b, a)`` ints.
    """
    return RgbaImage(width=width, height=height, pixels=bytes(rgba) * (width * height))


class VisualDiffTest(unittest.TestCase):
    """Tests PNG round-trip encoding, diff percentage, and composite generation."""

    def test_png_roundtrip_preserves_dimensions_and_pixels(self) -> None:
        """Writing and reading back an RGBA PNG preserves exact pixel bytes."""
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "sample.png"
            img = _solid_image(6, 4, (30, 64, 175, 255))
            write_png_rgba(path, img)
            decoded = read_png_rgba(path)
            self.assertEqual((decoded.width, decoded.height), (6, 4))
            self.assertEqual(decoded.pixels, img.pixels)

    def test_compare_directories_matches_identical_and_emits_composite_on_change(self) -> None:
        """Identical screens report matched; changed screens emit Before|After|Diff PNG."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            golden = root / "golden"
            actual = root / "actual"
            diff = root / "diff"

            write_png_rgba(golden / "today.png", _solid_image(10, 8, (15, 23, 42, 255)))
            write_png_rgba(actual / "today.png", _solid_image(10, 8, (15, 23, 42, 255)))

            write_png_rgba(golden / "runs.png", _solid_image(10, 8, (15, 23, 42, 255)))
            write_png_rgba(actual / "runs.png", _solid_image(10, 8, (250, 250, 250, 255)))

            results = compare_directories(golden, actual, diff)
            by_screen = {r.screen: r for r in results}
            self.assertEqual(by_screen["today"].status, "matched")
            self.assertIsNone(by_screen["today"].composite_file)

            self.assertEqual(by_screen["runs"].status, "changed")
            self.assertEqual(by_screen["runs"].diff_percent, 100.0)
            composite_path = diff / str(by_screen["runs"].composite_file)
            self.assertTrue(composite_path.is_file())
            composite = read_png_rgba(composite_path)
            self.assertEqual(composite.width, 10 * 3 + DIVIDER_WIDTH_PX * 2)
            self.assertEqual(composite.height, 8)

            summary = json.loads((diff / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(summary["total_screens"], 2)
            self.assertEqual(summary["changed_screens"], 1)


if __name__ == "__main__":
    unittest.main()
