"""Bounded visual feature extraction and geometric matching.

This is a best-effort object identifier. It does NOT authenticate a physical
object and cannot reliably distinguish an original from a screen or print.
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
_FEATURE_SIZE = 160
_MAX_FEATURES = 80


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


def _local_features(image: Image.Image) -> list[dict[str, Any]]:
    """Extract Harris-like corners and normalized 5x5 intensity descriptors."""
    gray_image = image.resize((_FEATURE_SIZE, _FEATURE_SIZE)).convert("L")
    pixels = list(gray_image.getdata())
    w = h = _FEATURE_SIZE

    def at(x: int, y: int) -> float:
        return float(pixels[y * w + x])

    candidates: list[tuple[float, int, int]] = []
    for y in range(4, h - 4, 2):
        for x in range(4, w - 4, 2):
            xx = yy = xy = 0.0
            for oy in (-1, 0, 1):
                for ox in (-1, 0, 1):
                    gx = at(x + ox + 1, y + oy) - at(x + ox - 1, y + oy)
                    gy = at(x + ox, y + oy + 1) - at(x + ox, y + oy - 1)
                    xx += gx * gx
                    yy += gy * gy
                    xy += gx * gy
            response = (xx * yy - xy * xy) - 0.045 * (xx + yy) ** 2
            if response > 1_500_000:
                candidates.append((response, x, y))

    candidates.sort(reverse=True)
    selected: list[dict[str, Any]] = []
    for response, x, y in candidates:
        if any((x - int(item["x"])) ** 2 + (y - int(item["y"])) ** 2 < 64
               for item in selected):
            continue
        patch = [at(x + dx, y + dy) for dy in (-2, -1, 0, 1, 2)
                 for dx in (-2, -1, 0, 1, 2)]
        mean = sum(patch) / len(patch)
        variance = sum((value - mean) ** 2 for value in patch) / len(patch)
        deviation = math.sqrt(variance)
        if deviation < 8:
            continue
        descriptor = [round((value - mean) / deviation, 3) for value in patch]
        selected.append({
            "x": round(x * 10000 / (w - 1), 2),
            "y": round(y * 10000 / (h - 1), 2),
            "descriptor": descriptor,
            "response": round(response / 1_000_000, 3),
        })
        if len(selected) >= _MAX_FEATURES:
            break
    return selected


def _global_features(image: Image.Image) -> tuple[list[float], list[list[float]]]:
    small = image.resize((16, 16)).convert("L")
    values = list(small.getdata())
    mean = sum(values) / len(values)
    grid = [round(max(0, min(1, (v - mean + 128) / 255)), 4) for v in values]
    histograms = []
    pixels = list(image.resize((64, 64)).getdata())
    for channel in range(3):
        bins = [0] * 8
        for pixel in pixels:
            bins[min(7, pixel[channel] // 32)] += 1
        total = sum(bins) or 1
        histograms.append([round(v / total, 4) for v in bins])
    return grid, histograms


def extract_fingerprint(image: Image.Image, points: list[dict[str, Any]]) -> dict[str, Any]:
    """Create version-2 fingerprint with supplied anchors and local descriptors."""
    if not isinstance(points, list) or len(points) != 5:
        raise ValueError("São obrigatórios cinco pontos de referência.")
    anchors = []
    normalized_points = []
    for point in points:
        try:
            x, y = float(point["x"]), float(point["y"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError("Pontos de referência inválidos.") from exc
        if not (0 <= x <= 10000 and 0 <= y <= 10000):
            raise ValueError("Pontos de referência fora da imagem.")
        normalized_points.append({"x": x, "y": y})
        anchors.append(_sample_patch(image, x, y))
    grid, histograms = _global_features(image)
    keypoints = _local_features(image)
    if len(keypoints) < 8:
        raise ValueError("A imagem não contém detalhes locais suficientes para identificação segura.")
    return {
        "version": 2,
        "points": normalized_points,
        "anchors": anchors,
        "grid": grid,
        "histograms": histograms,
        "keypoints": keypoints,
    }


def _descriptor_distance(a: list[float], b: list[float]) -> float:
    if len(a) != 25 or len(b) != 25:
        return float("inf")
    return math.sqrt(sum((float(x) - float(y)) ** 2 for x, y in zip(a, b)) / 25)


def _geometric_inliers(matches: list[tuple[dict[str, Any], dict[str, Any]]]) -> int:
    """RANSAC-like similarity-transform check; reject descriptor-only matches."""
    if len(matches) < 8:
        return 0
    best = 0
    # Deterministic bounded pair sampling keeps worst-case work predictable.
    pair_count = 0
    for i in range(len(matches)):
        for j in range(i + 1, len(matches)):
            a1, b1 = matches[i]
            a2, b2 = matches[j]
            px1, py1 = float(a1["x"]), float(a1["y"])
            px2, py2 = float(a2["x"]), float(a2["y"])
            qx1, qy1 = float(b1["x"]), float(b1["y"])
            qx2, qy2 = float(b2["x"]), float(b2["y"])
            pdx, pdy = px2 - px1, py2 - py1
            qdx, qdy = qx2 - qx1, qy2 - qy1
            denom = pdx * pdx + pdy * pdy
            if denom < 250_000:
                continue
            scale_a = (qdx * pdx + qdy * pdy) / denom
            scale_b = (qdy * pdx - qdx * pdy) / denom
            scale = math.sqrt(scale_a * scale_a + scale_b * scale_b)
            if not 0.45 <= scale <= 2.2:
                continue
            tx = qx1 - (scale_a * px1 - scale_b * py1)
            ty = qy1 - (scale_b * px1 + scale_a * py1)
            inliers = 0
            for old, new in matches:
                x, y = float(old["x"]), float(old["y"])
                predicted_x = scale_a * x - scale_b * y + tx
                predicted_y = scale_b * x + scale_a * y + ty
                dx = predicted_x - float(new["x"])
                dy = predicted_y - float(new["y"])
                if dx * dx + dy * dy <= 420_000:
                    inliers += 1
            best = max(best, inliers)
            pair_count += 1
            if pair_count >= 180:
                return best
    return best


def match_fingerprint(fingerprint: dict[str, Any], image: Image.Image) -> tuple[bool, int, int]:
    """Match local descriptors with ratio test and geometric consistency."""
    if not isinstance(fingerprint, dict):
        return False, 0, 0
    try:
        version = int(fingerprint.get("version", 0))
        stored_grid = fingerprint["grid"]
        stored_hist = fingerprint["histograms"]
        candidate_grid, candidate_hist = _global_features(image)
        if len(stored_grid) != 256:
            return False, 0, 0
        grid_distance = sum(abs(float(a) - float(b)) for a, b in zip(stored_grid, candidate_grid)) / 256
        hist_distance = sum(
            sum(abs(float(a) - float(b)) for a, b in zip(old, new)) / 2
            for old, new in zip(stored_hist, candidate_hist)
        ) / 3
        if version == 1:
            # Legacy fingerprints did not persist anchor coordinates; keep only
            # a conservative compatibility check and never claim anti-counterfeit.
            fixed = [
                {"x": 5000, "y": 5000}, {"x": 6000, "y": 5000},
                {"x": 7000, "y": 5000}, {"x": 8000, "y": 5000},
                {"x": 9000, "y": 5000},
            ]
            candidate = [_sample_patch(image, p["x"], p["y"]) for p in fixed]
            old = fingerprint["anchors"]
            distances = [sum(abs(float(a[c]) - float(b[c])) for c in range(3)) / 3
                         for a, b in zip(old, candidate)]
            anchors = sum(distance <= 58 for distance in distances)
            return anchors >= 3 and grid_distance <= 0.18 and hist_distance <= 0.28, anchors, anchors

        if version != 2:
            return False, 0, 0
        points = fingerprint["points"]
        if len(points) != 5 or len(fingerprint["anchors"]) != 5:
            return False, 0, 0
        candidate_anchors = [_sample_patch(image, p["x"], p["y"]) for p in points]
        anchor_distances = [
            sum(abs(float(a[c]) - float(b[c])) for c in range(3)) / 3
            for a, b in zip(fingerprint["anchors"], candidate_anchors)
        ]
        anchors = sum(distance <= 72 for distance in anchor_distances)

        stored = fingerprint["keypoints"]
        current = _local_features(image)
        if len(stored) < 8 or len(current) < 8:
            return False, anchors, 0
        matches: list[tuple[dict[str, Any], dict[str, Any]]] = []
        for old in stored:
            ranked = sorted(
                ((_descriptor_distance(old["descriptor"], new["descriptor"]), new)
                 for new in current),
                key=lambda item: item[0],
            )
            if len(ranked) < 2:
                continue
            best_distance, best_point = ranked[0]
            second_distance = ranked[1][0]
            if best_distance < 0.72 and best_distance < second_distance * 0.78:
                matches.append((old, best_point))
        # A candidate keypoint can explain only one stored point.
        unique: list[tuple[dict[str, Any], dict[str, Any]]] = []
        used = set()
        for old, new in sorted(matches, key=lambda pair: _descriptor_distance(pair[0]["descriptor"], pair[1]["descriptor"])):
            key = (round(float(new["x"])), round(float(new["y"])))
            if key not in used:
                used.add(key)
                unique.append((old, new))
        inliers = _geometric_inliers(unique)
        required = max(8, math.ceil(min(len(stored), len(current)) * 0.22))
        matched = (
            inliers >= required
            and anchors >= 2
            and grid_distance <= 0.25
            and hist_distance <= 0.36
        )
        return matched, inliers, len(unique)
    except (KeyError, TypeError, ValueError, IndexError, ZeroDivisionError):
        return False, 0, 0
