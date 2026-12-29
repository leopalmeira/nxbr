"""Image decoding and perceptual matching for NXBR visual objects.

This is a best-effort visual identifier, not an anti-counterfeit guarantee.
"""
from __future__ import annotations

import base64
import binascii
import io
import math
import re
from typing import Any

from PIL import Image, ImageOps, UnidentifiedImageError


_MAX_IMAGE_BYTES = 4 * 1024 * 1024
_MAX_PIXELS = 16_000_000


def decode_image(image_b64: str) -> Image.Image:
    """Decode a base64 image or data URL into a bounded RGB image."""
    if not isinstance(image_b64, str) or not image_b64:
        raise ValueError("Fotografia vazia ou inválida.")
    encoded = image_b64.strip()
    if encoded.startswith("data:"):
        header, sep, encoded = encoded.partition(",")
        if not sep or ";base64" not in header.lower():
            raise ValueError("Formato da fotografia inválido.")
    encoded = re.sub(r"\s+", "", encoded)
    if len(encoded) > ((_MAX_IMAGE_BYTES + 2) // 3) * 4 + 8:
        raise ValueError("Fotografia muito grande. Reduza a imagem e tente novamente.")
    try:
        raw = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError("Não foi possível ler os dados da fotografia.") from exc
    if not raw or len(raw) > _MAX_IMAGE_BYTES:
        raise ValueError("Fotografia muito grande ou vazia.")
    try:
        with Image.open(io.BytesIO(raw)) as source:
            if source.width * source.height > _MAX_PIXELS:
                raise ValueError("A resolução da fotografia é muito alta.")
            source.load()
            image = ImageOps.exif_transpose(source).convert("RGB")
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise ValueError("Arquivo de imagem inválido ou corrompido.") from exc
    if image.width < 64 or image.height < 64:
        raise ValueError("A fotografia precisa ter pelo menos 64 × 64 pixels.")
    return image


def _sample_patch(image: Image.Image, x: float, y: float) -> list[float]:
    px = min(image.width - 1, max(0, round(image.width * x / 10000)))
    py = min(image.height - 1, max(0, round(image.height * y / 10000)))
    radius = max(2, round(min(image.width, image.height) * 0.018))
    crop = image.crop((max(0, px-radius), max(0, py-radius),
                       min(image.width, px+radius+1), min(image.height, py+radius+1)))
    pixels = list(crop.resize((5, 5)).getdata())
    return [sum(p[channel] for p in pixels) / len(pixels) for channel in range(3)]


def extract_fingerprint(image: Image.Image, points: list[dict[str, Any]]) -> dict[str, Any]:
    """Build normalized colour and luminance features for a five-anchor image."""
    if not isinstance(points, list) or len(points) != 5:
        raise ValueError("São obrigatórios cinco pontos de referência.")
    anchors = []
    for point in points:
        try:
            x, y = float(point["x"]), float(point["y"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError("Pontos de referência inválidos.") from exc
        if not (0 <= x <= 10000 and 0 <= y <= 10000):
            raise ValueError("Pontos de referência fora da imagem.")
        anchors.append(_sample_patch(image, x, y))

    small = image.resize((16, 16)).convert("L")
    values = list(small.getdata())
    mean = sum(values) / len(values)
    # Normalize global brightness to reduce differences caused by lighting.
    grid = [round(max(0, min(1, (v - mean + 128) / 255)), 4) for v in values]
    histograms = []
    for channel in range(3):
        bins = [0] * 8
        for pixel in image.resize((64, 64)).getdata():
            bins[min(7, pixel[channel] // 32)] += 1
        total = sum(bins) or 1
        histograms.append([round(v / total, 4) for v in bins])
    return {"version": 1, "anchors": anchors, "grid": grid, "histograms": histograms}


def match_fingerprint(fingerprint: dict[str, Any], image: Image.Image) -> tuple[bool, int, int]:
    """Compare anchor patches, normalized luminance grid and colour histograms."""
    if not isinstance(fingerprint, dict) or fingerprint.get("version") != 1:
        return False, 0, 0
    points = [
        {"x": 5000, "y": 5000}, {"x": 6000, "y": 5000},
        {"x": 7000, "y": 5000}, {"x": 8000, "y": 5000},
        {"x": 9000, "y": 5000},
    ]
    try:
        candidate = extract_fingerprint(image, points)
        stored_anchors = fingerprint["anchors"]
        stored_grid = fingerprint["grid"]
        stored_hist = fingerprint["histograms"]
        if len(stored_anchors) != 5 or len(stored_grid) != 256:
            return False, 0, 0
        anchor_distances = [
            sum(abs(float(a[c]) - float(b[c])) for c in range(3)) / 3
            for a, b in zip(stored_anchors, candidate["anchors"])
        ]
        anchors_matched = sum(distance <= 58 for distance in anchor_distances)
        grid_distance = sum(abs(float(a) - float(b)) for a, b in zip(stored_grid, candidate["grid"])) / 256
        hist_distance = 0.0
        for old_channel, new_channel in zip(stored_hist, candidate["histograms"]):
            hist_distance += sum(abs(float(a) - float(b)) for a, b in zip(old_channel, new_channel)) / 2
        hist_distance /= 3
        features_matched = sum(1 for distance in anchor_distances if distance <= 72)
        matched = anchors_matched >= 3 and grid_distance <= 0.235 and hist_distance <= 0.34
        return matched, anchors_matched, features_matched
    except (KeyError, TypeError, ValueError, IndexError):
        return False, 0, 0
