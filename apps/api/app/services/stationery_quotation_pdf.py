"""Stage 5: private, idempotent commercial PDFs for approved quotations.

This module intentionally has no HTTP or WhatsApp integration.  It renders
only the frozen ``approved_snapshot`` and keeps the resulting bytes private in
the application database, ready for a later, separately-authorized delivery
stage.
"""

from __future__ import annotations

import hashlib
import io
import json
import re
import uuid
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Protocol

from pypdf import PdfReader
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as postgres_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..models import Client, now_utc
from ..models_stationery_quotations import (
    StationeryQuotation,
    StationeryQuotationPdf,
    StationeryQuotationPdfCounter,
)
from .stationery_quotation_workflow import _event


class StationeryQuotationPdfError(ValueError):
    """A safe business error: no PDF was generated or exposed."""


class StationeryQuotationPdfStorageError(RuntimeError):
    """Private storage failed after the document was rendered."""


class PrivateQuotationPdfStorage(Protocol):
    def store(self, record: StationeryQuotationPdf, document: bytes) -> None: ...


class DatabasePrivateQuotationPdfStorage:
    """Private storage implementation; nothing here creates a public URL."""

    def store(self, record: StationeryQuotationPdf, document: bytes) -> None:
        if not document.startswith(b"%PDF-"):
            raise StationeryQuotationPdfStorageError("rendered document is not a PDF")
        record.document_data = document


@dataclass(frozen=True)
class GeneratedQuotationPdf:
    record: StationeryQuotationPdf
    duplicate: bool


def _canonical_snapshot(snapshot: dict) -> bytes:
    return json.dumps(snapshot, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def _decimal(value: object, field: str) -> Decimal:
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise StationeryQuotationPdfError(f"approved snapshot has an invalid {field}") from exc


def _snapshot_lines(snapshot: dict) -> list[dict]:
    lines = snapshot.get("lines")
    if not isinstance(lines, list) or not lines:
        raise StationeryQuotationPdfError("approved snapshot has no lines")
    normalized: list[dict] = []
    for line in lines:
        if not isinstance(line, dict):
            raise StationeryQuotationPdfError("approved snapshot has an invalid line")
        quantity = line.get("quantity")
        if not isinstance(quantity, int) or quantity < 1:
            raise StationeryQuotationPdfError("approved snapshot has an invalid quantity")
        unit_price = _decimal(line.get("unit_price"), "unit price")
        subtotal = _decimal(line.get("subtotal"), "subtotal")
        normalized.append({
            "code": str(line.get("code") or ""),
            "description": str(line.get("description") or ""),
            "presentation": str(line.get("presentation") or ""),
            "quantity": quantity,
            "unit_price": unit_price,
            "subtotal": subtotal,
        })
    expected = _decimal(snapshot.get("total"), "total")
    actual = sum((line["subtotal"] for line in normalized), Decimal("0"))
    if actual != expected:
        raise StationeryQuotationPdfError("approved snapshot total does not match its lines")
    return normalized


def _pdf_text(value: object, *, limit: int = 100) -> str:
    # Base-14 Helvetica does not offer reliable Unicode glyph coverage.  This
    # transliteration preserves a readable commercial PDF without silently
    # inserting arbitrary data.
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    return text.encode("latin-1", "replace").decode("latin-1")[:limit]


def _money(value: Decimal) -> str:
    return f"S/ {value.quantize(Decimal('0.01')):,.2f}"


def _buyer(snapshot: dict) -> tuple[str, str, str]:
    buyer = snapshot.get("buyer")
    validity = snapshot.get("price_validity")
    if not isinstance(buyer, dict) or not isinstance(buyer.get("name"), str) or not buyer["name"].strip():
        raise StationeryQuotationPdfError("approved snapshot has no buyer name")
    document_type = buyer.get("document_type")
    document_number = buyer.get("document_number")
    if document_type not in {"DNI", "RUC"} or not isinstance(document_number, str):
        raise StationeryQuotationPdfError("approved snapshot has invalid buyer document")
    expected_length = 8 if document_type == "DNI" else 11
    if not document_number.isascii() or not document_number.isdigit() or len(document_number) != expected_length:
        raise StationeryQuotationPdfError("approved snapshot has invalid buyer document")
    if not isinstance(validity, str) or not validity.strip():
        raise StationeryQuotationPdfError("approved snapshot has no price validity")
    return _pdf_text(buyer["name"], limit=90), f"{document_type}: {document_number}", _pdf_text(validity, limit=100)


def _explicit_taxes(snapshot: dict) -> list[tuple[str, Decimal]]:
    """Return only tax amounts that were explicitly frozen in the snapshot.

    Stage 5 never derives IGV (or any other tax) from a total or a price.  An
    older snapshot without this optional field simply has no tax breakdown.
    """
    taxes = snapshot.get("taxes")
    if taxes is None:
        return []
    if not isinstance(taxes, list):
        raise StationeryQuotationPdfError("approved snapshot has invalid tax data")
    result: list[tuple[str, Decimal]] = []
    for tax in taxes:
        if not isinstance(tax, dict) or not isinstance(tax.get("label"), str) or not tax["label"].strip():
            raise StationeryQuotationPdfError("approved snapshot has invalid tax data")
        result.append((_pdf_text(tax["label"], limit=50), _decimal(tax.get("amount"), "tax amount")))
    return result


def _escape_pdf_literal(value: str) -> str:
    return value.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _page_stream(
    rows: list[dict], *, number: int, snapshot: dict, first: bool, total: Decimal,
    taxes: list[tuple[str, Decimal]], last: bool, company_name: str,
) -> bytes:
    commands = ["BT", "/F1 18 Tf", "72 770 Td", f"({_escape_pdf_literal(company_name)}) Tj"]
    if first:
        buyer_name, buyer_document, price_validity = _buyer(snapshot)
        approved_at = _pdf_text(snapshot.get("approved_at") or "No especificada", limit=35)
        commands += [
            "/F1 10 Tf", "0 -24 Td", f"(PROFORMA N. DV-PF-{number:06d}) Tj",
            "0 -16 Td", f"(Fecha: {_escape_pdf_literal(approved_at)}) Tj",
            "0 -16 Td", f"(Cliente: {_escape_pdf_literal(buyer_name)}) Tj",
            "0 -16 Td", f"({_escape_pdf_literal(buyer_document)}) Tj",
            "0 -16 Td", f"(Vigencia de precios: {_escape_pdf_literal(price_validity)}) Tj",
            "/F1 9 Tf", "0 -28 Td",
            "(CODIGO                 PRODUCTO                         CANT.  PRESENTACION       P. UNITARIO       IMPORTE) Tj",
            "0 -3 Td", "(________________________________________________________________________________________) Tj",
        ]
    else:
        commands += ["/F1 10 Tf", "0 -24 Td", f"(PROFORMA N. DV-PF-{number:06d} - continuacion) Tj", "/F1 9 Tf", "0 -28 Td"]
    for row in rows:
        line = (
            f"{_pdf_text(row['code'], limit=18):<19} "
            f"{_pdf_text(row['description'], limit=31):<32} "
            f"{row['quantity']:>5}  "
            f"{_pdf_text(row['presentation'], limit=16):<17} "
            f"{_money(row['unit_price']):>13}  {_money(row['subtotal']):>13}"
        )
        commands += [f"0 -16 Td ({_escape_pdf_literal(line)}) Tj"]
    if last:
        for label, amount in taxes:
            commands += ["/F1 10 Tf", "0 -16 Td", f"({_escape_pdf_literal(label)}: {_escape_pdf_literal(_money(amount))}) Tj"]
        commands += ["/F1 12 Tf", "0 -30 Td", f"(TOTAL: {_escape_pdf_literal(_money(total))}) Tj"]
    commands += ["ET"]
    return "\n".join(commands).encode("latin-1", "replace")


def render_approved_snapshot_pdf(snapshot: dict, *, proforma_number: int, company_name: str = "Atiende y Vende") -> bytes:
    """Return a parseable PDF generated solely from one approved snapshot."""
    if not isinstance(snapshot, dict) or proforma_number < 1:
        raise StationeryQuotationPdfError("a valid approved snapshot and proforma number are required")
    lines = _snapshot_lines(snapshot)
    total = _decimal(snapshot["total"], "total")
    taxes = _explicit_taxes(snapshot)
    display_name = _pdf_text(company_name, limit=100) or "Atiende y Vende"
    chunks = [lines[index:index + 24] for index in range(0, len(lines), 24)]
    # Object IDs are fixed so page resources can reference Helvetica as 3 0 R.
    objects = [b"", b"<< /Type /Catalog /Pages 2 0 R >>", b"", b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    page_refs = []
    for index, chunk in enumerate(chunks):
        page_id = len(objects)
        content_id = page_id + 1
        page_refs.append(f"{page_id} 0 R")
        stream = _page_stream(
            chunk, number=proforma_number, snapshot=snapshot, first=index == 0,
            last=index == len(chunks) - 1, total=total, taxes=taxes, company_name=display_name,
        )
        objects.extend([
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 3 0 R >> >> /Contents {content_id} 0 R >>".encode(),
            b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
        ])
    objects[2] = f"<< /Type /Pages /Kids [{' '.join(page_refs)}] /Count {len(page_refs)} >>".encode()
    out = io.BytesIO()
    out.write(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = [0]
    for number, body in enumerate(objects[1:], 1):
        offsets.append(out.tell())
        out.write(f"{number} 0 obj\n".encode())
        out.write(body)
        out.write(b"\nendobj\n")
    xref = out.tell()
    out.write(f"xref\n0 {len(objects)}\n0000000000 65535 f \n".encode())
    for offset in offsets[1:]:
        out.write(f"{offset:010d} 00000 n \n".encode())
    out.write(f"trailer\n<< /Size {len(objects)} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode())
    document = out.getvalue()
    try:
        PdfReader(io.BytesIO(document))
    except Exception as exc:  # pragma: no cover - defensive renderer guard
        raise StationeryQuotationPdfError("PDF renderer produced an invalid document") from exc
    return document


def _validate_renderable_snapshot(snapshot: dict) -> None:
    """Fail before allocating a proforma number or storing any PDF row."""
    _snapshot_lines(snapshot)
    _buyer(snapshot)
    _explicit_taxes(snapshot)


def _next_proforma_number(db: Session, client_id: uuid.UUID) -> int:
    dialect = db.get_bind().dialect.name
    values = {"client_id": client_id, "next_number": 2}
    if dialect == "postgresql":
        statement = postgres_insert(StationeryQuotationPdfCounter).values(**values).on_conflict_do_update(
            index_elements=["client_id"], set_={"next_number": StationeryQuotationPdfCounter.next_number + 1}
        ).returning(StationeryQuotationPdfCounter.next_number)
        return int(db.scalar(statement)) - 1
    if dialect == "sqlite":
        statement = sqlite_insert(StationeryQuotationPdfCounter).values(**values).on_conflict_do_update(
            index_elements=["client_id"], set_={"next_number": StationeryQuotationPdfCounter.next_number + 1}
        ).returning(StationeryQuotationPdfCounter.next_number)
        return int(db.scalar(statement)) - 1
    counter = db.scalar(select(StationeryQuotationPdfCounter).where(
        StationeryQuotationPdfCounter.client_id == client_id
    ).with_for_update())
    if counter is None:
        counter = StationeryQuotationPdfCounter(client_id=client_id, next_number=2)
        db.add(counter)
        return 1
    number = counter.next_number
    counter.next_number += 1
    return number


def generate_approved_quotation_pdf(
    db: Session, *, client_id: uuid.UUID, quotation_id: uuid.UUID,
    storage: PrivateQuotationPdfStorage | None = None,
) -> GeneratedQuotationPdf:
    """Generate once per approved snapshot revision, safely under contention.

    The caller controls the transaction.  No sending, worker activation, or
    filesystem/public-object storage occurs here.
    """
    quote = db.scalar(select(StationeryQuotation).where(
        StationeryQuotation.id == quotation_id,
        StationeryQuotation.client_id == client_id,
    ).with_for_update())
    if quote is None:
        raise StationeryQuotationPdfError("quotation not found for this company")
    if quote.status not in {"approved", "sent"} or not quote.approved_snapshot:
        raise StationeryQuotationPdfError("only an approved quotation can generate a PDF")
    snapshot = quote.approved_snapshot
    revision = snapshot.get("revision")
    if not isinstance(revision, int) or revision != quote.revision:
        raise StationeryQuotationPdfError("approved snapshot revision is invalid")
    _validate_renderable_snapshot(snapshot)
    existing = db.scalar(select(StationeryQuotationPdf).where(
        StationeryQuotationPdf.client_id == client_id,
        StationeryQuotationPdf.quotation_id == quotation_id,
        StationeryQuotationPdf.revision == revision,
    ))
    if existing is not None and existing.status == "generated" and existing.document_data:
        return GeneratedQuotationPdf(existing, duplicate=True)
    if existing is None:
        record = StationeryQuotationPdf(
            client_id=client_id, quotation_id=quotation_id, revision=revision,
            proforma_number=_next_proforma_number(db, client_id),
            filename="pending.pdf",
        )
        db.add(record)
        try:
            db.flush()
        except IntegrityError:
            # A concurrent request won the idempotency key.  Its committed
            # record is returned by a retry at the API boundary.
            raise StationeryQuotationPdfError("PDF generation is already in progress")
    else:
        record = existing
    if record.proforma_number is None:
        raise StationeryQuotationPdfError("PDF record has no proforma number")
    client = db.scalar(select(Client).where(Client.id == client_id))
    # A quotation can never obtain another tenant's trade name: this lookup is
    # bound to the same client_id used for the locked quotation above.
    company_name = (client.commercial_name or client.name).strip() if client else "Atiende y Vende"
    try:
        document = render_approved_snapshot_pdf(
            snapshot, proforma_number=record.proforma_number, company_name=company_name,
        )
        pdf_hash = hashlib.sha256(document).hexdigest()
        record.filename = f"proforma-DV-PF-{record.proforma_number:06d}.pdf"
        record.sha256 = pdf_hash
        record.snapshot_sha256 = hashlib.sha256(_canonical_snapshot(snapshot)).hexdigest()
        record.storage_key = f"stationery/{client_id}/{quotation_id}/v{revision}/{pdf_hash}.pdf"
        (storage or DatabasePrivateQuotationPdfStorage()).store(record, document)
        record.status, record.error, record.generated_at = "generated", None, now_utc()
        _event(db, quote, "pdf_registered", details={
            "pdf_id": str(record.id), "revision": revision,
            "proforma_number": record.proforma_number, "sha256": pdf_hash,
        })
        db.flush()
    except Exception as exc:
        record.status, record.error = "failed", str(exc)[:1000]
        db.flush()
        if isinstance(exc, StationeryQuotationPdfError):
            raise
        raise StationeryQuotationPdfStorageError("private PDF storage failed") from exc
    return GeneratedQuotationPdf(record, duplicate=False)
