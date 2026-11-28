from decimal import Decimal
import io
import uuid

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.database import Base
from app.models import Agency, Client
from app.models_stationery import StationeryCatalogItem, StationeryCatalogVersion
from app.services.stationery_catalog import (
    CatalogImportError,
    DatabaseStationeryCatalogProvider,
    ValidatedCatalog,
    activate_catalog,
    persist_validated_catalog,
    resolve_headers,
    validate_catalog_rows,
    validate_normalized_rows,
    validate_xlsx,
)


HEADERS = ["Código", "Descripción", "Marca", "Presentación", "Precio", "Hay S"]


def catalog(filename, *rows):
    indexes = resolve_headers(HEADERS)
    validated = validate_catalog_rows(rows, indexes)
    return ValidatedCatalog(filename, "a" * 64, "Productos", validated, {
        field: HEADERS[index] for field, index in indexes.items()
    })


def test_validates_codes_prices_and_availability_without_changing_values():
    result = catalog(
        "catalogo.xlsx",
        ("00017", "Cuaderno A4 cuadriculado", "Loro", "A4", "8.500", "S"),
        ("ABC-9", "Colores x12", "Artesco", "Caja x12", Decimal("12.34"), "n"),
    )
    assert [row.code for row in result.rows] == ["00017", "ABC-9"]
    assert [row.price for row in result.rows] == [Decimal("8.500"), Decimal("12.34")]
    assert [row.is_available for row in result.rows] == [True, False]
    assert [row.availability_source for row in result.rows] == ["S", "N"]


@pytest.mark.parametrize("bad_row, expected", [
    ((17, "Cuaderno", "", "", "2.50", "S"), "código debe estar guardado como texto"),
    (("A", "Cuaderno", "", "", "S/ 2.50", "S"), "precio debe ser decimal"),
    (("A", "Cuaderno", "", "", Decimal("1E+20"), "S"), "precio excede 14 dígitos enteros"),
    (("A", "Cuaderno", "", "", "2.50", "X"), "Hay S debe ser S o N"),
])
def test_rejects_unsafe_values(bad_row, expected):
    with pytest.raises(CatalogImportError, match=expected):
        catalog("catalogo.xlsx", bad_row)


def test_rejects_duplicate_codes_and_missing_columns_before_persistence():
    with pytest.raises(CatalogImportError, match="código duplicado"):
        catalog(
            "catalogo.xlsx",
            ("A-1", "Uno", "", "", "1.00", "S"),
            ("A-1", "Dos", "", "", "2.00", "N"),
        )
    with pytest.raises(CatalogImportError, match="Faltan columnas obligatorias"):
        resolve_headers(["Código", "Descripción", "Precio"])


def test_validates_thousands_of_rows():
    indexes = resolve_headers(HEADERS)
    rows = (
        (f"SKU-{index:05d}", f"Producto escolar {index}", "Marca", "Unidad", "1.25", "S")
        for index in range(5_000)
    )
    result = validate_catalog_rows(rows, indexes)
    assert len(result) == 5_000
    assert result[0].code == "SKU-00000"
    assert result[-1].code == "SKU-04999"


def test_reads_a_synthetic_xlsx_when_dependency_is_available():
    openpyxl = pytest.importorskip("openpyxl")
    workbook = openpyxl.Workbook()
    worksheet = workbook.active
    worksheet.title = "Productos"
    worksheet.append(HEADERS)
    worksheet.append(["00017", "Cuaderno A4", "Loro", "Unidad", "8.50", "S"])
    worksheet.append(["D-002", "Lápices negros", "Faber", "Docena", "18.75", "N"])
    worksheet.append(["CJ-03", "Papel bond", "Atlas", "Caja", "125.000", "S"])
    output = io.BytesIO()
    workbook.save(output)
    workbook.close()

    result = validate_xlsx(output.getvalue(), "catalogo.xlsx")
    assert result.sheet_name == "Productos"
    assert [row.code for row in result.rows] == ["00017", "D-002", "CJ-03"]
    assert [row.price for row in result.rows] == [Decimal("8.50"), Decimal("18.75"), Decimal("125.000")]
    assert [row.presentation for row in result.rows] == ["Unidad", "Docena", "Caja"]
    assert [row.availability_source for row in result.rows] == ["S", "N", "S"]
    assert [row.is_available for row in result.rows] == [True, False, True]


def test_reads_precios02_title_row_and_preserves_literal_presentations():
    openpyxl = pytest.importorskip("openpyxl")
    workbook = openpyxl.Workbook()
    worksheet = workbook.active
    worksheet.title = "Sheet1"
    worksheet.append(["LISTA DE PRECIOS"])
    worksheet.append(["CODIGO", "DESCRIPCION", "MARCA", "Hay S", "Precio Venta 1", "Precio Venta 2", "Precio Venta 3"])
    worksheet.append(["00017", "Cuaderno", "Loro", "S", "UNI  1 = 12.00", "DOC  12 = 120.00", "CJT 24 = 225.50"])
    worksheet.append(["A-2", "Papel", "Atlas", "N", "MIL 1,000 = 4,800.00", None, None])
    output = io.BytesIO()
    workbook.save(output)
    workbook.close()

    result = validate_xlsx(output.getvalue(), "PRECIOS02.xlsx")
    assert [row.code for row in result.rows] == ["00017", "A-2"]
    assert [row.availability_source for row in result.rows] == ["S", "N"]
    assert [(p.label, p.quantity, p.price) for p in result.rows[0].presentations] == [
        ("UNI", 1, Decimal("12.00")), ("DOC", 12, Decimal("120.00")), ("CJT", 24, Decimal("225.50")),
    ]
    assert result.rows[1].presentations[0].label == "MIL"
    assert result.rows[1].presentations[0].quantity == 1000
    assert result.rows[1].presentations[0].price == Decimal("4800.00")


def test_normalized_v2_groups_skus_and_preserves_status_physical_units_and_original_prices():
    headers = [
        "Fila Excel", "Código", "Descripción", "Marca", "Hay S", "Precio venta Nº", "Registro original",
        "Abrev. original", "Abrev. normalizada", "Cantidad original", "Unidades físicas",
        "Precio presentación S/", "Estado", "Observación", "Venta unitaria registrada",
    ]
    indexes = {name: index for index, name in enumerate(headers)}
    aliases = {
        "code": indexes["Código"], "description": indexes["Descripción"], "brand": indexes["Marca"],
        "availability": indexes["Hay S"], "original_record": indexes["Registro original"],
        "presentation": indexes["Abrev. normalizada"], "commercial_quantity": indexes["Cantidad original"],
        "physical_quantity": indexes["Unidades físicas"], "price": indexes["Precio presentación S/"],
        "catalog_status": indexes["Estado"], "observation": indexes["Observación"],
        "unit_sale_registered": indexes["Venta unitaria registrada"],
    }
    rows = [
        ("535", "BOR-201", "BORRADOR BLANCO", "ARTESCO", "S", "1", "CJT 30 = 11.00", "CJT", "CJT", 30, 30, "11.00", "VALIDADO", "confirmado", "SÍ"),
        ("535", "BOR-201", "BORRADOR BLANCO", "ARTESCO", "S", "3", "UNI 1 = 0.40", "UNI", "UNI", 1, 1, "0.40", "VALIDADO", "confirmado", "SÍ"),
        ("529", "BOR-320", "BORRADOR FIDGET", "ARTESCO", "S", "1", "CJT 1 = 77.80", "CJT", "CJT", 1, 24, "77.80", "VALIDADO", "confirmado", "NO REGISTRADA"),
        ("529", "BOR-320", "BORRADOR FIDGET", "ARTESCO", "S", "2", "CJN 16 = 1208.50", "CJN", "CJN", 16, None, "1208.50", "REVISAR", "no asumir", "NO REGISTRADA"),
        ("2340", "BS7-220", "PAPEL BOND", "CHAMBRIL", "N", "1", "RSM 500 = 1.00", "RSM", "RES", 500, None, "1.00", "SIN STOCK", "sin stock", "NO REGISTRADA"),
    ]
    catalog = validate_normalized_rows(rows, aliases, first_row_number=2)
    bor201 = next(row for row in catalog if row.code == "BOR-201")
    assert [(p.label, p.quantity, p.physical_quantity, p.price, p.catalog_status) for p in bor201.presentations] == [
        ("CJT", 30, 30, Decimal("11.00"), "VALIDADO"), ("UNI", 1, 1, Decimal("0.40"), "VALIDADO"),
    ]
    bor320 = next(row for row in catalog if row.code == "BOR-320")
    assert [(p.quantity, p.physical_quantity, p.catalog_status) for p in bor320.presentations] == [(1, 24, "VALIDADO"), (16, None, "REVISAR")]
    assert next(row for row in catalog if row.code == "BS7-220").is_available is False


def test_rejects_malformed_precios02_expression_without_guessing():
    openpyxl = pytest.importorskip("openpyxl")
    workbook = openpyxl.Workbook()
    worksheet = workbook.active
    worksheet.append(["LISTA DE PRECIOS"])
    worksheet.append(["CODIGO", "DESCRIPCION", "MARCA", "Hay S", "Precio Venta 1", "Precio Venta 2", "Precio Venta 3"])
    worksheet.append(["X", "Producto", "Marca", "S", "1UNI  1 = 9.00", None, None])
    output = io.BytesIO(); workbook.save(output); workbook.close()
    with pytest.raises(CatalogImportError, match="formato inválido"):
        validate_xlsx(output.getvalue(), "PRECIOS02.xlsx")


def test_versions_queries_and_client_isolation_in_memory():
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        agency = Agency(name="Agencia", slug="agencia")
        db.add(agency)
        db.flush()
        first = Client(agency_id=agency.id, name="Papelería 1", portal_slug="papeleria-1")
        second = Client(agency_id=agency.id, name="Papelería 2", portal_slug="papeleria-2")
        db.add_all([first, second])
        db.flush()

        first_v1 = persist_validated_catalog(db, first.id, catalog(
            "v1.xlsx", ("0001", "Cuaderno cuadriculado", "Loro", "A4", "5.20", "S")
        ))
        activate_catalog(db, first.id, first_v1.id)
        first_v2 = persist_validated_catalog(db, first.id, catalog(
            "v2.xlsx", ("0001", "Cuaderno cuadriculado premium", "Loro", "A4", "6.10", "S")
        ))
        activate_catalog(db, first.id, first_v2.id)
        second_v1 = persist_validated_catalog(db, second.id, catalog(
            "other.xlsx", ("0001", "Producto privado", "Otra", "Unidad", "99.99", "N")
        ))
        activate_catalog(db, second.id, second_v1.id)

        provider = DatabaseStationeryCatalogProvider(db)
        first_product = provider.get_by_code(first.id, "0001")
        second_product = provider.get_by_code(second.id, "0001")
        assert first_product is not None and first_product.price == Decimal("6.1000")
        assert first_product.catalog_version == 2
        assert second_product is not None and second_product.description == "Producto privado"
        assert provider.get_by_code(uuid.uuid4(), "0001") is None
        assert [item.code for item in provider.search_description(first.id, "cuaderno cuadriculado")] == ["0001"]
        assert provider.search_description(first.id, "producto privado") == []

        versions = db.query(StationeryCatalogVersion).filter_by(client_id=first.id).order_by(
            StationeryCatalogVersion.version_number
        ).all()
        assert [(item.version_number, item.status) for item in versions] == [(1, "archived"), (2, "active")]
        assert db.query(StationeryCatalogItem).filter_by(client_id=first.id).count() == 2
