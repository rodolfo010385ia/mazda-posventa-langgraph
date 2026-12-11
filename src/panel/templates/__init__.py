"""Motor mínimo de plantillas con escape obligatorio de todo valor interpolado.

Regla única: el marcado de confianza solo nace de literales de este paquete (``Html``) y
cualquier otro valor pasa por ``html.escape(..., quote=True)``. No existe un filtro de
marcado crudo ni una vía para insertar texto sin escapar.
"""

from __future__ import annotations

import html
import json
from collections.abc import Iterable, Mapping
from typing import Any

from src.agent.tools.fastapi_client import sanitize_payload


class Html(str):
    """Fragmento ya compuesto por este motor; nunca se construye a partir de datos externos."""

    __slots__ = ()


def esc(value: Any) -> Html:
    """Escapa cualquier valor; los fragmentos ``Html`` ya escapados se conservan."""
    if isinstance(value, Html):
        return value
    if value is None:
        return Html("")
    return Html(html.escape(str(value), quote=True))


def render(template: str, **values: Any) -> Html:
    """Sustituye ``{nombre}`` en una plantilla literal escapando cada valor."""
    return Html(template.format_map({key: esc(value) for key, value in values.items()}))


def join(parts: Iterable[Any], separator: str = "") -> Html:
    return Html(esc(separator).join(esc(part) for part in parts))


def pretty_json(value: Any) -> Html:
    """JSON sanitizado (PII enmascarada) y escapado para mostrarse en ``<pre>``."""
    return esc(json.dumps(sanitize_payload(value), ensure_ascii=False, indent=2, sort_keys=True, default=str))


def attrs(mapping: Mapping[str, Any]) -> Html:
    """Atributos HTML con nombres literales y valores escapados; ``True`` produce atributo booleano."""
    rendered = []
    for name, value in mapping.items():
        if value is False or value is None:
            continue
        rendered.append(esc(name) if value is True else render('{name}="{value}"', name=name, value=value))
    return join(rendered, " ")
