"""Punto de entrada CLI del agente operativo Posventa Mazda."""

from __future__ import annotations

import argparse
import sys


def build_parser() -> argparse.ArgumentParser:
    """Construye el analizador de argumentos CLI."""
    parser = argparse.ArgumentParser(
        description="Agente ambiental de supervisión operativa y escalamiento Posventa Mazda."
    )
    parser.add_argument("--mode", choices=("chat", "tick"), default="chat", help="Modo de ejecución.")
    parser.add_argument("--thread-id", default="syn-064-default", help="Identificador de hilo persistente.")
    parser.add_argument("--resume", action="store_true", help="Reanudar ejecución tras una pausa humana.")
    parser.add_argument("--export-graph", action="store_true", help="Exportar diagrama Mermaid del grafo.")
    return parser


def main() -> int:
    """Ejecuta la interfaz CLI (esqueleto inicial pendiente de Fase 2)."""
    parser = build_parser()
    parser.parse_args()
    print("Estructura inicial lista. Implementación del grafo pendiente de Fase 2 (ver docs/ROADMAP.md).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
