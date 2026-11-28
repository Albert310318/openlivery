from decimal import Decimal
import uuid

import pytest

from app.services.stationery_catalog import CatalogProduct, ValidatedPresentation, normalize_search_text
from app.services.stationery_quotation import (
    QuotationError,
    QuotationStatus,
    ReviewStatus,
    StationeryQuotationEngine,
)
from app.services.stationery_vision import ExtractedStationeryLine, Legibility, StationeryListExtraction


def product(code, description, *, brand="Marca", available=True, version=3, presentations=None):
    options = presentations or (("UNI", 1, "2.50"),)
    rows = tuple(ValidatedPresentation(label, units, Decimal(price), "Precio", price) for label, units, price in options)
    return CatalogProduct(code, description, brand, rows[0].label, rows[0].price, available, version, rows)


class SyntheticCatalog:
    def __init__(self, products_by_client):
        self.products_by_client = products_by_client

    def get_by_code(self, client_id, code):
        return next((row for row in self.products_by_client.get(client_id, ()) if row.code == code), None)

    def search_description(self, client_id, description, *, limit=20):
        term = normalize_search_text(description)
        tokens = set(term.split())
        rows = []
        for row in self.products_by_client.get(client_id, ()):
            searchable = normalize_search_text(f"{row.description} {row.brand}")
            if term in searchable or tokens & set(searchable.split()):
                rows.append(row)
        return rows[:limit]

    def approximate_candidates(self, client_id, *, limit=10_000):
        return list(self.products_by_client.get(client_id, ()))[:limit]


def extracted(*lines):
    return StationeryListExtraction(lines=list(lines), document_warnings=[], partially_legible=any(row.needs_review for row in lines))


def line(number, text, **values):
    return ExtractedStationeryLine(
        line_number=number,
        original_text=text,
        quantity=values.get("quantity", 1),
        description=values.get("description"),
        brand=values.get("brand"),
        presentation=values.get("presentation"),
        code_hint=values.get("code_hint"),
        legibility=values.get("legibility", Legibility.READABLE),
        illegible_fragments=values.get("illegible_fragments", []),
        ambiguities=values.get("ambiguities", []),
        needs_review=values.get("needs_review", False),
    )


def test_exact_code_uses_literal_catalog_presentation_and_decimal_total():
    client_id = uuid.uuid4()
    catalog = SyntheticCatalog({client_id: [product(
        "00017", "Cuaderno cuadriculado", brand="Loro",
        presentations=(("UNI", 1, "12.00"), ("DOC", 12, "120.00")),
    )]})
    engine = StationeryQuotationEngine(catalog)
    draft = engine.create_draft(client_id, extracted(line(
        1, "2 cuadernos código 00017 DOC", quantity=2, description="Cuaderno cuadriculado",
        brand="Loro", presentation="DOC", code_hint="00017",
    )), original_text="LISTA ORIGINAL")

    assert draft.status is QuotationStatus.DRAFT
    assert draft.original_text == "LISTA ORIGINAL"
    assert draft.catalog_versions == (3,)
    assert draft.lines[0].selected_code == "00017"
    assert draft.lines[0].selected_presentation == "DOC"
    assert draft.lines[0].presentation_quantity == 12
    assert draft.lines[0].unit_price == Decimal("120.0000")
    assert draft.lines[0].subtotal == Decimal("240.0000")
    assert draft.total == Decimal("240.0000")


def test_validated_doc_abbreviation_keeps_commercial_presentation():
    client_id = uuid.uuid4()
    catalog = SyntheticCatalog({client_id: [product(
        "COR-6", "Corrector", brand="ARTESCO", presentations=(("DOC", 12, "30.00"),),
    )]})
    draft = StationeryQuotationEngine(catalog).create_draft(client_id, extracted(line(
        1, "6 DOC CORRECTOR ARTESCO", quantity=6, description="CORRECTOR",
        brand="ARTESCO", presentation="DOC",
    )))
    result = draft.lines[0]
    assert (result.quantity, result.selected_description, result.selected_brand, result.selected_presentation) == (
        6, "Corrector", "ARTESCO", "DOC",
    )


def test_commercial_quantities_preserve_the_request_and_use_only_catalog_presentations():
    client_id = uuid.uuid4()
    catalog = SyntheticCatalog({client_id: [
        product("DOC", "Lápiz docena", presentations=(("DOC", 12, "18.00"),)),
        product("UNI", "Lápiz unidad", presentations=(("UNI", 1, "2.00"),)),
        product("GRU", "Lápiz gruesa", presentations=(("GR", 144, "120.00"),)),
        product("CUA", "Lápiz cuarto", presentations=(("PAQ", 36, "32.00"),)),
    ]})
    draft = StationeryQuotationEngine(catalog).create_draft(client_id, extracted(
        line(1, "2 docenas de lápices", quantity=2, description="Lápiz docena", presentation="docenas"),
        line(2, "25 unidades de lápices", quantity=25, description="Lápiz unidad", presentation="unidades"),
        line(3, "2 gruesas de lápices", quantity=2, description="Lápiz gruesa", presentation="gruesas"),
        line(4, "1/4 de gruesa de lápices", quantity=1, description="Lápiz cuarto", presentation="1/4 de gruesa"),
    ))

    assert [row.original_text for row in draft.lines] == [
        "2 docenas de lápices", "25 unidades de lápices", "2 gruesas de lápices", "1/4 de gruesa de lápices",
    ]
    assert [row.requested_units for row in draft.lines] == [24, 25, 288, 36]
    assert [row.selected_presentation for row in draft.lines] == ["DOC", "UNI", "GR", "PAQ"]
    assert [row.subtotal for row in draft.lines] == [
        Decimal("36.0000"), Decimal("50.0000"), Decimal("240.0000"), Decimal("32.0000"),
    ]


def test_backend_prices_commercial_and_physical_quantities_without_pro_rating_packages():
    client_id = uuid.uuid4()
    catalog = SyntheticCatalog({client_id: [
        product("LAP-DOC", "Lápiz negro", presentations=(("DOC", 12, "4.80"),)),
        product("BOR", "Borrador blanco", presentations=(("CAJA", 30, "11.00"), ("UNI", 1, "0.40"))),
    ]})
    draft = StationeryQuotationEngine(catalog).create_draft(client_id, extracted(
        line(1, "2 docenas de lápices", quantity=2, description="Lápiz negro", presentation="docenas"),
        line(2, "36 borradores", quantity=36, description="Borrador blanco"),
    ))

    pencils, erasers = draft.lines
    assert pencils.requested_units == 24
    assert pencils.selected_presentations[0].count == 2
    assert pencils.subtotal == Decimal("9.6000")
    assert [(choice.presentation.label, choice.count) for choice in erasers.selected_presentations] == [
        ("CAJA", 1), ("UNI", 6),
    ]
    assert erasers.subtotal == Decimal("13.4000")
    assert draft.total == Decimal("23.0000")


def test_normalized_statuses_do_not_sell_unregistered_units_or_review_or_out_of_stock_presentations():
    client_id = uuid.uuid4()
    bor320 = CatalogProduct("BOR-320", "Borrador fidget", "Artesco", "CJT", Decimal("77.80"), True, 1, (
        ValidatedPresentation("CJT", 1, Decimal("77.80"), "Presentaciones", "CJT 1 = 77.80", 24, "VALIDADO", "confirmado", False),
        ValidatedPresentation("CJN", 16, Decimal("1208.50"), "Presentaciones", "CJN 16 = 1208.50", None, "REVISAR", "no asumir", False),
    ))
    review = CatalogProduct("REV-1", "Paquete pendiente", "MV", "PAQ", Decimal("10.00"), True, 1, (
        ValidatedPresentation("PAQ", 1, Decimal("10.00"), "Presentaciones", "PAQ 1 = 10.00", None, "REVISAR", "aclarar", False),
    ))
    stock = CatalogProduct("BS7-220", "Papel bond", "Chambril", "RES", Decimal("1.00"), False, 1, (
        ValidatedPresentation("RES", 500, Decimal("1.00"), "Presentaciones", "RSM 500 = 1.00", None, "SIN STOCK", "sin stock", False),
    ))
    engine = StationeryQuotationEngine(SyntheticCatalog({client_id: [bor320, review, stock]}))
    draft = engine.create_draft(client_id, extracted(
        line(1, "1 borrador fidget", quantity=1, description="Borrador fidget", code_hint="BOR-320"),
        line(2, "1 paquete pendiente", quantity=1, description="Paquete pendiente", code_hint="REV-1", presentation="PAQ"),
        line(3, "1 resma", quantity=1, description="Papel bond", code_hint="BS7-220", presentation="RES"),
    ))
    assert draft.lines[0].review_status is ReviewStatus.NEEDS_PRESENTATION  # 1 physical unit cannot be derived from CJT x24.
    assert draft.lines[1].review_status is ReviewStatus.NEEDS_REVIEW
    assert draft.lines[2].review_status is ReviewStatus.UNAVAILABLE
    assert draft.total == Decimal("0.0000")


def test_tajador_and_sacapuntas_are_equivalent_but_sacagrapas_is_not():
    client_id = uuid.uuid4()
    catalog = SyntheticCatalog({client_id: [
        product("TAJ", "Tajador metálico", presentations=(("UNI", 1, "1.20"),)),
        product("SACA", "Sacagrapas metálico", presentations=(("UNI", 1, "3.00"),)),
    ]})
    engine = StationeryQuotationEngine(catalog)
    sharpener = engine.create_draft(client_id, extracted(line(1, "sacapuntas", description="sacapuntas"))).lines[0]
    remover = engine.create_draft(client_id, extracted(line(1, "sacagrapas", description="sacagrapas"))).lines[0]
    assert sharpener.selected_code == "TAJ"
    assert remover.review_status is ReviewStatus.NOT_FOUND


def test_multiple_similar_products_require_human_selection():
    client_id = uuid.uuid4()
    catalog = SyntheticCatalog({client_id: [
        product("L-1", "Lápiz negro HB", brand="Faber"),
        product("L-2", "Lápiz negro 2B", brand="Faber"),
    ]})
    engine = StationeryQuotationEngine(catalog)
    draft = engine.create_draft(
        client_id, extracted(line(1, "3 lápices negros Faber", quantity=3, description="Lápiz negro", brand="Faber"))
    )

    assert draft.lines[0].review_status is ReviewStatus.NEEDS_SELECTION
    assert {row.code for row in draft.lines[0].candidates} == {"L-1", "L-2"}
    assert draft.total == Decimal("0.0000")
    engine.select_product(draft, 1, "L-2", presentation="UNI")
    assert draft.lines[0].review_status is ReviewStatus.MATCHED
    assert draft.lines[0].selected_code == "L-2"
    assert draft.total == Decimal("7.5000")


def test_explicit_brand_mismatch_is_not_auto_selected():
    client_id = uuid.uuid4()
    catalog = SyntheticCatalog({client_id: [product("C-1", "Colores x12", brand="Artesco")]})
    draft = StationeryQuotationEngine(catalog).create_draft(
        client_id, extracted(line(1, "Colores x12 Faber", description="Colores x12", brand="Faber"))
    )
    assert draft.lines[0].review_status is ReviewStatus.NEEDS_SELECTION
    assert draft.total == Decimal("0.0000")


def test_approximate_search_suggests_typo_without_choosing_it():
    client_id = uuid.uuid4()
    catalog = SyntheticCatalog({client_id: [product("C-9", "Cuaderno cuadriculado", brand="Loro")]})
    draft = StationeryQuotationEngine(catalog).create_draft(
        client_id, extracted(line(1, "Cuadernp cuadriculado Loro", description="Cuadernp cuadriculado", brand="Loro"))
    )
    assert draft.lines[0].review_status is ReviewStatus.NEEDS_SELECTION
    assert [candidate.code for candidate in draft.lines[0].candidates] == ["C-9"]
    assert draft.total == Decimal("0.0000")


def test_school_list_categories_and_decisive_attributes_filter_candidates():
    client_id = uuid.uuid4()
    catalog = SyntheticCatalog({client_id: [
        product("COL-1", "Lápices de colores x12", presentations=(("UNI", 1, "9.50"),)),
        product("BAN-1", "Banderines de colores", presentations=(("UNI", 1, "4.00"),)),
        product("BAJ-1", "Bajalenguas de colores", presentations=(("UNI", 1, "3.00"),)),
        product("ACU-1", "Acuarelas de colores", presentations=(("UNI", 1, "12.00"),)),
        product("CUA-G", "Cuaderno cuadriculado A4", presentations=(("UNI", 1, "7.00"),)),
        product("CUA-R", "Cuaderno rayado A4", presentations=(("UNI", 1, "6.50"),)),
        product("PLU-1", "Plumones gruesos", presentations=(("UNI", 1, "11.00"),)),
    ]})
    draft = StationeryQuotationEngine(catalog).create_draft(client_id, extracted(
        line(1, "2 lápices de colores x12", quantity=2, description="Lápices de colores x12"),
        line(2, "1 cuaderno cuadriculado A4", description="Cuaderno cuadriculado A4"),
        line(3, "1 plumón grueso", description="Plumón grueso"),
    ))

    assert [candidate.code for candidate in draft.lines[0].candidates] == ["COL-1"]
    assert draft.lines[0].candidates[0].match_type == "exact_match"
    assert [candidate.code for candidate in draft.lines[1].candidates] == ["CUA-G"]
    assert "CUA-R" not in {candidate.code for candidate in draft.lines[1].candidates}
    assert [candidate.code for candidate in draft.lines[2].candidates] == ["PLU-1"]
    assert [line.review_status for line in draft.lines] == [
        ReviewStatus.MATCHED, ReviewStatus.MATCHED, ReviewStatus.NEEDS_SELECTION,
    ]
    assert draft.lines[2].candidates[0].match_type == "compatible_alternative"


def test_package_only_presentations_remain_pending_for_unit_requests():
    client_id = uuid.uuid4()
    catalog = SyntheticCatalog({client_id: [
        product("REG-100", "Regla de 30 cm", presentations=(("CEN", 100, "80.00"),)),
        product("BOR-30", "Borrador blanco", presentations=(("CJA", 30, "30.00"),)),
    ]})
    engine = StationeryQuotationEngine(catalog)
    draft = engine.create_draft(client_id, extracted(
        line(1, "2 reglas de 30 cm", quantity=2, description="Regla de 30 cm"),
        line(2, "3 borradores blancos", quantity=3, description="Borrador blanco"),
    ))

    assert [row.review_status for row in draft.lines] == [
        ReviewStatus.NEEDS_PRESENTATION, ReviewStatus.NEEDS_PRESENTATION,
    ]
    assert [row.selected_presentation for row in draft.lines] == [None, None]
    assert [row.presentation_quantity for row in draft.lines] == [None, None]
    assert all(row.subtotal == Decimal("0") for row in draft.lines)
    assert draft.total == Decimal("0.0000")
    assert draft.lines[0].candidates[0].presentations[0].units_per_presentation == 100
    assert draft.lines[0].candidates[0].presentations[0].price == Decimal("80.0000")
    assert draft.lines[1].candidates[0].presentations[0].units_per_presentation == 30
    assert draft.lines[1].candidates[0].presentations[0].price == Decimal("30.0000")


def test_larger_catalog_presentations_cover_requested_units_only_after_confirmation():
    client_id = uuid.uuid4()
    catalog = SyntheticCatalog({client_id: [
        product("CUA-DOC", "Cuaderno cuadriculado", presentations=(("DOC", 12, "72.00"),)),
        product("LAP-DOC", "Lápiz negro HB", presentations=(("DOC", 12, "18.00"), ("CJA", 24, "34.00"))),
        product("PLU-CJA", "Plumones gruesos", presentations=(("CJA", 10, "50.00"),)),
    ]})
    draft = StationeryQuotationEngine(catalog).create_draft(client_id, extracted(
        line(1, "5 cuadernos cuadriculados", quantity=5, description="Cuaderno cuadriculado"),
        line(2, "13 lápices negros HB", quantity=13, description="Lápiz negro HB"),
        line(3, "5 plumones gruesos", quantity=5, description="Plumones gruesos"),
    ))

    assert [row.review_status for row in draft.lines] == [
        ReviewStatus.NEEDS_PRESENTATION, ReviewStatus.NEEDS_PRESENTATION, ReviewStatus.NEEDS_PRESENTATION,
    ]
    assert [(row.suggested_presentation.label, row.suggested_presentation_count, row.suggested_quantity) for row in draft.lines] == [
        ("DOC", 1, 12), ("DOC", 2, 24), ("CJA", 1, 10),
    ]
    assert [row.suggested_presentation.price for row in draft.lines] == [
        Decimal("72.0000"), Decimal("18.0000"), Decimal("50.0000"),
    ]
    assert all(row.subtotal == Decimal("0") for row in draft.lines)
    assert draft.total == Decimal("0.0000")


def test_unit_presentation_is_preferred_without_converting_package_prices():
    client_id = uuid.uuid4()
    catalog = SyntheticCatalog({client_id: [product(
        "BOR-SET", "Borrador blanco", presentations=(("UNI", 1, "1.50"), ("CJA", 30, "30.00")),
    )]})
    draft = StationeryQuotationEngine(catalog).create_draft(
        client_id, extracted(line(1, "3 borradores blancos", quantity=3, description="Borrador blanco"))
    )

    assert draft.lines[0].review_status is ReviewStatus.MATCHED
    assert draft.lines[0].selected_presentation == "UNI"
    assert draft.lines[0].presentation_quantity == 1
    assert draft.lines[0].unit_price == Decimal("1.5000")
    assert draft.total == Decimal("4.5000")


def test_unreadable_unavailable_and_not_found_lines_never_enter_total():
    client_id = uuid.uuid4()
    catalog = SyntheticCatalog({client_id: [product("N-1", "Témpera", available=False)]})
    engine = StationeryQuotationEngine(catalog)
    unreadable = ExtractedStationeryLine(
        line_number=1, original_text="???", quantity=None, description=None, brand=None,
        presentation=None, code_hint=None, legibility=Legibility.UNREADABLE,
        illegible_fragments=["???"], ambiguities=[], needs_review=True,
    )
    draft = engine.create_draft(client_id, extracted(
        unreadable,
        line(2, "Témpera N-1", description="Témpera", code_hint="N-1"),
        line(3, "Producto inexistente", description="Producto inexistente"),
    ))

    assert [row.review_status for row in draft.lines] == [
        ReviewStatus.UNREADABLE, ReviewStatus.UNAVAILABLE, ReviewStatus.NOT_FOUND,
    ]
    assert all(not row.included_in_total for row in draft.lines)
    assert draft.total == Decimal("0.0000")


def test_edit_quantity_remove_add_replace_and_recalculate():
    client_id = uuid.uuid4()
    catalog = SyntheticCatalog({client_id: [
        product("A", "Borrador", presentations=(("UNI", 1, "1.25"),)),
        product("B", "Regla", presentations=(("UNI", 1, "3.10"),)),
    ]})
    engine = StationeryQuotationEngine(catalog)
    draft = engine.create_draft(client_id, extracted(line(1, "Borrador A", description="Borrador", code_hint="A")))
    engine.change_quantity(draft, 1, 4)
    assert draft.total == Decimal("5.0000")
    engine.replace_product(draft, 1, "B")
    assert draft.total == Decimal("12.4000")
    engine.add_product(draft, "A", 2)
    assert draft.total == Decimal("14.9000")
    engine.remove_product(draft, 1)
    assert draft.total == Decimal("2.5000")
    assert draft.status is QuotationStatus.DRAFT


def test_unit_presentation_is_preferred_without_converting_or_assuming_packages():
    client_id = uuid.uuid4()
    catalog = SyntheticCatalog({client_id: [product(
        "P-1", "Papel bond", presentations=(("UNI", 1, "5.00"), ("CJT", 24, "100.00")),
    )]})
    engine = StationeryQuotationEngine(catalog)
    draft = engine.create_draft(client_id, extracted(line(
        1, "Papel bond", description="Papel bond", code_hint="P-1",
    )))
    assert draft.lines[0].review_status is ReviewStatus.MATCHED
    assert draft.lines[0].selected_presentation == "UNI"
    assert draft.lines[0].presentation_quantity == 1
    assert draft.total == Decimal("5.0000")
    with pytest.raises(QuotationError, match="literal"):
        engine.select_presentation(draft, 1, "CAJA")
    engine.select_presentation(draft, 1, "CJT")
    assert draft.lines[0].presentation_quantity == 24
    assert draft.total == Decimal("100.0000")


def test_tenant_isolation_rejects_cross_company_code():
    first, second = uuid.uuid4(), uuid.uuid4()
    catalog = SyntheticCatalog({
        first: [product("OWN", "Producto propio", presentations=(("UNI", 1, "4.00"),))],
        second: [product("SECRET", "Producto privado", presentations=(("UNI", 1, "99.00"),))],
    })
    engine = StationeryQuotationEngine(catalog)
    draft = engine.create_draft(first, extracted(line(1, "Producto propio", description="Producto propio", code_hint="OWN")))
    with pytest.raises(QuotationError, match="active catalog"):
        engine.replace_product(draft, 1, "SECRET")
    assert catalog.search_description(first, "privado") == []
    assert draft.total == Decimal("4.0000")


def test_partial_line_preserves_match_but_requires_review_and_text_is_whatsapp_ready():
    client_id = uuid.uuid4()
    catalog = SyntheticCatalog({client_id: [product("A-1", "Archivador", presentations=(("UNI", 1, "8.50"),))]})
    engine = StationeryQuotationEngine(catalog)
    draft = engine.create_draft(client_id, extracted(line(
        1, "2 Archivad... A-1", quantity=2, description="Archivador", code_hint="A-1",
        legibility=Legibility.PARTIAL, illegible_fragments=["..."], needs_review=True,
    )))
    assert draft.lines[0].selected_code == "A-1"
    assert draft.lines[0].review_status is ReviewStatus.NEEDS_REVIEW
    assert draft.total == Decimal("0.0000")
    text = engine.render_text(draft)
    assert "COTIZACIÓN EN BORRADOR" in text
    assert "PENDIENTE" in text
    assert "TOTAL DEL BORRADOR: S/ 0.00" in text
    assert "sujeta a verificación" in text
