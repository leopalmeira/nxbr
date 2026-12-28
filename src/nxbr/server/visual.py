"""NXBR Visual: reconhecimento local por ORB e identidade de objeto portador.

A assinatura visual é um fator de localização, não prova criptográfica de autenticidade.
A liquidação e o saldo são sempre controlados no servidor.
"""
from __future__ import annotations

import base64
import binascii
import cv2
import numpy as np

MAX_IMAGE_B64 = 5 * 1024 * 1024
MAX_IMAGE_SIDE = 2200
ORB_FEATURES = 1400


def decode_image(image_b64: str) -> np.ndarray:
    if not isinstance(image_b64, str) or len(image_b64) > MAX_IMAGE_B64:
        raise ValueError("Imagem ausente ou maior que 5 MB.")
    raw_text = image_b64.split(",", 1)[-1]
    try:
        raw = base64.b64decode(raw_text, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError("Imagem base64 inválida.") from exc
    if not raw or len(raw) > 4 * 1024 * 1024:
        raise ValueError("Arquivo de imagem inválido ou muito grande.")
    arr = np.frombuffer(raw, dtype=np.uint8)
    image = cv2.imdecode(arr, cv2.IMREAD_GRAYSCALE)
    if image is None:
        raise ValueError("Não foi possível ler a fotografia.")
    h, w = image.shape[:2]
    if min(h, w) < 360 or max(h, w) > MAX_IMAGE_SIDE:
        raise ValueError("A foto deve ter pelo menos 360 px no lado menor e no máximo 2200 px.")
    return image


def validate_points(points: list[dict]) -> list[tuple[int, int]]:
    if not isinstance(points, list) or len(points) != 5:
        raise ValueError("Marque exatamente cinco pontos: centro primeiro, depois quatro pontos externos.")
    normalized: list[tuple[int, int]] = []
    for point in points:
        if not isinstance(point, dict):
            raise ValueError("Coordenada de ponto inválida.")
        x, y = point.get("x"), point.get("y")
        if isinstance(x, bool) or isinstance(y, bool) or not isinstance(x, int) or not isinstance(y, int):
            raise ValueError("Coordenadas devem ser inteiros normalizados entre 0 e 10000.")
        if not (0 <= x <= 10000 and 0 <= y <= 10000):
            raise ValueError("Coordenada fora da fotografia.")
        normalized.append((x, y))
    cx, cy = normalized[0]
    if abs(cx - 5000) > 2200 or abs(cy - 5000) > 2200:
        raise ValueError("O primeiro ponto precisa ficar próximo do centro do objeto.")
    distances = [((x - 5000) ** 2 + (y - 5000) ** 2) for x, y in normalized[1:]]
    if distances != sorted(distances):
        raise ValueError("Marque os quatro pontos externos em ordem crescente de distância do centro.")
    if len(set(normalized)) != 5:
        raise ValueError("Os cinco pontos precisam ser diferentes.")
    return normalized


def extract_fingerprint(image: np.ndarray, points: list[dict]) -> dict:
    coords = validate_points(points)
    h, w = image.shape[:2]
    orb = cv2.ORB_create(nfeatures=ORB_FEATURES, scaleFactor=1.2, nlevels=8, fastThreshold=7)
    radius = max(42, int(min(h, w) * 0.105))
    anchors = []
    for x_norm, y_norm in coords:
        x = round(x_norm * (w - 1) / 10000)
        y = round(y_norm * (h - 1) / 10000)
        x1, x2 = max(0, x - radius), min(w, x + radius)
        y1, y2 = max(0, y - radius), min(h, y + radius)
        patch = image[y1:y2, x1:x2]
        _kp, desc = orb.detectAndCompute(patch, None)
        if desc is None or len(desc) < 4:
            raise ValueError("Um dos cinco pontos não tem detalhes visuais suficientes. Escolha um objeto impresso ou texturizado, com boa iluminação.")
        anchors.append(base64.b64encode(desc[:80].tobytes()).decode("ascii"))
    global_kp, global_desc = orb.detectAndCompute(image, None)
    if global_desc is None or len(global_desc) < 20:
        raise ValueError("A fotografia precisa conter detalhes suficientes em toda a superfície.")
    global_kp = global_kp[:len(global_desc[:ORB_FEATURES])]
    return {
        "version": 1,
        "anchors": anchors,
        "points": [{"x": x, "y": y} for x, y in coords],
        "global_descriptors": base64.b64encode(global_desc[:ORB_FEATURES].tobytes()).decode("ascii"),
        "global_keypoints": [[round(k.pt[0], 2), round(k.pt[1], 2)] for k in global_kp],
        "descriptor_bytes": 32,
    }


def match_fingerprint(fingerprint: dict, image: np.ndarray) -> tuple[bool, int, int]:
    anchors = fingerprint.get("anchors")
    if fingerprint.get("version") != 1 or not isinstance(anchors, list) or len(anchors) != 5:
        return False, 0, 0
    orb = cv2.ORB_create(nfeatures=ORB_FEATURES, scaleFactor=1.2, nlevels=8, fastThreshold=7)
    _kp, query = orb.detectAndCompute(image, None)
    if query is None or len(query) < 20:
        return False, 0, 0
    matcher = cv2.BFMatcher(cv2.NORM_HAMMING)
    try:
        global_raw = base64.b64decode(fingerprint["global_descriptors"], validate=True)
        global_reference = np.frombuffer(global_raw, dtype=np.uint8).reshape((-1, 32))
        reference_points = np.asarray(fingerprint["global_keypoints"], dtype=np.float32)
        if len(reference_points) != len(global_reference):
            return False, 0, 0
    except Exception:
        return False, 0, 0
    global_pairs = matcher.knnMatch(global_reference, query, k=2)
    global_good = [m for pair in global_pairs if len(pair) == 2 for m, n in [pair]
                   if m.distance < 0.78 * n.distance and m.distance <= 58]
    inliers = 0
    if len(global_good) >= 8:
        src = np.float32([reference_points[m.queryIdx] for m in global_good]).reshape(-1, 1, 2)
        dst = np.float32([_kp[m.trainIdx].pt for m in global_good]).reshape(-1, 1, 2)
        _homography, mask = cv2.findHomography(src, dst, cv2.RANSAC, 5.0)
        if mask is not None:
            inliers = int(mask.ravel().sum())
    matched_anchors = 0
    for encoded in anchors:
        try:
            raw = base64.b64decode(encoded, validate=True)
            reference = np.frombuffer(raw, dtype=np.uint8).reshape((-1, 32))
        except Exception:
            return False, 0, 0
        pairs = matcher.knnMatch(reference, query, k=2)
        good = [m for pair in pairs if len(pair) == 2 for m, n in [pair]
                if m.distance < 0.78 * n.distance and m.distance <= 58]
        if len(good) >= 1:
            matched_anchors += 1
    return len(global_good) >= 12 and inliers >= 8 and matched_anchors >= 2, matched_anchors, inliers
