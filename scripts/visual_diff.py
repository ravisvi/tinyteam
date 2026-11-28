#!/usr/bin/env python3
"""Zero-dependency PNG visual diff & Before|After|Diff composite generator."""

from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
import json
from pathlib import Path
import struct
import sys
from typing import List, Optional, Tuple
import zlib


PNG_SIGNATURE: bytes = b"\x89PNG\r\n\x1a\n"
COLOR_TYPE_RGB: int = 2
COLOR_TYPE_RGBA: int = 6
DEFAULT_CHANNEL_TOLERANCE: int = 8
DEFAULT_MAX_DIFF_PERCENT: float = 0.25
DIVIDER_WIDTH_PX: int = 4
DIVIDER_COLOR_RGBA: Tuple[int, int, int, int] = (51, 65, 85, 255)
DIFF_HIGHLIGHT_RGBA: Tuple[int, int, int, int] = (239, 68, 68, 255)


@dataclass(frozen=True)
class RgbaImage:
    """In-memory 8-bit RGBA raster image.

    Args:
        width: Image width in pixels.
        height: Image height in pixels.
        pixels: Row-major ``width * height * 4`` RGBA byte buffer.
    """

    width: int
    height: int
    pixels: bytes


@dataclass(frozen=True)
class ScreenDiffResult:
    """Per-screen comparison outcome between golden and actual PNGs.

    Args:
        screen: Filename stem identifying the screen (e.g., ``today_default``).
        status: One of ``matched``, ``changed``, ``missing_golden``, or ``missing_actual``.
        diff_percent: Percentage of differing pixels (`0.0` to `100.0`).
        changed_pixels: Count of pixels exceeding per-channel tolerance.
        total_pixels: Total pixels compared.
        composite_file: Relative filename of the generated Before|After|Diff PNG, if any.
    """

    screen: str
    status: str
    diff_percent: float
    changed_pixels: int
    total_pixels: int
    composite_file: Optional[str]


def _paeth_predictor(a: int, b: int, c: int) -> int:
    """Compute PNG Paeth filter predictor for neighbors ``a`` (left), ``b`` (up), ``c`` (up-left).

    Args:
        a: Left pixel channel byte.
        b: Upper pixel channel byte.
        c: Upper-left pixel channel byte.
    """
    p = a + b - c
    pa = abs(p - a)
    pb = abs(p - b)
    pc = abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    return b if pb <= pc else c


def _unfilter_scanline(
    filter_type: int,
    raw_row: bytes,
    prev_row: bytes,
    bpp: int,
) -> bytearray:
    """Reverse one PNG scanline filter into raw channel bytes.

    Args:
        filter_type: PNG filter byte (`0..4`).
        raw_row: Filtered scanline payload without filter prefix byte.
        prev_row: Reconstructed previous scanline (all zeros for row 0).
        bpp: Bytes per pixel (`3` for RGB, `4` for RGBA).
    """
    out = bytearray(len(raw_row))
    for i, byte in enumerate(raw_row):
        left = out[i - bpp] if i >= bpp else 0
        up = prev_row[i]
        up_left = prev_row[i - bpp] if i >= bpp else 0
        if filter_type == 0:
            val = byte
        elif filter_type == 1:
            val = (byte + left) & 0xFF
        elif filter_type == 2:
            val = (byte + up) & 0xFF
        elif filter_type == 3:
            val = (byte + ((left + up) >> 1)) & 0xFF
        elif filter_type == 4:
            val = (byte + _paeth_predictor(left, up, up_left)) & 0xFF
        else:
            raise ValueError(f"Unsupported PNG filter type: {filter_type}")
        out[i] = val
    return out


def read_png_rgba(path: Path) -> RgbaImage:
    """Decode an 8-bit non-interlaced RGB or RGBA PNG file into :class:`RgbaImage`.

    Args:
        path: Filesystem path to the PNG file.
    """
    data = path.read_bytes()
    if data[:8] != PNG_SIGNATURE:
        raise ValueError(f"Not a valid PNG file: {path}")
    pos = 8
    width = height = bit_depth = color_type = 0
    idat_chunks: List[bytes] = []
    while pos < len(data):
        length = struct.unpack(">I", data[pos : pos + 4])[0]
        chunk_type = data[pos + 4 : pos + 8]
        chunk_data = data[pos + 8 : pos + 8 + length]
        pos += 12 + length
        if chunk_type == b"IHDR":
            width, height, bit_depth, color_type, _, _, interlace = struct.unpack(">IIBBBBB", chunk_data)
            if bit_depth != 8 or interlace != 0 or color_type not in (COLOR_TYPE_RGB, COLOR_TYPE_RGBA):
                raise ValueError(f"Unsupported PNG format in {path}: depth={bit_depth}, color={color_type}")
        elif chunk_type == b"IDAT":
            idat_chunks.append(chunk_data)
        elif chunk_type == b"IEND":
            break
    bpp = 4 if color_type == COLOR_TYPE_RGBA else 3
    decompressed = zlib.decompress(b"".join(idat_chunks))
    stride = width * bpp
    rgba = bytearray(width * height * 4)
    prev_row = bytes(stride)
    offset = 0
    for y in range(height):
        filter_type = decompressed[offset]
        raw_row = decompressed[offset + 1 : offset + 1 + stride]
        offset += 1 + stride
        recon = _unfilter_scanline(filter_type, raw_row, prev_row, bpp)
        prev_row = bytes(recon)
        row_out = y * width * 4
        if bpp == 4:
            rgba[row_out : row_out + width * 4] = recon
        else:
            for x in range(width):
                rgba[row_out + x * 4 : row_out + x * 4 + 3] = recon[x * 3 : x * 3 + 3]
                rgba[row_out + x * 4 + 3] = 255
    return RgbaImage(width=width, height=height, pixels=bytes(rgba))


def _make_chunk(chunk_type: bytes, payload: bytes) -> bytes:
    """Wrap ``payload`` in a length-prefixed, CRC32-verified PNG chunk.

    Args:
        chunk_type: 4-byte ASCII chunk identifier (e.g., ``b'IHDR'``).
        payload: Raw chunk data bytes.
    """
    crc = zlib.crc32(chunk_type + payload) & 0xFFFFFFFF
    return struct.pack(">I", len(payload)) + chunk_type + payload + struct.pack(">I", crc)


def write_png_rgba(path: Path, image: RgbaImage) -> None:
    """Encode an :class:`RgbaImage` as an 8-bit RGBA PNG file.

    Args:
        path: Output PNG filesystem path.
        image: RGBA image to encode.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    ihdr = struct.pack(">IIBBBBB", image.width, image.height, 8, COLOR_TYPE_RGBA, 0, 0, 0)
    row_bytes = image.width * 4
    raw = bytearray()
    for y in range(image.height):
        raw.append(0)
        start = y * row_bytes
        raw.extend(image.pixels[start : start + row_bytes])
    compressed = zlib.compress(bytes(raw), level=6)
    png_bytes = (
        PNG_SIGNATURE
        + _make_chunk(b"IHDR", ihdr)
        + _make_chunk(b"IDAT", compressed)
        + _make_chunk(b"IEND", b"")
    )
    path.write_bytes(png_bytes)


def _pad_image(image: RgbaImage, target_w: int, target_h: int) -> RgbaImage:
    """Pad ``image`` with opaque slate background up to ``target_w x target_h``.

    Args:
        image: Source :class:`RgbaImage`.
        target_w: Target canvas width in pixels.
        target_h: Target canvas height in pixels.
    """
    if image.width == target_w and image.height == target_h:
        return image
    out = bytearray([15, 23, 42, 255] * (target_w * target_h))
    src_stride = image.width * 4
    dst_stride = target_w * 4
    for y in range(image.height):
        out[y * dst_stride : y * dst_stride + src_stride] = image.pixels[y * src_stride : (y + 1) * src_stride]
    return RgbaImage(width=target_w, height=target_h, pixels=bytes(out))


def compare_images(
    golden: RgbaImage,
    actual: RgbaImage,
    tolerance: int = DEFAULT_CHANNEL_TOLERANCE,
) -> Tuple[int, int, RgbaImage]:
    """Compare ``golden`` and ``actual`` pixel-by-pixel and build a Before|After|Diff composite.

    Args:
        golden: Baseline golden :class:`RgbaImage`.
        actual: Newly rendered :class:`RgbaImage`.
        tolerance: Max absolute per-channel difference treated as identical (`0..255`).
    """
    w = max(golden.width, actual.width)
    h = max(golden.height, actual.height)
    g_pad = _pad_image(golden, w, h)
    a_pad = _pad_image(actual, w, h)
    diff_buf = bytearray(w * h * 4)
    changed = 0
    total = w * h
    for i in range(0, total * 4, 4):
        dr = abs(g_pad.pixels[i] - a_pad.pixels[i])
        dg = abs(g_pad.pixels[i + 1] - a_pad.pixels[i + 1])
        db = abs(g_pad.pixels[i + 2] - a_pad.pixels[i + 2])
        da = abs(g_pad.pixels[i + 3] - a_pad.pixels[i + 3])
        if max(dr, dg, db, da) > tolerance:
            changed += 1
            diff_buf[i : i + 4] = bytes(DIFF_HIGHLIGHT_RGBA)
        else:
            diff_buf[i] = a_pad.pixels[i] // 3
            diff_buf[i + 1] = a_pad.pixels[i + 1] // 3
            diff_buf[i + 2] = a_pad.pixels[i + 2] // 3
            diff_buf[i + 3] = 255
    composite = _hstack_three(g_pad, a_pad, RgbaImage(w, h, bytes(diff_buf)))
    return changed, total, composite


def _hstack_three(left: RgbaImage, middle: RgbaImage, right: RgbaImage) -> RgbaImage:
    """Horizontally concatenate three same-sized images with vertical dividers.

    Args:
        left: Before (golden) image.
        middle: After (actual) image.
        right: Highlighted diff overlay image.
    """
    w, h = left.width, left.height
    out_w = w * 3 + DIVIDER_WIDTH_PX * 2
    out = bytearray(out_w * h * 4)
    div_row = bytes(DIVIDER_COLOR_RGBA) * DIVIDER_WIDTH_PX
    stride = w * 4
    out_stride = out_w * 4
    for y in range(h):
        row = (
            left.pixels[y * stride : (y + 1) * stride]
            + div_row
            + middle.pixels[y * stride : (y + 1) * stride]
            + div_row
            + right.pixels[y * stride : (y + 1) * stride]
        )
        out[y * out_stride : (y + 1) * out_stride] = row
    return RgbaImage(width=out_w, height=h, pixels=bytes(out))


def compare_directories(
    golden_dir: Path,
    actual_dir: Path,
    diff_dir: Path,
    tolerance: int = DEFAULT_CHANNEL_TOLERANCE,
    max_diff_percent: float = DEFAULT_MAX_DIFF_PERCENT,
) -> List[ScreenDiffResult]:
    """Compare all PNG files across ``golden_dir`` and ``actual_dir`` and write ``summary.json``.

    Args:
        golden_dir: Directory containing baseline golden PNG screenshots.
        actual_dir: Directory containing freshly rendered PNG screenshots.
        diff_dir: Output directory for composite diff PNGs and ``summary.json``.
        tolerance: Per-channel tolerance (`0..255`).
        max_diff_percent: Maximum diff percentage still classified as ``matched``.
    """
    diff_dir.mkdir(parents=True, exist_ok=True)
    golden_map = {p.stem: p for p in sorted(golden_dir.glob("*.png"))} if golden_dir.exists() else {}
    actual_map = {p.stem: p for p in sorted(actual_dir.glob("*.png"))} if actual_dir.exists() else {}
    all_screens = sorted(set(golden_map) | set(actual_map))
    results: List[ScreenDiffResult] = []
    for screen in all_screens:
        if screen not in golden_map:
            results.append(ScreenDiffResult(screen, "missing_golden", 100.0, 0, 0, None))
            continue
        if screen not in actual_map:
            results.append(ScreenDiffResult(screen, "missing_actual", 100.0, 0, 0, None))
            continue
        changed, total, composite = compare_images(
            read_png_rgba(golden_map[screen]),
            read_png_rgba(actual_map[screen]),
            tolerance=tolerance,
        )
        pct = round((changed / total) * 100.0, 4) if total > 0 else 0.0
        status = "matched" if pct <= max_diff_percent else "changed"
        composite_name: Optional[str] = None
        if status == "changed":
            composite_name = f"{screen}_diff.png"
            write_png_rgba(diff_dir / composite_name, composite)
        results.append(ScreenDiffResult(screen, status, pct, changed, total, composite_name))
    payload = {
        "total_screens": len(results),
        "changed_screens": sum(1 for r in results if r.status != "matched"),
        "max_diff_percent": max_diff_percent,
        "screens": [asdict(r) for r in results],
    }
    (diff_dir / "summary.json").write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return results


def main(argv: Optional[List[str]] = None) -> int:
    """CLI entrypoint for visual diff generation.

    Args:
        argv: Optional command-line arguments (defaults to ``sys.argv[1:]``).
    """
    parser = argparse.ArgumentParser(description="Compare golden vs. actual PNG screenshots.")
    parser.add_argument("--golden", required=True, help="Directory of golden PNG files.")
    parser.add_argument("--actual", required=True, help="Directory of freshly rendered PNG files.")
    parser.add_argument("--out", required=True, help="Output directory for diff composites and summary.json.")
    parser.add_argument("--tolerance", type=int, default=DEFAULT_CHANNEL_TOLERANCE)
    parser.add_argument("--max-diff-percent", type=float, default=DEFAULT_MAX_DIFF_PERCENT)
    parser.add_argument("--fail-on-diff", action="store_true", help="Exit non-zero if any screen differs.")
    args = parser.parse_args(argv)

    results = compare_directories(
        golden_dir=Path(args.golden),
        actual_dir=Path(args.actual),
        diff_dir=Path(args.out),
        tolerance=args.tolerance,
        max_diff_percent=args.max_diff_percent,
    )
    changed = [r for r in results if r.status != "matched"]
    print(f"Visual diff complete: {len(results)} screens checked, {len(changed)} changed.")
    return 1 if (args.fail_on_diff and changed) else 0


if __name__ == "__main__":
    sys.exit(main())
