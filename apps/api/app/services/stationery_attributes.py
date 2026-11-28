"""Catalog-backed attributes for the public stationery request form.

The V2 workbook stores product characteristics in literal descriptions, not a
second variant table.  This module deliberately exposes only terms found in a
catalog row: it never completes a colour, size, or presentation from a guess.
"""
from __future__ import annotations

import re
from collections import OrderedDict


_RULES = (
    ("rayado", "Tipo de rayado", r"\b(CUADRICULADO|RAYADO|DOBLE RAYA|DECROLY|PENTAGRAMADO|MUSICA)\b"),
    ("tamano", "Tamaño", r"\b(A\s*-?\s*[345]|OFICIO|CARTA|MEDIA CARTA)\b"),
    ("hojas", "Número de hojas", r"\b(\d{1,4})\s*(?:HJ\.?S?|HOJAS)\b"),
    ("encuadernacion", "Tipo de encuadernación", r"\b(ANILLADO|ESPIRAL|GRAPADO|EMPASTADO)\b"),
    ("portada", "Portada", r"\b(DISEÑOS?|SOLIDO)\b"),
    ("estilo_diseno", "Estilo de diseño", r"\b(NIÑ[OA]|INFANTIL|HOMBRE|MUJER)\b"),
    ("color", "Color", r"\b(ROJO|AZUL|NEGRO|VERDE|AMARILLO|BLANCO|ROSADO|MORADO|NARANJA|CELESTE|SURTIDO|COLORES)\b"),
    ("punta", "Tipo de punta", r"\b(PUNTA\s+[A-Z0-9.,-]+|\d+(?:[.,]\d+)?\s*MM|GEL|BOLIGRAFO)\b"),
)


def catalog_attributes(*texts: str) -> list[dict[str, object]]:
    """Return de-duplicated, literal attribute choices present in *texts*."""
    source = " ".join(text for text in texts if text).upper()
    result: list[dict[str, object]] = []
    for key, label, pattern in _RULES:
        values = OrderedDict()
        for match in re.finditer(pattern, source, flags=re.IGNORECASE):
            value = re.sub(r"\s+", " ", match.group(1)).strip().upper()
            if key == "portada":
                value = "Con diseño" if value.startswith("DISE") else "Sin diseño"
            elif key == "estilo_diseno":
                value = {"NIÑO": "Hombre", "NIÑA": "Mujer"}.get(value, value.title())
            elif key == "tamano":
                value = value.replace(" ", "").replace("A-", "A-")
            elif key == "hojas":
                value = f"{value} hojas"
            values[value.casefold()] = value
        if values:
            result.append({"key": key, "label": label, "options": list(values.values())})
    return result
