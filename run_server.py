"""Inicializador do Servidor Central + PWA Offline NxBr."""

from __future__ import annotations

import os
import sys
from pathlib import Path

# Garante src/ no PYTHONPATH ao executar diretamente
ROOT = Path(__file__).resolve().parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import uvicorn  # noqa: E402
from nxbr.server.app import create_app  # noqa: E402


def main() -> None:
    host = os.environ.get("NXBR_HOST", "127.0.0.1")
    port = int(os.environ.get("NXBR_PORT", "8000"))
    app = create_app()
    uvicorn.run(app, host=host, port=port, log_level="info")


if __name__ == "__main__":
    main()
