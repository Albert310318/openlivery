from decimal import Decimal
import uuid

from app.services.stationery_catalog import CatalogProduct, ValidatedPresentation
from app.services.stationery_quotation import ReviewStatus, StationeryQuotationEngine
from app.services.stationery_vision import ExtractedStationeryLine, Legibility, StationeryListExtraction


class Catalog:
    def __init__(self, client_id, products):
        self.client_id, self.products = client_id, products

    def get_by_code(self, client_id, code):
        return next((p for p in self.products if client_id == self.client_id and p.code == code), None)

    def search_description(self, client_id, description, *, limit=20):
        if client_id != self.client_id:
            return []
        words = set(description.casefold().split())
        return [p for p in self.products if words & set((p.description + " " + p.brand).casefold().split())][:limit]


def product(code, description, brand, price="1.20", available=True, presentations=()):
    return CatalogProduct(code, description, brand, "UND", Decimal(price), available, 1, presentations)


def extraction(description, *, brand=None, presentation="UND"):
    return StationeryListExtraction(
        lines=[ExtractedStationeryLine(
            line_number=1, original_text=description, quantity=2, description=description,
            brand=brand, presentation=presentation, code_hint=None, legibility=Legibility.READABLE,
            illegible_fragments=[], ambiguities=[], needs_review=False,
        )], document_warnings=[], partially_legible=False,
    )


def test_same_description_with_explicit_brand_auto_selects_only_that_brand():
    client_id = uuid.uuid4()
    engine = StationeryQuotationEngine(Catalog(client_id, [
        product("FAB", "Lapiz HB", "Faber"), product("ART", "Lapiz HB", "Artesco"),
    ]))
    line = engine.create_draft(client_id, extraction("Lapiz HB Faber")).lines[0]
    assert line.selected_code == "FAB" and line.review_status is ReviewStatus.MATCHED


def test_same_description_with_brand_field_auto_selects_only_that_brand():
    client_id = uuid.uuid4()
    engine = StationeryQuotationEngine(Catalog(client_id, [product("FAB", "Lapiz HB", "Faber"), product("ART", "Lapiz HB", "Artesco")]))
    assert engine.create_draft(client_id, extraction("Lapiz HB", brand="Faber")).lines[0].selected_code == "FAB"


def test_plural_description_with_in_text_brand_auto_selects_the_unique_product():
    client_id = uuid.uuid4()
    choices = (ValidatedPresentation("DOC", 12, Decimal("4.80"), "", ""),)
    engine = StationeryQuotationEngine(Catalog(client_id, [
        product("LAP-295", "LAPIZ TREND HB", "ARTESCO", presentations=choices),
        product("LAP-OTHER", "LAPIZ TREND 2B", "ARTESCO", presentations=choices),
    ]))
    source = StationeryListExtraction(lines=[ExtractedStationeryLine(
        line_number=1,
        original_text="Cotízame 3 docenas de lápices TREND HB ARTESCO",
        quantity=3,
        description="lápices TREND HB ARTESCO",
        brand=None,
        presentation="docenas",
        code_hint=None,
        legibility=Legibility.READABLE,
        illegible_fragments=[],
        ambiguities=[],
        needs_review=False,
    )], document_warnings=[], partially_legible=False)

    line = engine.create_draft(client_id, source).lines[0]

    assert line.selected_code == "LAP-295"
    assert line.review_status is ReviewStatus.MATCHED
    assert line.subtotal == Decimal("14.4000")


def test_same_description_without_brand_requires_selection():
    client_id = uuid.uuid4()
    engine = StationeryQuotationEngine(Catalog(client_id, [product("FAB", "Lapiz HB", "Faber"), product("ART", "Lapiz HB", "Artesco")]))
    assert engine.create_draft(client_id, extraction("Lapiz HB")).lines[0].review_status is ReviewStatus.NEEDS_SELECTION


def test_nonexistent_explicit_brand_never_substitutes_another_brand():
    client_id = uuid.uuid4()
    engine = StationeryQuotationEngine(Catalog(client_id, [product("FAB", "Lapiz HB", "Faber"), product("ART", "Lapiz HB", "Artesco")]))
    line = engine.create_draft(client_id, extraction("Lapiz HB", brand="Norma")).lines[0]
    assert line.selected_code is None and line.review_status is ReviewStatus.NEEDS_SELECTION


def test_multiple_presentations_require_selection_before_pricing():
    client_id = uuid.uuid4()
    choices = (ValidatedPresentation("CAJA", 12, Decimal("12.00"), "", ""), ValidatedPresentation("UND", 1, Decimal("1.20"), "", ""))
    engine = StationeryQuotationEngine(Catalog(client_id, [product("FAB", "Lapiz HB", "Faber", presentations=choices)]))
    line = engine.create_draft(client_id, extraction("Lapiz HB", brand="Faber", presentation=None)).lines[0]
    assert line.review_status is ReviewStatus.NEEDS_PRESENTATION and line.unit_price is None


def test_unavailable_product_is_not_priced_as_available():
    client_id = uuid.uuid4()
    engine = StationeryQuotationEngine(Catalog(client_id, [product("FAB", "Lapiz HB", "Faber", available=False)]))
    line = engine.create_draft(client_id, extraction("Lapiz HB Faber")).lines[0]
    assert line.review_status is ReviewStatus.UNAVAILABLE and line.unit_price is None


def test_catalog_provider_cannot_return_another_clients_product():
    client_id, other_client = uuid.uuid4(), uuid.uuid4()
    catalog = Catalog(client_id, [product("FAB", "Lapiz HB", "Faber")])
    line = StationeryQuotationEngine(catalog).create_draft(other_client, extraction("Lapiz HB Faber")).lines[0]
    assert line.review_status is ReviewStatus.NOT_FOUND and line.selected_code is None
