"""Safe Excel import and tenant-scoped lookup for stationery catalogs.

The workbook is fully validated before any rows are persisted. Activation is a
separate operation so an invalid or partially imported file can never replace
the current catalog.
"""

from __future__ import annotations

import hashlib
import io
import re
import unicodedata
import uuid
import zipfile
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import BinaryIO, Iterable, Iterator, Mapping, Protocol, Sequence

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from ..models import Client, now_utc
from ..models_stationery import StationeryCatalogAudit, StationeryCatalogItem, StationeryCatalogPresentation, StationeryCatalogVersion


MAX_XLSX_BYTES = 25 * 1024 * 1024
MAX_XLSX_UNCOMPRESSED_BYTES = 250 * 1024 * 1024
MAX_XLSX_ARCHIVE_ENTRIES = 10_000
MAX_CATALOG_ROWS = 250_000
MAX_PRICE_DECIMAL_PLACES = 4
REQUIRED_FIELDS = ("code", "description", "brand", "presentation", "price", "availability")
PRECIOS02_REQUIRED_FIELDS = ("code", "description", "brand", "availability", "price_1", "price_2", "price_3")
NORMALIZED_REQUIRED_FIELDS = (
    "code", "description", "brand", "availability", "presentation", "commercial_quantity",
    "physical_quantity", "price", "catalog_status", "original_record",
)

HEADER_ALIASES = {
    "codigo": "code",
    "cod": "code",
    "sku": "code",
    "descripcion": "description",
    "producto": "description",
    "marca": "brand",
    "presentacion": "presentation",
    "precio": "price",
    "precio venta": "price",
    "precio venta 1": "price_1",
    "precio venta 2": "price_2",
    "precio venta 3": "price_3",
    "hay s": "availability",
    "disponibilidad": "availability",
    "registro original": "original_record",
    "abrev normalizada": "presentation",
    "cantidad original": "commercial_quantity",
    "unidades fisicas": "physical_quantity",
    "precio presentacion s": "price",
    "estado": "catalog_status",
    "observacion": "observation",
    "venta unitaria registrada": "unit_sale_registered",
}


class CatalogImportError(ValueError):
    """A workbook cannot be imported without changing or guessing its data."""

    def __init__(self, errors: Sequence[str]):
        self.errors = list(errors)
        super().__init__("; ".join(self.errors))


@dataclass(frozen=True)
class ValidatedPresentation:
    label: str
    quantity: int
    price: Decimal
    source_column: str
    source_text: str
    # V2 keeps commercial count, physical contents and price separate.  The
    # default values keep historical PRECIOS02 snapshots readable.
    physical_quantity: int | None = None
    catalog_status: str = "VALIDADO"
    observation: str = ""
    unit_sale_registered: bool = False


@dataclass(frozen=True)
class ValidatedCatalogRow:
    row_number: int
    code: str
    description: str
    description_normalized: str
    brand: str
    presentation: str
    price: Decimal
    availability_source: str
    is_available: bool
    source_data: dict
    presentations: tuple[ValidatedPresentation, ...] = ()


@dataclass(frozen=True)
class ValidatedCatalog:
    filename: str
    sha256: str
    sheet_name: str
    rows: tuple[ValidatedCatalogRow, ...]
    headers: dict[str, str]


@dataclass(frozen=True)
class CatalogProduct:
    code: str
    description: str
    brand: str
    presentation: str
    price: Decimal
    is_available: bool
    catalog_version: int
    presentations: tuple[ValidatedPresentation, ...] = ()


@dataclass(frozen=True)
class CatalogInspection:
    catalog: ValidatedCatalog | None
    errors: tuple[str, ...]
    duplicate_codes: tuple[str, ...]
    total_rows: int


class StationeryCatalogProvider(Protocol):
    """Stable contract for the Excel snapshot and a future private server."""

    def get_by_code(self, client_id: uuid.UUID, code: str) -> CatalogProduct | None: ...

    def search_description(
        self, client_id: uuid.UUID, description: str, *, limit: int = 20
    ) -> list[CatalogProduct]: ...

    def approximate_candidates(
        self, client_id: uuid.UUID, *, limit: int = 10_000
    ) -> list[CatalogProduct]: ...


def normalize_search_text(value: str) -> str:
    decomposed = unicodedata.normalize("NFKD", value.casefold())
    plain = "".join(character for character in decomposed if not unicodedata.combining(character))
    return " ".join(re.findall(r"[a-z0-9]+", plain))


def _header_key(value: object) -> str:
    return normalize_search_text(str(value).strip()) if value is not None else ""


def resolve_headers(values: Sequence[object]) -> dict[str, int]:
    resolved: dict[str, int] = {}
    duplicate_fields: set[str] = set()
    for index, value in enumerate(values):
        field = HEADER_ALIASES.get(_header_key(value))
        if not field:
            continue
        if field in resolved:
            duplicate_fields.add(field)
        else:
            resolved[field] = index
    errors = []
    missing = [field for field in REQUIRED_FIELDS if field not in resolved]
    if missing:
        errors.append(f"Faltan columnas obligatorias: {', '.join(missing)}")
    if duplicate_fields:
        errors.append(f"Columnas duplicadas: {', '.join(sorted(duplicate_fields))}")
    if errors:
        raise CatalogImportError(errors)
    return resolved


def _resolve_header_row(values: Sequence[object]) -> tuple[str, dict[str, int]] | None:
    resolved: dict[str, int] = {}
    duplicates: set[str] = set()
    for index, value in enumerate(values):
        field = HEADER_ALIASES.get(_header_key(value))
        if not field:
            continue
        if field in resolved:
            duplicates.add(field)
        else:
            resolved[field] = index
    if duplicates:
        raise CatalogImportError([f"Columnas duplicadas: {', '.join(sorted(duplicates))}"])
    if all(field in resolved for field in NORMALIZED_REQUIRED_FIELDS):
        return "normalized", resolved
    if all(field in resolved for field in PRECIOS02_REQUIRED_FIELDS):
        return "precios02", resolved
    if all(field in resolved for field in REQUIRED_FIELDS):
        return "legacy", resolved
    return None


def _required_text(value: object, field: str, row_number: int) -> str:
    if not isinstance(value, str):
        raise ValueError(f"fila {row_number}: {field} debe estar guardado como texto")
    result = value.strip()
    if not result:
        raise ValueError(f"fila {row_number}: {field} está vacío")
    return result


def _code(value: object, row_number: int) -> str:
    if not isinstance(value, str):
        raise ValueError(f"fila {row_number}: código debe estar guardado como texto")
    if not value.strip():
        raise ValueError(f"fila {row_number}: código está vacío")
    if value != value.strip():
        raise ValueError(f"fila {row_number}: código contiene espacios externos; corríjalo en el archivo")
    if value.startswith("="):
        raise ValueError(f"fila {row_number}: código no puede ser una fórmula")
    return value


def _optional_text(value: object, field: str, row_number: int) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError(f"fila {row_number}: {field} debe estar guardado como texto")
    result = value.strip()
    if result.startswith("="):
        raise ValueError(f"fila {row_number}: {field} no puede ser una fórmula")
    return result


def _price(value: object, row_number: int) -> Decimal:
    if isinstance(value, bool) or value is None:
        raise ValueError(f"fila {row_number}: precio inválido")
    if isinstance(value, str):
        raw = value.strip()
        if not raw or not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", raw):
            raise ValueError(f"fila {row_number}: precio debe ser decimal sin moneda ni separadores")
    elif isinstance(value, (int, float, Decimal)):
        raw = str(value)
    else:
        raise ValueError(f"fila {row_number}: precio inválido")
    try:
        price = Decimal(raw)
    except InvalidOperation as exc:
        raise ValueError(f"fila {row_number}: precio inválido") from exc
    if not price.is_finite() or price < 0:
        raise ValueError(f"fila {row_number}: precio debe ser finito y no negativo")
    if max(0, -price.as_tuple().exponent) > MAX_PRICE_DECIMAL_PLACES:
        raise ValueError(f"fila {row_number}: precio admite máximo {MAX_PRICE_DECIMAL_PLACES} decimales")
    # Numeric(18, 4) admits at most 14 integer digits. Check the numeric
    # magnitude as well as the scale so exponential Decimal/float values cannot
    # pass validation and fail later during persistence.
    if price and price.adjusted() >= 14:
        raise ValueError(f"fila {row_number}: precio excede 14 dígitos enteros")
    return price


def _availability(value: object, row_number: int) -> tuple[str, bool]:
    if not isinstance(value, str):
        raise ValueError(f"fila {row_number}: Hay S debe ser texto S o N")
    source = value.strip().upper()
    if source not in {"S", "N"}:
        raise ValueError(f"fila {row_number}: Hay S debe ser S o N")
    return source, source == "S"


def _positive_integer(value: object, field: str, row_number: int, *, allow_blank: bool = False) -> int | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        if allow_blank:
            return None
        raise ValueError(f"fila {row_number}: {field} está vacío")
    if isinstance(value, bool):
        raise ValueError(f"fila {row_number}: {field} debe ser entero positivo")
    raw = str(value).strip().replace(",", "")
    if not re.fullmatch(r"[0-9]+", raw) or int(raw) <= 0:
        raise ValueError(f"fila {row_number}: {field} debe ser entero positivo")
    return int(raw)


def _catalog_status(value: object, row_number: int) -> str:
    if not isinstance(value, str):
        raise ValueError(f"fila {row_number}: estado debe ser VALIDADO, REVISAR o SIN STOCK")
    status = value.strip().upper()
    if status not in {"VALIDADO", "REVISAR", "SIN STOCK"}:
        raise ValueError(f"fila {row_number}: estado debe ser VALIDADO, REVISAR o SIN STOCK")
    return status


def _yes_no(value: object, field: str, row_number: int) -> bool:
    if not isinstance(value, str):
        raise ValueError(f"fila {row_number}: {field} debe ser SÍ o NO REGISTRADA")
    normalized = normalize_search_text(value)
    if normalized in {"si", "s"}:
        return True
    if normalized in {"no", "no registrada"}:
        return False
    raise ValueError(f"fila {row_number}: {field} debe ser SÍ o NO REGISTRADA")


_GROUPED_INTEGER = r"(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)"
_GROUPED_DECIMAL = r"(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.[0-9]+)?"
_PRICE_EXPRESSION = re.compile(
    rf"^\s*([A-Za-zÁÉÍÓÚÑáéíóúñ.]+)\s+({_GROUPED_INTEGER})\s*=\s*({_GROUPED_DECIMAL})\s*$"
)


def parse_price_expression(value: object, row_number: int, column_name: str) -> ValidatedPresentation:
    if not isinstance(value, str):
        raise ValueError(f"fila {row_number}: {column_name} debe tener formato PRESENTACIÓN CANTIDAD = PRECIO")
    match = _PRICE_EXPRESSION.fullmatch(value)
    if not match:
        raise ValueError(f"fila {row_number}: {column_name} tiene formato inválido: {value!r}")
    raw_label, raw_quantity, raw_price = match.groups()
    label = raw_label.upper().rstrip(".")
    quantity = int(raw_quantity.replace(",", ""))
    price = _price(raw_price.replace(",", ""), row_number)
    if quantity <= 0:
        raise ValueError(f"fila {row_number}: {column_name} tiene cantidad no positiva")
    return ValidatedPresentation(label, quantity, price, column_name, value)


def validate_catalog_rows(
    rows: Iterable[Sequence[object]], header_indexes: Mapping[str, int], *, first_row_number: int = 2
) -> tuple[ValidatedCatalogRow, ...]:
    validated: list[ValidatedCatalogRow] = []
    errors: list[str] = []
    seen_codes: dict[str, int] = {}
    for row_number, values in enumerate(rows, start=first_row_number):
        if not any(value is not None and str(value).strip() for value in values):
            continue
        if len(validated) >= MAX_CATALOG_ROWS:
            errors.append(f"El catálogo excede el máximo de {MAX_CATALOG_ROWS} artículos")
            break
        try:
            def cell(field: str) -> object:
                index = header_indexes[field]
                return values[index] if index < len(values) else None

            # Codes must remain text. Numeric Excel cells have already lost any
            # leading zeros, so accepting them would silently alter identifiers.
            code = _code(cell("code"), row_number)
            description = _required_text(cell("description"), "descripción", row_number)
            if description.startswith("="):
                raise ValueError(f"fila {row_number}: descripción no puede ser una fórmula")
            brand = _optional_text(cell("brand"), "marca", row_number)
            presentation = _optional_text(cell("presentation"), "presentación", row_number)
            price = _price(cell("price"), row_number)
            availability_source, is_available = _availability(cell("availability"), row_number)
            if code in seen_codes:
                raise ValueError(
                    f"fila {row_number}: código duplicado {code!r}; primera aparición en fila {seen_codes[code]}"
                )
            seen_codes[code] = row_number
            validated.append(
                ValidatedCatalogRow(
                    row_number=row_number,
                    code=code,
                    description=description,
                    description_normalized=normalize_search_text(description),
                    brand=brand,
                    presentation=presentation,
                    price=price,
                    availability_source=availability_source,
                    is_available=is_available,
                    source_data={
                        "code": code,
                        "description": description,
                        "brand": brand,
                        "presentation": presentation,
                        "price": str(price),
                        "availability": availability_source,
                    },
                    presentations=(ValidatedPresentation(presentation, 1, price, "Precio", str(cell("price"))),) if presentation else (),
                )
            )
        except (KeyError, ValueError) as exc:
            errors.append(str(exc))
            if len(errors) >= 100:
                errors.append("Se omitieron errores adicionales después de los primeros 100")
                break
    if not validated and not errors:
        errors.append("El catálogo no contiene artículos")
    if errors:
        raise CatalogImportError(errors)
    return tuple(validated)


def validate_precios02_rows(
    rows: Iterable[Sequence[object]], header_indexes: Mapping[str, int], *, first_row_number: int
) -> tuple[ValidatedCatalogRow, ...]:
    validated: list[ValidatedCatalogRow] = []
    errors: list[str] = []
    seen_codes: dict[str, int] = {}
    for row_number, values in enumerate(rows, start=first_row_number):
        if not any(value is not None and str(value).strip() for value in values):
            continue
        if len(validated) >= MAX_CATALOG_ROWS:
            errors.append(f"El catálogo excede el máximo de {MAX_CATALOG_ROWS} artículos")
            break
        try:
            def cell(field: str) -> object:
                index = header_indexes[field]
                return values[index] if index < len(values) else None

            code = _code(cell("code"), row_number)
            description = _required_text(cell("description"), "descripción", row_number)
            brand = _optional_text(cell("brand"), "marca", row_number)
            availability_source, is_available = _availability(cell("availability"), row_number)
            if code in seen_codes:
                raise ValueError(
                    f"fila {row_number}: código duplicado {code!r}; primera aparición en fila {seen_codes[code]}"
                )
            presentations: list[ValidatedPresentation] = []
            seen_presentations: set[tuple[str, int]] = set()
            raw_prices: dict[str, str | None] = {}
            for position, field in enumerate(("price_1", "price_2", "price_3"), start=1):
                raw = cell(field)
                raw_prices[field] = str(raw) if raw is not None else None
                if raw is None or (isinstance(raw, str) and not raw.strip()):
                    continue
                parsed = parse_price_expression(raw, row_number, f"Precio Venta {position}")
                key = (parsed.label, parsed.quantity)
                if key in seen_presentations:
                    raise ValueError(
                        f"fila {row_number}: presentación duplicada {parsed.label} {parsed.quantity}"
                    )
                seen_presentations.add(key)
                presentations.append(parsed)
            if not presentations:
                raise ValueError(f"fila {row_number}: no contiene precios válidos")
            seen_codes[code] = row_number
            primary = presentations[0]
            validated.append(ValidatedCatalogRow(
                row_number=row_number,
                code=code,
                description=description,
                description_normalized=normalize_search_text(description),
                brand=brand,
                presentation=primary.label,
                price=primary.price,
                availability_source=availability_source,
                is_available=is_available,
                source_data={
                    "code": code, "description": description, "brand": brand,
                    "availability": availability_source, **raw_prices,
                },
                presentations=tuple(presentations),
            ))
        except (KeyError, ValueError) as exc:
            errors.append(str(exc))
            if len(errors) >= 250:
                errors.append("Se omitieron errores adicionales después de los primeros 250")
                break
    if not validated and not errors:
        errors.append("El catálogo no contiene artículos")
    if errors:
        raise CatalogImportError(errors)
    return tuple(validated)


def validate_normalized_rows(
    rows: Iterable[Sequence[object]], header_indexes: Mapping[str, int], *, first_row_number: int
) -> tuple[ValidatedCatalogRow, ...]:
    """Validate PRECIOS02_NORMALIZADO_V2 without reconstructing any price.

    It is one row per commercial presentation, unlike the legacy workbook
    which is one row per SKU.  A pending physical content (REVISAR) is kept as
    an auditable record but is deliberately not a selectable offer.
    """
    grouped: dict[str, list[tuple[int, Sequence[object]]]] = {}
    errors: list[str] = []
    for row_number, values in enumerate(rows, start=first_row_number):
        if any(value is not None and str(value).strip() for value in values):
            code_index = header_indexes["code"]
            grouped.setdefault(str(values[code_index]) if code_index < len(values) else "", []).append((row_number, values))
    validated: list[ValidatedCatalogRow] = []
    for code_key, entries in grouped.items():
        try:
            first_number, first_values = entries[0]
            def first(field: str) -> object:
                index = header_indexes[field]
                return first_values[index] if index < len(first_values) else None
            code = _code(first("code"), first_number)
            description = _required_text(first("description"), "descripción", first_number)
            brand = _optional_text(first("brand"), "marca", first_number)
            availability_source, is_available = _availability(first("availability"), first_number)
            presentations: list[ValidatedPresentation] = []
            source_rows: list[dict[str, object]] = []
            for row_number, values in entries:
                def cell(field: str) -> object:
                    index = header_indexes[field]
                    return values[index] if index < len(values) else None
                if _code(cell("code"), row_number) != code:
                    raise ValueError(f"fila {row_number}: código no coincide con su agrupación")
                if _required_text(cell("description"), "descripción", row_number) != description or _optional_text(cell("brand"), "marca", row_number) != brand:
                    raise ValueError(f"fila {row_number}: descripción o marca no coincide para código {code!r}")
                row_availability, _ = _availability(cell("availability"), row_number)
                if row_availability != availability_source:
                    raise ValueError(f"fila {row_number}: disponibilidad no coincide para código {code!r}")
                label = _required_text(cell("presentation"), "presentación", row_number).upper()
                commercial_quantity = _positive_integer(cell("commercial_quantity"), "cantidad comercial", row_number)
                physical_quantity = _positive_integer(cell("physical_quantity"), "unidades físicas", row_number, allow_blank=True)
                price = _price(cell("price"), row_number)
                status = _catalog_status(cell("catalog_status"), row_number)
                original_record = _required_text(cell("original_record"), "registro original", row_number)
                observation = _optional_text(cell("observation"), "observación", row_number)
                unit_sale = _yes_no(cell("unit_sale_registered"), "venta unitaria registrada", row_number)
                if status == "VALIDADO" and physical_quantity is None:
                    raise ValueError(f"fila {row_number}: VALIDADO requiere unidades físicas confirmadas")
                if status == "SIN STOCK" and is_available:
                    raise ValueError(f"fila {row_number}: SIN STOCK requiere Hay S = N")
                if status != "SIN STOCK" and not is_available:
                    raise ValueError(f"fila {row_number}: Hay S = N requiere estado SIN STOCK")
                presentations.append(ValidatedPresentation(
                    label, commercial_quantity, price, "Presentaciones", original_record,
                    physical_quantity, status, observation, unit_sale,
                ))
                source_rows.append({
                    "row_number": row_number, "original_record": original_record,
                    "presentation": label, "commercial_quantity": commercial_quantity,
                    "physical_quantity": physical_quantity, "price_per_presentation": str(price),
                    "status": status, "observation": observation,
                    "unit_sale_registered": unit_sale,
                })
            if not presentations:
                raise ValueError(f"fila {first_number}: no contiene presentaciones")
            primary = presentations[0]
            validated.append(ValidatedCatalogRow(
                row_number=first_number, code=code, description=description,
                description_normalized=normalize_search_text(description), brand=brand,
                presentation=primary.label, price=primary.price,
                availability_source=availability_source, is_available=is_available,
                source_data={"format": "PRECIOS02_NORMALIZADO_V2", "presentations": source_rows},
                presentations=tuple(presentations),
            ))
        except (KeyError, ValueError) as exc:
            errors.append(str(exc))
            if len(errors) >= 250:
                errors.append("Se omitieron errores adicionales después de los primeros 250")
                break
    if not validated and not errors:
        errors.append("El catálogo no contiene artículos")
    if errors:
        raise CatalogImportError(errors)
    return tuple(validated)


def validate_xlsx(source: bytes | BinaryIO, filename: str, *, sheet_name: str | None = None) -> ValidatedCatalog:
    try:
        from openpyxl import load_workbook
    except ImportError as exc:  # pragma: no cover - depends on deployment packaging
        raise RuntimeError("openpyxl es necesario para importar archivos .xlsx") from exc

    safe_filename = Path(filename).name
    if not safe_filename.lower().endswith(".xlsx"):
        raise CatalogImportError(["El archivo debe tener extensión .xlsx"])
    data = source if isinstance(source, bytes) else source.read()
    if not data or len(data) > MAX_XLSX_BYTES:
        raise CatalogImportError([f"El archivo debe tener entre 1 byte y {MAX_XLSX_BYTES} bytes"])
    if not data.startswith(b"PK"):
        raise CatalogImportError(["El archivo no tiene una firma XLSX válida"])
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            entries = archive.infolist()
            if len(entries) > MAX_XLSX_ARCHIVE_ENTRIES:
                raise CatalogImportError(["El archivo XLSX contiene demasiadas entradas internas"])
            if sum(entry.file_size for entry in entries) > MAX_XLSX_UNCOMPRESSED_BYTES:
                raise CatalogImportError(["El contenido descomprimido del XLSX excede el límite permitido"])
            if any(entry.flag_bits & 0x1 for entry in entries):
                raise CatalogImportError(["No se admiten archivos XLSX cifrados"])
            if any(".." in Path(entry.filename).parts or entry.filename.startswith(("/", "\\")) for entry in entries):
                raise CatalogImportError(["El archivo XLSX contiene rutas internas inválidas"])
    except zipfile.BadZipFile as exc:
        raise CatalogImportError(["El archivo no tiene una estructura XLSX válida"]) from exc
    try:
        workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=False)
    except Exception as exc:
        raise CatalogImportError(["No se pudo abrir el archivo XLSX"] ) from exc
    try:
        if sheet_name:
            if sheet_name not in workbook.sheetnames:
                raise CatalogImportError([f"No existe la hoja {sheet_name!r}"])
            worksheet = workbook[sheet_name]
        elif len(workbook.sheetnames) == 1:
            worksheet = workbook[workbook.sheetnames[0]]
        else:
            # The normalized V2 is intentionally multi-sheet: only its
            # Presentaciones sheet is an import source; the rest is audit aid.
            candidates = []
            for candidate_name in workbook.sheetnames:
                candidate = workbook[candidate_name]
                for values in candidate.iter_rows(min_row=1, max_row=20, values_only=True):
                    resolved = _resolve_header_row(values)
                    if resolved and resolved[0] == "normalized":
                        candidates.append(candidate)
                        break
            # V2 also ships a filtered "Revisión administrador" sheet with
            # the same columns.  It is audit material, not a second catalog;
            # the full source is explicitly named "Presentaciones".
            named_source = [candidate for candidate in candidates if normalize_search_text(candidate.title) == "presentaciones"]
            if len(named_source) == 1:
                worksheet = named_source[0]
            elif len(candidates) != 1:
                raise CatalogImportError(["El archivo tiene varias hojas; se debe seleccionar una explícitamente"])
            else:
                worksheet = candidates[0]
        header_values = None
        header_indexes = None
        source_format = None
        header_row_number = None
        for row_number, values in enumerate(worksheet.iter_rows(min_row=1, max_row=20, values_only=True), start=1):
            resolved = _resolve_header_row(values)
            if resolved:
                source_format, header_indexes = resolved
                header_values = values
                header_row_number = row_number
                break
        if header_values is None or header_indexes is None or source_format is None or header_row_number is None:
            raise CatalogImportError([
                "No se encontró una fila de encabezados compatible en las primeras 20 filas"
            ])
        data_rows = worksheet.iter_rows(min_row=header_row_number + 1, values_only=True)
        rows = (
            validate_normalized_rows(data_rows, header_indexes, first_row_number=header_row_number + 1)
            if source_format == "normalized" else (
                validate_precios02_rows(data_rows, header_indexes, first_row_number=header_row_number + 1)
                if source_format == "precios02"
                else validate_catalog_rows(data_rows, header_indexes, first_row_number=header_row_number + 1)
            )
        )
        return ValidatedCatalog(
            filename=safe_filename,
            sha256=hashlib.sha256(data).hexdigest(),
            sheet_name=worksheet.title,
            rows=rows,
            headers={field: str(header_values[index]) for field, index in header_indexes.items()},
        )
    finally:
        workbook.close()


def persist_validated_catalog(
    db: Session, client_id: uuid.UUID, catalog: ValidatedCatalog, *, user_id: uuid.UUID | None = None
) -> StationeryCatalogVersion:
    """Persist a validated snapshot without activating it; caller owns commit."""
    next_version = next_catalog_version_number(db, client_id)
    version = StationeryCatalogVersion(
        client_id=client_id,
        version_number=next_version,
        status="validated",
        source_filename=catalog.filename,
        source_sha256=catalog.sha256,
        source_sheet=catalog.sheet_name,
        row_count=len(catalog.rows),
        import_metadata={"headers": catalog.headers},
        created_by_user_id=user_id,
    )
    db.add(version)
    db.flush()
    for row in catalog.rows:
        item = StationeryCatalogItem(
            id=uuid.uuid4(),
            client_id=client_id,
            catalog_version_id=version.id,
            row_number=row.row_number,
            code=row.code,
            description=row.description,
            description_normalized=row.description_normalized,
            brand=row.brand,
            presentation=row.presentation,
            price=row.price,
            availability_source=row.availability_source,
            is_available=row.is_available,
            source_data=row.source_data,
        )
        db.add(item)
        db.add_all([
            StationeryCatalogPresentation(
                client_id=client_id,
                item_id=item.id,
                label=presentation.label,
                quantity=presentation.quantity,
                price=presentation.price,
                position=position,
                source_column=presentation.source_column,
                source_text=presentation.source_text,
                physical_quantity=presentation.physical_quantity,
                catalog_status=presentation.catalog_status,
                observation=presentation.observation,
                unit_sale_registered=presentation.unit_sale_registered,
            )
            for position, presentation in enumerate(row.presentations)
        ])
    db.add(StationeryCatalogAudit(
        client_id=client_id,
        catalog_version_id=version.id,
        user_id=user_id,
        action="imported",
        details={"filename": catalog.filename, "rows": len(catalog.rows), "sha256": catalog.sha256},
    ))
    db.flush()
    return version


def lock_catalog_client(db: Session, client_id: uuid.UUID) -> Client:
    """Serialize catalog mutations for one tenant using its stable client row."""
    client = db.scalar(select(Client).where(Client.id == client_id).with_for_update())
    if client is None:
        raise ValueError("Cliente inexistente")
    return client


def next_catalog_version_number(db: Session, client_id: uuid.UUID) -> int:
    """Allocate a version number while holding the per-client mutation lock."""
    lock_catalog_client(db, client_id)
    return (db.scalar(
        select(func.max(StationeryCatalogVersion.version_number)).where(
            StationeryCatalogVersion.client_id == client_id
        )
    ) or 0) + 1


def activate_catalog(
    db: Session, client_id: uuid.UUID, version_id: uuid.UUID, *, user_id: uuid.UUID | None = None
) -> StationeryCatalogVersion:
    """Atomically switch the active snapshot for one client; caller owns commit."""
    lock_catalog_client(db, client_id)
    target = db.scalar(select(StationeryCatalogVersion).where(
        StationeryCatalogVersion.id == version_id,
        StationeryCatalogVersion.client_id == client_id,
    ))
    if target is None:
        raise ValueError("Versión de catálogo inexistente para el cliente")
    if target.status not in {"validated", "active", "archived"}:
        raise ValueError("La versión no está validada")
    current = db.scalars(select(StationeryCatalogVersion).where(
        StationeryCatalogVersion.client_id == client_id,
        StationeryCatalogVersion.status == "active",
        StationeryCatalogVersion.id != target.id,
    )).all()
    for version in current:
        version.status = "archived"
    db.flush()
    target.status = "active"
    target.activated_at = now_utc()
    db.add(StationeryCatalogAudit(
        client_id=client_id,
        catalog_version_id=target.id,
        user_id=user_id,
        action="activated",
        details={"previous_version_ids": [str(version.id) for version in current]},
    ))
    db.flush()
    return target


class DatabaseStationeryCatalogProvider:
    def __init__(self, db: Session):
        self.db = db

    @staticmethod
    def _product(item: StationeryCatalogItem, version: StationeryCatalogVersion) -> CatalogProduct:
        return CatalogProduct(
            code=item.code,
            description=item.description,
            brand=item.brand,
            presentation=item.presentation,
            price=item.price,
            is_available=item.is_available,
            catalog_version=version.version_number,
            presentations=tuple(
                ValidatedPresentation(
                    row.label, row.quantity, row.price, row.source_column, row.source_text,
                    row.physical_quantity, row.catalog_status, row.observation, row.unit_sale_registered,
                )
                for row in item.presentations
            ),
        )

    def get_by_code(self, client_id: uuid.UUID, code: str) -> CatalogProduct | None:
        row = self.db.execute(
            select(StationeryCatalogItem, StationeryCatalogVersion)
            .options(selectinload(StationeryCatalogItem.presentations))
            .join(StationeryCatalogVersion, StationeryCatalogVersion.id == StationeryCatalogItem.catalog_version_id)
            .where(
                StationeryCatalogItem.client_id == client_id,
                StationeryCatalogItem.code == code,
                StationeryCatalogVersion.client_id == client_id,
                StationeryCatalogVersion.status == "active",
            )
        ).first()
        return self._product(*row) if row else None

    def search_description(
        self, client_id: uuid.UUID, description: str, *, limit: int = 20
    ) -> list[CatalogProduct]:
        term = normalize_search_text(description)
        if not term:
            return []
        safe_limit = min(max(limit, 1), 100)
        rows = self.db.execute(
            select(StationeryCatalogItem, StationeryCatalogVersion)
            .options(selectinload(StationeryCatalogItem.presentations))
            .join(StationeryCatalogVersion, StationeryCatalogVersion.id == StationeryCatalogItem.catalog_version_id)
            .where(
                StationeryCatalogItem.client_id == client_id,
                StationeryCatalogVersion.client_id == client_id,
                StationeryCatalogVersion.status == "active",
                StationeryCatalogItem.description_normalized.contains(term),
            )
            .order_by(StationeryCatalogItem.description_normalized, StationeryCatalogItem.code)
            .limit(safe_limit)
        ).all()
        return [self._product(item, version) for item, version in rows]

    def approximate_candidates(
        self, client_id: uuid.UUID, *, limit: int = 10_000
    ) -> list[CatalogProduct]:
        """Return only this tenant's active products for typo-tolerant matching.

        Scoring remains in the quotation engine.  Keeping the bounded pool in
        this provider preserves the same client/version isolation as exact
        description and code lookups.
        """

        safe_limit = min(max(limit, 1), 10_000)
        rows = self.db.execute(
            select(StationeryCatalogItem, StationeryCatalogVersion)
            .options(selectinload(StationeryCatalogItem.presentations))
            .join(StationeryCatalogVersion, StationeryCatalogVersion.id == StationeryCatalogItem.catalog_version_id)
            .where(
                StationeryCatalogItem.client_id == client_id,
                StationeryCatalogVersion.client_id == client_id,
                StationeryCatalogVersion.status == "active",
            )
            .order_by(StationeryCatalogItem.code)
            .limit(safe_limit)
        ).all()
        return [self._product(item, version) for item, version in rows]
