"""Tenant-scoped stationery quotation engine.

The engine is deliberately independent from restaurant orders, HTTP routes and
persistence.  It turns a vision transcription into an editable draft using
only products returned by the active catalog provider for the supplied client.
WhatsApp and durable quotation storage are intentionally left to later layers.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from decimal import Decimal
from difflib import SequenceMatcher
from enum import StrEnum

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from ..models_stationery import StationeryCatalogItem, StationeryCatalogVersion
from .stationery_catalog import (
    CatalogProduct,
    DatabaseStationeryCatalogProvider,
    StationeryCatalogProvider,
    ValidatedPresentation,
    normalize_search_text,
)
from .stationery_vision import ExtractedStationeryLine, Legibility, StationeryListExtraction, commercial_quantity_units


MONEY_QUANTUM = Decimal("0.0001")
MAX_CANDIDATES = 5
AUTO_MATCH_SCORE = Decimal("0.88")
AUTO_MATCH_MARGIN = Decimal("0.12")
MIN_CANDIDATE_SCORE = Decimal("0.35")
MAX_APPROXIMATE_POOL = 10_000

# The active catalog has no category column.  These deliberately small,
# commercial aliases classify only product families that can be identified
# safely from their literal descriptions; unknown families continue through
# the conservative text matching path instead of being guessed.
_CATEGORY_ALIASES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("pennant", ("banderin", "banderines")),
    ("tongue_depressor", ("bajalengua", "bajalenguas")),
    ("watercolor", ("acuarela", "acuarelas")),
    ("notebook", ("cuaderno", "cuadernos")),
    ("eraser", ("borrador", "borradores", "goma", "gomas")),
    # These are the same stationery item.  Do not broaden this family to
    # "sacagrapas", which is a staple remover and not a sharpener.
    ("sharpener", ("tajador", "tajadores", "sacapuntas")),
    ("staple_remover", ("sacagrapas",)),
    ("ruler", ("regla", "reglas", "escalimetro", "escalimetros")),
    ("marker", ("plumon", "plumones", "marcador", "marcadores")),
    ("pen", ("lapicero", "lapiceros", "boligrafo", "boligrafos")),
    ("crayon", ("crayon", "crayones", "cera", "ceras")),
    ("glue", ("pegamento", "silicona")),
    ("scissors", ("tijera", "tijeras")),
    ("paper", ("papel", "bond")),
    ("folder", ("folder", "fólder", "archivador", "archivadores")),
    ("cardstock", ("cartulina", "cartulinas")),
)
_COLOR_ALIASES = ("color", "colores")
_PENCIL_ALIASES = ("lapiz", "lapices")
_DECISIVE_ATTRIBUTE_ALIASES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("grid", ("cuadriculado", "cuadriculada", "cuadriculados", "cuadriculadas")),
    ("ruled", ("rayado", "rayada", "rayados", "rayadas")),
    ("plain", ("liso", "lisa", "lisos", "lisas")),
    ("hb", ("hb",)),
    ("2b", ("2b",)),
    ("triangular", ("triangular",)),
    ("hexagonal", ("hexagonal",)),
    ("thick", ("grueso", "gruesa", "gruesos", "gruesas")),
    ("thin", ("delgado", "delgada", "delgados", "delgadas", "fino", "fina")),
)

# These are verified, bidirectional commercial names for the same stationery
# family.  They expand a catalog search only; they never bypass tenant scope,
# brand checks, or the normal confidence rules used to select a product.
_SEARCH_SYNONYMS: tuple[tuple[str, str], ...] = (
    ("tajador", "sacapuntas"),
)


class QuotationError(ValueError):
    """The requested draft edit is invalid or crosses the catalog boundary."""


class QuotationStatus(StrEnum):
    DRAFT = "draft"


class ReviewStatus(StrEnum):
    MATCHED = "matched"
    NEEDS_SELECTION = "needs_selection"
    NEEDS_PRESENTATION = "needs_presentation"
    NEEDS_REVIEW = "needs_review"
    UNREADABLE = "unreadable"
    NOT_FOUND = "not_found"
    UNAVAILABLE = "unavailable"
    REMOVED = "removed"


@dataclass(frozen=True)
class QuotationPresentation:
    label: str
    units_per_presentation: int
    price: Decimal
    commercial_quantity: int | None = None
    physical_units: int | None = None
    catalog_status: str = "VALIDADO"
    observation: str = ""
    unit_sale_registered: bool = False


@dataclass(frozen=True)
class QuotationPresentationSelection:
    """A priced count of one literal catalog presentation."""

    presentation: QuotationPresentation
    count: int


@dataclass(frozen=True)
class QuotationCandidate:
    code: str
    description: str
    brand: str
    is_available: bool
    catalog_version: int
    presentations: tuple[QuotationPresentation, ...]
    score: Decimal
    match_type: str


@dataclass
class QuotationLine:
    line_number: int
    original_text: str
    original_code: str | None
    original_description: str | None
    original_quantity: int | None
    original_unit_equivalent: int | None
    original_presentation: str | None
    original_brand: str | None
    quantity: int
    selected_code: str | None = None
    selected_description: str | None = None
    selected_brand: str | None = None
    selected_presentation: str | None = None
    presentation_quantity: int | None = None
    unit_price: Decimal | None = None
    selected_presentations: tuple[QuotationPresentationSelection, ...] = ()
    suggested_presentation: QuotationPresentation | None = None
    suggested_presentation_count: int | None = None
    suggested_quantity: int | None = None
    catalog_version: int | None = None
    availability_source: str | None = None
    review_status: ReviewStatus = ReviewStatus.NEEDS_REVIEW
    candidates: tuple[QuotationCandidate, ...] = ()
    subtotal: Decimal = Decimal("0")
    notes: tuple[str, ...] = ()

    @property
    def requested_units(self) -> int:
        # Quantity edits retain the explicit commercial presentation but must
        # recalculate its physical equivalent; never keep the old count.
        return commercial_quantity_units(self.quantity, self.original_presentation) or self.quantity

    @property
    def included_in_total(self) -> bool:
        return self.review_status is ReviewStatus.MATCHED


@dataclass
class StationeryQuotation:
    client_id: uuid.UUID
    original_text: str
    lines: list[QuotationLine]
    document_warnings: tuple[str, ...] = ()
    status: QuotationStatus = QuotationStatus.DRAFT
    total: Decimal = Decimal("0")
    catalog_versions: tuple[int, ...] = ()


def _money(value: Decimal) -> Decimal:
    return value.quantize(MONEY_QUANTUM)


def _presentations(product: CatalogProduct) -> tuple[QuotationPresentation, ...]:
    source = product.presentations
    if not source and product.presentation:
        source = (ValidatedPresentation(product.presentation, 1, product.price, "", ""),)
    return tuple(
        QuotationPresentation(
            row.label, row.physical_quantity or row.quantity, _money(row.price), row.quantity, row.physical_quantity,
            row.catalog_status, row.observation, row.unit_sale_registered,
        )
        for row in source
    )


def _validated_presentations(product: CatalogProduct) -> tuple[QuotationPresentation, ...]:
    rows = _presentations(product)
    # Historical duplicate offers retain their original prices in the catalog,
    # but are not a safe automatic choice.  A seller must clarify which offer
    # applies instead of the engine taking the lower one.
    duplicate_keys = {
        (row.label, row.units_per_presentation)
        for row in rows
        if sum((other.label, other.units_per_presentation) == (row.label, row.units_per_presentation) for other in rows) > 1
    }
    return tuple(
        row for row in rows
        if row.catalog_status == "VALIDADO" and (row.label, row.units_per_presentation) not in duplicate_keys
    )


def _is_direct_unit_presentation(presentation: QuotationPresentation) -> bool:
    """Whether the catalog explicitly offers loose units for auto-pricing.

    A quantity of one alone is insufficient: abbreviated commercial offers can
    still be ambiguous.  The catalog must explicitly call the presentation a
    unit before a request without a presentation may be priced automatically.
    """

    return (
        presentation.units_per_presentation == 1
        and normalize_search_text(presentation.label) in {"uni", "unidad", "unidades"}
    )


def _singular_search_token(token: str) -> str:
    """Return a conservative singular form for a normalized Spanish token.

    The catalog normally uses singular product names while customers commonly
    use plurals.  In particular, ``lápices`` must become ``lapiz`` rather
    than ``lapic``.  This is only a matching/search key; source and catalog
    text are never changed.
    """

    if token.endswith("ces") and len(token) > 4:
        return f"{token[:-3]}z"
    if token.endswith("es") and len(token) > 4:
        return token[:-2]
    if token.endswith("s") and len(token) > 3:
        return token[:-1]
    return token


def _normalized_match_text(value: str) -> str:
    """Normalize accents/punctuation and regular plural forms for matching."""

    return " ".join(_singular_search_token(token) for token in normalize_search_text(value).split())


def _tokens(value: str) -> set[str]:
    # Customer lists commonly pluralize Spanish names while the catalog keeps
    # the singular.  This is a search/scoring normalizer only; displayed and
    # persisted catalog descriptions remain untouched.
    return set(_normalized_match_text(value).split())


def _has_any(tokens: set[str], aliases: tuple[str, ...]) -> bool:
    return bool(tokens.intersection(aliases))


def _product_category(description: str) -> str | None:
    tokens = _tokens(description)
    # Product names such as "banderines de colores" must be classified before
    # the generic "colores" alias is considered a coloured-pencil product.
    for category, aliases in _CATEGORY_ALIASES[:3]:
        if _has_any(tokens, aliases):
            return category
    if _has_any(tokens, _COLOR_ALIASES):
        return "colored_pencils"
    if _has_any(tokens, _PENCIL_ALIASES):
        return "pencil"
    for category, aliases in _CATEGORY_ALIASES[3:]:
        if _has_any(tokens, aliases):
            return category
    return None


def _decisive_attributes(description: str) -> set[str]:
    tokens = _tokens(description)
    attributes = {
        name
        for name, aliases in _DECISIVE_ATTRIBUTE_ALIASES
        if _has_any(tokens, aliases)
    }
    # Sizes and explicit measures identify a materially different school item.
    attributes.update(token for token in tokens if re.fullmatch(r"(?:a\d+|x\d+)", token))
    if "cm" in tokens or "mm" in tokens:
        attributes.update(token for token in tokens if token.isdigit())
        attributes.update(token for token in tokens if token in {"cm", "mm"})
    return attributes


def _has_attribute(product: CatalogProduct, attribute: str) -> bool:
    tokens = _tokens(product.description)
    aliases = next((aliases for name, aliases in _DECISIVE_ATTRIBUTE_ALIASES if name == attribute), None)
    return _has_any(tokens, aliases) if aliases else attribute in tokens


def _is_compatible_candidate(source: ExtractedStationeryLine, product: CatalogProduct) -> bool:
    requested_category = _product_category(source.description or "")
    candidate_category = _product_category(product.description)
    if requested_category and requested_category != candidate_category:
        return False
    return all(_has_attribute(product, attribute) for attribute in _decisive_attributes(source.description or ""))


def _candidate_match_type(source: ExtractedStationeryLine, product: CatalogProduct) -> str:
    # Keep the candidate label honest: plural/singular normalization helps the
    # search rank, but is not literal catalog identity.  The latter matters to
    # callers deciding whether a seller still needs to confirm a variant.
    requested = _comparison_description(source, product)
    exact_description = requested == normalize_search_text(product.description)
    brand_compatible = not source.brand or normalize_search_text(source.brand) == normalize_search_text(product.brand)
    return "exact_match" if exact_description and brand_compatible else "compatible_alternative"


def _candidate(
    product: CatalogProduct,
    score: Decimal,
    source: ExtractedStationeryLine | None = None,
) -> QuotationCandidate:
    return QuotationCandidate(
        code=product.code,
        description=product.description,
        brand=product.brand,
        is_available=product.is_available,
        catalog_version=product.catalog_version,
        presentations=_presentations(product),
        score=score,
        match_type=_candidate_match_type(source, product) if source else "exact_match",
    )


def _score(line: ExtractedStationeryLine, product: CatalogProduct) -> Decimal:
    # OCR/tool calls frequently repeat a separately supplied brand and
    # presentation in ``description`` ("Lápiz MV DOC").  They are not part
    # of the catalog description and must not make the literal SKU look like
    # an approximate match.
    wanted = _comparison_description(line, product)
    actual = _normalized_match_text(product.description)
    sequence = Decimal(str(SequenceMatcher(None, wanted, actual).ratio())) if wanted and actual else Decimal("0")
    wanted_tokens, actual_tokens = set(wanted.split()), set(actual.split())
    overlap = Decimal(len(wanted_tokens & actual_tokens)) / Decimal(len(wanted_tokens | actual_tokens)) if wanted_tokens | actual_tokens else Decimal("0")
    score = sequence * Decimal("0.55") + overlap * Decimal("0.25")
    if line.brand:
        score += Decimal("0.12") if normalize_search_text(line.brand) == normalize_search_text(product.brand) else Decimal("0")
    if line.presentation:
        labels = {normalize_search_text(row.label) for row in _presentations(product)}
        score += Decimal("0.08") if normalize_search_text(line.presentation) in labels else Decimal("0")
    if _product_category(line.description or "") and _product_category(line.description or "") == _product_category(product.description):
        score += Decimal("0.20")
    source_tokens = set(normalize_search_text(line.description or "").split())
    product_tokens = set(normalize_search_text(product.description).split())
    if ({"sacapuntas"} <= source_tokens and {"tajador"} <= product_tokens) or ({"tajador"} <= source_tokens and {"sacapuntas"} <= product_tokens):
        score = max(score, Decimal("0.50"))
    return min(score, Decimal("1"))


def _presentation_for(
    product: CatalogProduct,
    requested: str | None,
) -> tuple[QuotationPresentation | None, ReviewStatus | None]:
    presentations = _presentations(product)
    if requested:
        normalized = normalize_search_text(requested)
        matches = [row for row in presentations if normalize_search_text(row.label) == normalized]
        if len(matches) == 1:
            return (matches[0], None) if matches[0].catalog_status == "VALIDADO" else (None, ReviewStatus.NEEDS_REVIEW)
        # An explicit package size is part of the commercial presentation,
        # not a separate request for loose units.  The catalog may abbreviate
        # its literal label (for example, ``CJT``), so compare that declared
        # size only against the catalog's existing presentations.
        package_size = re.search(
            r"\b(?:caja|cajas|cajita|cajitas|paquete|paquetes|paq|paqs|docena|docenas|doc)"
            r"\s+de\s+(\d+)\s+unidades?\b",
            normalized,
        )
        if package_size:
            matches = [row for row in presentations if row.units_per_presentation == int(package_size.group(1))]
            if len(matches) == 1:
                return (matches[0], None) if matches[0].catalog_status == "VALIDADO" else (None, ReviewStatus.NEEDS_REVIEW)
        # Catalog files often abbreviate a literal commercial request (DOC,
        # UNI, GR).  Equivalence may identify the same *catalog* presentation,
        # but never derives a price for a missing one.
        requested_units = commercial_quantity_units(1, requested)
        matches = [row for row in presentations if row.units_per_presentation == requested_units]
        if len(matches) == 1:
            return (matches[0], None) if matches[0].catalog_status == "VALIDADO" else (None, ReviewStatus.NEEDS_REVIEW)
        return None, ReviewStatus.NEEDS_PRESENTATION
    individual = [row for row in presentations if row.units_per_presentation == 1 and row.catalog_status == "VALIDADO"]
    if len(individual) == 1:
        return individual[0], None
    return None, ReviewStatus.NEEDS_PRESENTATION


def _covering_presentation(
    product: CatalogProduct,
    requested_quantity: int,
) -> tuple[QuotationPresentation, int, int] | None:
    """Suggest one real presentation plan without selecting or pricing it.

    A school-list quantity denotes individual units unless the requester
    explicitly names a presentation.  This finds the plan that covers those
    units exactly when possible, otherwise the plan with the least excess.
    """

    offers: list[tuple[bool, int, int, QuotationPresentation]] = []
    for presentation in _validated_presentations(product):
        count = (requested_quantity + presentation.units_per_presentation - 1) // presentation.units_per_presentation
        offered_quantity = count * presentation.units_per_presentation
        offers.append((offered_quantity == requested_quantity, offered_quantity - requested_quantity, offered_quantity, presentation))
    if not offers:
        return None
    exact, _excess, offered_quantity, presentation = min(
        offers,
        key=lambda row: (not row[0], row[1], row[2], row[3].units_per_presentation, row[3].label),
    )
    count = offered_quantity // presentation.units_per_presentation
    return presentation, count, offered_quantity


def _exact_presentation_plan(
    product: CatalogProduct, requested_units: int,
) -> tuple[QuotationPresentationSelection, ...] | None:
    """Return the lowest-priced exact physical-unit plan from catalog rows.

    This is deliberately an exact change-making calculation: it neither
    rounds quantities up nor derives a unit price from a package.  The small
    bounded catalog presentation set keeps the dynamic program predictable.
    """

    if requested_units < 1:
        return None
    presentations = _validated_presentations(product)
    # cost, number of packages, and a deterministic count vector.  A vector
    # lets ties favour larger presentations without inventing a preference.
    states: list[tuple[Decimal, int, tuple[int, ...]] | None] = [None] * (requested_units + 1)
    states[0] = (Decimal("0"), 0, (0,) * len(presentations))
    for units in range(1, requested_units + 1):
        best: tuple[Decimal, int, tuple[int, ...]] | None = None
        for index, presentation in enumerate(presentations):
            previous_units = units - presentation.units_per_presentation
            previous = states[previous_units] if previous_units >= 0 else None
            if previous is None:
                continue
            counts = list(previous[2]); counts[index] += 1
            candidate = (_money(previous[0] + presentation.price), previous[1] + 1, tuple(counts))
            # Equal monetary/package plans prefer the earlier catalog row;
            # no fabricated presentation or price can enter the result.
            if best is None or candidate[:2] < best[:2]:
                best = candidate
        states[units] = best
    result = states[requested_units]
    if result is None:
        return None
    return tuple(
        QuotationPresentationSelection(presentation, count)
        for presentation, count in zip(presentations, result[2])
        if count
    )


def _normalized_description_without_brand(description: str, brand: str) -> str:
    """Remove one literal brand phrase from a normalized product description.

    A list commonly says ``Lápiz HB Faber`` while the catalog stores
    description ``Lápiz HB`` and brand ``Faber`` separately.  This is a
    comparison aid only: it never changes the source text or catalog data.
    """

    source = normalize_search_text(description)
    brand_tokens = normalize_search_text(brand).split()
    if not source or not brand_tokens:
        return source
    tokens = source.split()
    width = len(brand_tokens)
    for index in range(len(tokens) - width + 1):
        if tokens[index:index + width] == brand_tokens:
            return " ".join(tokens[:index] + tokens[index + width:])
    return source


def _without_literal_phrase(value: str, phrase: str) -> str:
    """Remove literal normalized tokens, without fuzzy deletion.

    This only normalizes redundant request metadata.  Product descriptions
    and source text remain intact for display and audit purposes.
    """

    tokens = normalize_search_text(value).split()
    phrase_tokens = normalize_search_text(phrase).split()
    if not tokens or not phrase_tokens:
        return " ".join(tokens)
    kept: list[str] = []
    index = 0
    width = len(phrase_tokens)
    while index < len(tokens):
        if tokens[index:index + width] == phrase_tokens:
            index += width
        else:
            kept.append(tokens[index])
            index += 1
    return " ".join(kept)


def _comparison_description(source: ExtractedStationeryLine, product: CatalogProduct | None = None) -> str:
    """Return the requested item name with duplicated metadata removed.

    Brand/presentation fields take precedence when supplied.  When an agent
    put those literals only in the description, a candidate's own literal
    brand/presentation can be removed for comparison.  This is deliberately
    candidate-specific: a different brand is never deleted or substituted.
    """

    value = normalize_search_text(source.description or "")
    for redundant in (source.brand, source.presentation):
        if redundant:
            value = _without_literal_phrase(value, redundant)
    if product is not None:
        value = _without_literal_phrase(value, product.brand)
        for presentation in _presentations(product):
            value = _without_literal_phrase(value, presentation.label)
    return _normalized_match_text(value)


def _has_explicit_brand(source: ExtractedStationeryLine, product: CatalogProduct) -> bool:
    wanted = normalize_search_text(source.brand or "")
    actual = normalize_search_text(product.brand)
    if wanted:
        return wanted == actual
    return _normalized_description_without_brand(source.description or "", product.brand) != normalize_search_text(source.description or "")


def _exact_identity_match(source: ExtractedStationeryLine, product: CatalogProduct) -> bool:
    """Whether description and explicitly supplied/in-text brand identify one SKU."""

    if not _has_explicit_brand(source, product):
        return False
    return _comparison_description(source, product) == _normalized_match_text(product.description)


class StationeryQuotationEngine:
    def __init__(self, catalog: StationeryCatalogProvider):
        self.catalog = catalog

    def create_draft(
        self,
        client_id: uuid.UUID,
        extraction: StationeryListExtraction,
        *,
        original_text: str | None = None,
    ) -> StationeryQuotation:
        approximate_cache: dict[uuid.UUID, list[CatalogProduct]] = {}
        lines = [self._resolve_extracted_line(client_id, line, approximate_cache) for line in extraction.lines]
        draft = StationeryQuotation(
            client_id=client_id,
            original_text=original_text if original_text is not None else "\n".join(line.original_text for line in extraction.lines),
            lines=lines,
            document_warnings=tuple(extraction.document_warnings),
        )
        return self.recalculate(draft)

    def _resolve_extracted_line(
        self,
        client_id: uuid.UUID,
        source: ExtractedStationeryLine,
        approximate_cache: dict[uuid.UUID, list[CatalogProduct]],
    ) -> QuotationLine:
        line = QuotationLine(
            line_number=source.line_number,
            original_text=source.original_text,
            original_code=source.code_hint,
            original_description=source.description,
            original_quantity=source.quantity,
            original_unit_equivalent=source.unit_equivalent,
            original_presentation=source.presentation,
            original_brand=source.brand,
            quantity=source.quantity or 1,
        )
        if source.legibility is Legibility.UNREADABLE:
            line.review_status = ReviewStatus.UNREADABLE
            line.notes = ("La línea es ilegible y requiere revisión humana.",)
            return line

        if source.code_hint:
            exact = self.catalog.get_by_code(client_id, source.code_hint)
            if exact:
                self._select_product(line, exact, source.presentation)
                if source.needs_review and line.review_status is ReviewStatus.MATCHED:
                    line.review_status = ReviewStatus.NEEDS_REVIEW
                    line.subtotal = Decimal("0")
                return line

        products = self._find_candidates(client_id, source, approximate_cache)
        if not products:
            line.review_status = ReviewStatus.NEEDS_REVIEW if source.needs_review else ReviewStatus.NOT_FOUND
            line.notes = ("No se encontró un producto verificable en el catálogo activo.",)
            return line

        scored = sorted(
            (
                (product, score)
                for product in products
                if (score := _score(source, product)) >= MIN_CANDIDATE_SCORE
            ),
            key=lambda row: (-row[1], row[0].code),
        )
        if not scored:
            line.review_status = ReviewStatus.NEEDS_REVIEW if source.needs_review else ReviewStatus.NOT_FOUND
            line.notes = ("No se encontró un candidato suficientemente relacionado en el catálogo activo.",)
            return line
        line.candidates = tuple(_candidate(product, score, source) for product, score in scored[:MAX_CANDIDATES])
        explicit_identity = [product for product, _score_value in scored if _exact_identity_match(source, product)]
        # An explicit brand may resolve otherwise identical descriptions, but
        # only if one and exactly one catalog product carries that identity.
        # It never falls back to another brand.
        if len(explicit_identity) == 1 and not source.needs_review:
            self._select_product(line, explicit_identity[0], source.presentation)
            return line

        best_product, best_score = scored[0]
        runner_up = scored[1][1] if len(scored) > 1 else Decimal("0")
        exact_description = self._is_auto_exact_match(source, best_product)
        brand_compatible = not source.brand or normalize_search_text(source.brand) == normalize_search_text(best_product.brand)
        exact_description_matches = [
            product
            for product, _score_value in scored
            if self._is_auto_exact_match(source, product)
            and (not source.brand or normalize_search_text(source.brand) == normalize_search_text(product.brand))
        ]
        # A literal product name alone does not identify a seller's SKU when
        # the active catalog has that same description under different brands.
        # Do not let the later best-score fallback silently choose one brand.
        exact_description_brands = {
            normalize_search_text(product.brand)
            for product in exact_description_matches
            if normalize_search_text(product.brand)
        }
        description_brand_ambiguous = (
            len(exact_description_brands) > 1
            and not any(_has_explicit_brand(source, product) for product in exact_description_matches)
        )
        # Token searches intentionally surface nearby catalog entries.  A
        # single literal description match is nevertheless unambiguous even
        # when those broader matches are also present.
        if len(exact_description_matches) == 1 and not description_brand_ambiguous and not source.needs_review:
            self._select_product(line, exact_description_matches[0], source.presentation)
            return line
        unique_confident = best_score >= AUTO_MATCH_SCORE and best_score - runner_up >= AUTO_MATCH_MARGIN
        # Candidate search purposefully includes close catalog neighbours.
        # A clearly dominant compatible candidate is safe to select even when
        # that search returned more than one row; requiring ``len(scored)==1``
        # left obvious selections unresolved in the real Playground flow.
        source_tokens = set(normalize_search_text(source.description or "").split())
        product_tokens = set(normalize_search_text(best_product.description).split())
        # This is a literal, bidirectional synonym pair, not a generic
        # category fallback.  In particular it cannot substitute brand or
        # silently select another member of a family.
        same_safe_category = len(scored) == 1 and (
            ({"sacapuntas"} <= source_tokens and {"tajador"} <= product_tokens)
            or ({"tajador"} <= source_tokens and {"sacapuntas"} <= product_tokens)
        )
        marker_variant_ambiguous = (
            _product_category(source.description or "") == "marker"
            and normalize_search_text(source.description or "") != normalize_search_text(best_product.description)
        )
        if (
            not description_brand_ambiguous
            and not marker_variant_ambiguous
            and ((exact_description and brand_compatible) or (unique_confident and brand_compatible) or same_safe_category)
            and not source.needs_review
        ):
            self._select_product(line, best_product, source.presentation)
            return line
        line.review_status = ReviewStatus.NEEDS_REVIEW if source.needs_review else ReviewStatus.NEEDS_SELECTION
        line.notes = ("Seleccione un producto del catálogo; no se eligió automáticamente.",)
        return line

    @staticmethod
    def _is_auto_exact_match(source: ExtractedStationeryLine, product: CatalogProduct) -> bool:
        """Decide whether a text match is safe to select without confirmation.

        Normalized singular/plural text is normally enough for a literal
        catalog match.  Markers are deliberately stricter: a request such as
        ``plumón grueso`` may describe several commercial variants, so a
        non-literal marker name remains a selectable candidate rather than an
        automatic sale.  Exact codes continue to be handled earlier.
        """

        requested = _comparison_description(source, product)
        catalog_description = _normalized_match_text(product.description)
        if requested != catalog_description:
            return False
        requested_category = _product_category(source.description or "")
        if requested_category != "marker":
            return True
        return normalize_search_text(source.description or "") == normalize_search_text(product.description)

    def _find_candidates(
        self,
        client_id: uuid.UUID,
        source: ExtractedStationeryLine,
        approximate_cache: dict[uuid.UUID, list[CatalogProduct]],
    ) -> list[CatalogProduct]:
        description = _comparison_description(source)
        # A staple remover is not a sharpener.  The current stationery flow
        # has no verified synonym mapping for it, so never turn this literal
        # into a product selection by resemblance.
        if normalize_search_text(source.description or "") == "sacagrapas":
            return []
        queries: list[str] = []
        # A school list normally supplies a common product description, not a
        # catalog SKU.  Search that first; brand and presentation refine the
        # rank below and must not suppress equivalent catalog suggestions.
        if description:
            queries.append(description)
            normalized_description = normalize_search_text(description)
            description_tokens = set(normalized_description.split())
            for left, right in _SEARCH_SYNONYMS:
                if left in description_tokens:
                    queries.append(right)
                if right in description_tokens:
                    queries.append(left)
        combined = " ".join(part for part in (description, source.brand or "", source.presentation or "") if part).strip()
        if combined and combined not in queries:
            queries.append(combined)
        queries.extend(token for token in normalize_search_text(description).split() if len(token) >= 3)
        found: dict[tuple[str, int], CatalogProduct] = {}
        for query in dict.fromkeys(queries):
            for product in self.catalog.search_description(client_id, query, limit=20):
                if _is_compatible_candidate(source, product):
                    found[(product.code, product.catalog_version)] = product
        if not found:
            approximate = getattr(self.catalog, "approximate_candidates", None)
            if callable(approximate):
                if client_id not in approximate_cache:
                    approximate_cache[client_id] = approximate(client_id, limit=MAX_APPROXIMATE_POOL)
                for product in approximate_cache[client_id]:
                    if _is_compatible_candidate(source, product):
                        found[(product.code, product.catalog_version)] = product
        return list(found.values())

    def _select_product(self, line: QuotationLine, product: CatalogProduct, requested_presentation: str | None) -> None:
        line.selected_code = product.code
        line.selected_description = product.description
        line.selected_brand = product.brand
        line.catalog_version = product.catalog_version
        line.availability_source = "S" if product.is_available else "N"
        line.candidates = (_candidate(product, Decimal("1")),)
        if not product.is_available:
            line.review_status = ReviewStatus.UNAVAILABLE
            line.notes = ("Figura como no disponible en el catálogo; no confirma inventario real.",)
            line.subtotal = Decimal("0")
            return
        validated_presentations = _validated_presentations(product)
        # Several commercial offers require confirmation unless the catalog
        # explicitly exposes a loose-unit option.  This preserves literal
        # package intent while permitting exact plans such as CAJA + UNI.
        if (
            not requested_presentation
            and len(validated_presentations) > 1
            and not any(_is_direct_unit_presentation(row) for row in validated_presentations)
        ):
            line.review_status = ReviewStatus.NEEDS_PRESENTATION
            offer = _covering_presentation(product, line.requested_units)
            if offer is not None:
                line.suggested_presentation, line.suggested_presentation_count, line.suggested_quantity = offer
            line.notes = (
                "El producto tiene varias presentaciones comerciales; confirme una presentación literal del catálogo.",
            )
            return
        # A request expressed in physical units may be completed by several
        # literal catalog presentations (for example, 30 + 6 units).  This is
        # resolved before the single-unit default is considered.  A plan is
        # accepted only when it covers the requested physical quantity exactly;
        # otherwise we ask for confirmation and expose a non-priced suggestion.
        if not requested_presentation:
            plan = _exact_presentation_plan(product, line.requested_units)
            if plan:
                if len(plan) == 1:
                    self._apply_presentation(line, plan[0].presentation, count=plan[0].count)
                else:
                    self._apply_presentation_plan(line, plan)
                return
        presentation, problem = _presentation_for(
            product,
            requested_presentation,
        )
        if problem:
            plan = _exact_presentation_plan(product, line.requested_units) if not requested_presentation else None
            if plan:
                self._apply_presentation_plan(line, plan)
                return
            line.review_status = problem
            if not requested_presentation:
                offer = _covering_presentation(product, line.requested_units)
                if offer is not None:
                    line.suggested_presentation, line.suggested_presentation_count, line.suggested_quantity = offer
            line.notes = ((
                "La presentación figura como REVISAR; solicite aclaración a la vendedora sin inventar cantidad ni precio."
                if problem is ReviewStatus.NEEDS_REVIEW else
                "Confirme una presentación literal del catálogo; la solicitud por unidades no se convierte a cajas, docenas o cientos."
            ),)
            line.subtotal = Decimal("0")
            return
        self._apply_presentation(line, presentation, count=line.quantity)

    @staticmethod
    def _apply_presentation(
        line: QuotationLine, presentation: QuotationPresentation | None, *, count: int,
    ) -> None:
        if presentation is None:
            raise QuotationError("the catalog product has no selectable presentation")
        line.selected_presentation = presentation.label
        line.presentation_quantity = presentation.units_per_presentation
        line.unit_price = presentation.price
        line.selected_presentations = (QuotationPresentationSelection(presentation, count),)
        line.review_status = ReviewStatus.MATCHED
        line.notes = ("Disponible según catálogo, sujeto a verificación.",)
        line.subtotal = _money(Decimal(count) * presentation.price)

    @staticmethod
    def _apply_presentation_plan(
        line: QuotationLine, plan: tuple[QuotationPresentationSelection, ...],
    ) -> None:
        first = plan[0].presentation
        line.selected_presentation = " + ".join(
            f"{selection.presentation.label} × {selection.count}" for selection in plan
        )
        line.presentation_quantity = first.units_per_presentation
        line.unit_price = first.price
        line.selected_presentations = plan
        line.review_status = ReviewStatus.MATCHED
        line.notes = ("Disponible según catálogo, sujeto a verificación.",)
        line.subtotal = _money(sum(
            (Decimal(selection.count) * selection.presentation.price for selection in plan), Decimal("0")
        ))

    def select_product(
        self,
        draft: StationeryQuotation,
        line_number: int,
        code: str,
        *,
        presentation: str | None = None,
    ) -> StationeryQuotation:
        line = self._line(draft, line_number)
        product = self.catalog.get_by_code(draft.client_id, code)
        if product is None:
            raise QuotationError("product is not in this client's active catalog")
        self._select_product(line, product, presentation)
        return self.recalculate(draft)

    def replace_product(
        self,
        draft: StationeryQuotation,
        line_number: int,
        code: str,
        *,
        presentation: str | None = None,
    ) -> StationeryQuotation:
        return self.select_product(draft, line_number, code, presentation=presentation)

    def select_presentation(self, draft: StationeryQuotation, line_number: int, label: str) -> StationeryQuotation:
        line = self._line(draft, line_number)
        if not line.selected_code:
            raise QuotationError("select a catalog product before its presentation")
        product = self.catalog.get_by_code(draft.client_id, line.selected_code)
        if product is None:
            raise QuotationError("selected product is no longer in the active catalog")
        matches = [row for row in _presentations(product) if normalize_search_text(row.label) == normalize_search_text(label)]
        if len(matches) != 1:
            raise QuotationError("presentation must match one literal catalog option")
        if matches[0].catalog_status != "VALIDADO":
            line.review_status = ReviewStatus.NEEDS_REVIEW
            line.selected_presentations = ()
            line.subtotal = Decimal("0")
            line.notes = ("La presentación figura como REVISAR; solicite aclaración a la vendedora sin inventar cantidad ni precio.",)
            return self.recalculate(draft)
        if not product.is_available:
            line.review_status = ReviewStatus.UNAVAILABLE
            line.subtotal = Decimal("0")
        else:
            self._apply_presentation(line, matches[0], count=line.quantity)
        return self.recalculate(draft)

    def change_quantity(self, draft: StationeryQuotation, line_number: int, quantity: int) -> StationeryQuotation:
        if isinstance(quantity, bool) or quantity < 1 or quantity > 100_000:
            raise QuotationError("quantity must be between 1 and 100000")
        line = self._line(draft, line_number)
        line.quantity = quantity
        if line.selected_code:
            product = self.catalog.get_by_code(draft.client_id, line.selected_code)
            if product is None:
                raise QuotationError("selected product is no longer in the active catalog")
            self._select_product(line, product, line.original_presentation)
        return self.recalculate(draft)

    def remove_product(self, draft: StationeryQuotation, line_number: int) -> StationeryQuotation:
        line = self._line(draft, line_number)
        line.review_status = ReviewStatus.REMOVED
        line.subtotal = Decimal("0")
        return self.recalculate(draft)

    def add_product(
        self,
        draft: StationeryQuotation,
        code: str,
        quantity: int,
        *,
        presentation: str | None = None,
        original_text: str | None = None,
    ) -> StationeryQuotation:
        if isinstance(quantity, bool) or quantity < 1 or quantity > 100_000:
            raise QuotationError("quantity must be between 1 and 100000")
        line_number = max((line.line_number for line in draft.lines), default=0) + 1
        line = QuotationLine(
            line_number=line_number,
            original_text=original_text or f"Agregado manualmente: {code}",
            original_code=code,
            original_description=None,
            original_quantity=quantity,
            original_unit_equivalent=commercial_quantity_units(quantity, presentation),
            original_presentation=presentation,
            original_brand=None,
            quantity=quantity,
        )
        product = self.catalog.get_by_code(draft.client_id, code)
        if product is None:
            raise QuotationError("product is not in this client's active catalog")
        self._select_product(line, product, presentation)
        draft.lines.append(line)
        return self.recalculate(draft)

    @staticmethod
    def _line(draft: StationeryQuotation, line_number: int) -> QuotationLine:
        line = next((row for row in draft.lines if row.line_number == line_number), None)
        if line is None:
            raise QuotationError("quotation line not found")
        return line

    @staticmethod
    def recalculate(draft: StationeryQuotation) -> StationeryQuotation:
        versions: set[int] = set()
        total = Decimal("0")
        for line in draft.lines:
            if line.catalog_version is not None:
                versions.add(line.catalog_version)
            if line.included_in_total and line.selected_presentations:
                line.subtotal = _money(sum(
                    (Decimal(selection.count) * selection.presentation.price for selection in line.selected_presentations),
                    Decimal("0"),
                ))
                total += line.subtotal
            else:
                line.subtotal = Decimal("0")
        draft.total = _money(total)
        draft.catalog_versions = tuple(sorted(versions))
        draft.status = QuotationStatus.DRAFT
        return draft

    @staticmethod
    def render_text(draft: StationeryQuotation) -> str:
        rows = ["COTIZACIÓN EN BORRADOR — pendiente de confirmación de la vendedora", ""]
        for line in draft.lines:
            if line.review_status is ReviewStatus.REMOVED:
                continue
            if line.included_in_total:
                rows.append(
                    f"{line.quantity} × {line.selected_description} "
                    f"[{line.selected_code}] ({line.selected_presentation}) — "
                    f"S/ {line.subtotal.quantize(Decimal('0.01'))}"
                )
            else:
                rows.append(f"PENDIENTE: {line.original_text} — {line.review_status.value}")
        rows.extend([
            "",
            f"TOTAL DEL BORRADOR: S/ {draft.total.quantize(Decimal('0.01'))}",
            "Disponibilidad según catálogo, sujeta a verificación. No representa inventario en tiempo real.",
        ])
        return "\n".join(rows)


class DatabaseStationeryQuotationCatalog(DatabaseStationeryCatalogProvider):
    """Read-only matching adapter for the active catalog of exactly one tenant.

    Exact and substring searches use the existing provider.  This bounded pool
    is consulted only when those searches return nothing, allowing the engine
    to suggest typo-tolerant candidates without adding database extensions or
    weakening client/version filters.
    """

    def __init__(self, db: Session):
        super().__init__(db)

    def approximate_candidates(self, client_id: uuid.UUID, *, limit: int = MAX_APPROXIMATE_POOL) -> list[CatalogProduct]:
        safe_limit = min(max(limit, 1), MAX_APPROXIMATE_POOL)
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
