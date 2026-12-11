"""Punto de entrada local: ``python -m src.panel`` (un solo worker, solo ENV_NAME=dev)."""

from __future__ import annotations

import argparse
import logging
import sys

from dotenv import load_dotenv

from src.agent.config.settings import get_settings


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Panel web local de supervisión operativa (solo DEV).")
    parser.add_argument("--host", default=None, help="Interfaz de escucha (por defecto PANEL_HOST).")
    parser.add_argument("--port", type=int, default=None, help="Puerto (por defecto PANEL_PORT).")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    load_dotenv()
    settings = get_settings()
    if settings.env_name != "dev":
        print("El panel se niega a arrancar: requiere ENV_NAME=dev.", file=sys.stderr)
        return 2
    host = args.host or settings.panel_host
    if host not in {"127.0.0.1", "localhost", "0.0.0.0"}:
        print("El panel solo escucha en 127.0.0.1, localhost o 0.0.0.0 (contenedor).", file=sys.stderr)
        return 2

    import uvicorn

    from src.panel.app import configure_logging, create_app

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    configure_logging()
    # Los candados por thread_id viven en este proceso: un único worker es obligatorio.
    uvicorn.run(create_app(settings), host=host, port=args.port or settings.panel_port, workers=1,
                log_level="info", access_log=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
