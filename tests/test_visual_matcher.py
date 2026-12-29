"""Regression tests for the version-2 local visual feature matcher."""

from __future__ import annotations

import random

import pytest
from PIL import Image

from nxbr.server.visual import extract_fingerprint, match_fingerprint


def _texture(seed: int = 7) -> Image.Image:
    rng = random.Random(seed)
    image = Image.new("RGB", (180, 180))
    image.putdata([(rng.randrange(256), rng.randrange(256), rng.randrange(256))
                   for _ in range(180 * 180)])
    return image


def test_v2_fingerprint_uses_saved_anchor_points_and_local_geometry():
    image = _texture()
    points = [
        {"x": 1200, "y": 1200}, {"x": 3000, "y": 3000},
        {"x": 5000, "y": 5000}, {"x": 7000, "y": 7000},
        {"x": 8800, "y": 8800},
    ]
    fingerprint = extract_fingerprint(image, points)
    assert fingerprint["version"] == 2
    assert fingerprint["points"] == points
    assert len(fingerprint["keypoints"]) >= 8
    matched, inliers, candidates = match_fingerprint(fingerprint, image)
    assert matched
    assert inliers >= 8
    assert candidates >= inliers


def test_low_detail_images_are_rejected_instead_of_guessed():
    blank = Image.new("RGB", (180, 180), "white")
    points = [{"x": 1000 + i * 1500, "y": 5000} for i in range(5)]
    with pytest.raises(ValueError, match="detalhes locais suficientes"):
        extract_fingerprint(blank, points)
