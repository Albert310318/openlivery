import uuid
from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, Field, field_validator

from .schemas import ORMModel


class StationeryPresentationWrite(BaseModel):
    label: str = Field(min_length=1, max_length=40, pattern=r"^[A-Za-zÁÉÍÓÚÑáéíóúñ.]+$")
    quantity: int = Field(gt=0, le=1_000_000)
    price: Decimal = Field(ge=0, max_digits=18, decimal_places=4)

    @field_validator("label")
    @classmethod
    def clean_label(cls, value: str) -> str:
        return value.strip().upper().rstrip(".")


class StationeryPresentationOut(ORMModel):
    id: uuid.UUID
    label: str
    quantity: int
    price: Decimal
    position: int
    source_column: str
    source_text: str


class StationeryItemWrite(BaseModel):
    code: str = Field(min_length=1, max_length=180)
    description: str = Field(min_length=1, max_length=5000)
    brand: str = Field(default="", max_length=255)
    is_available: bool
    presentations: list[StationeryPresentationWrite] = Field(min_length=1, max_length=20)

    @field_validator("code")
    @classmethod
    def exact_code(cls, value: str) -> str:
        if value != value.strip():
            raise ValueError("El código no puede tener espacios externos")
        if value.startswith("="):
            raise ValueError("El código no puede ser una fórmula")
        return value

    @field_validator("description", "brand")
    @classmethod
    def clean_text(cls, value: str) -> str:
        return value.strip()

    @field_validator("presentations")
    @classmethod
    def unique_presentations(cls, value: list[StationeryPresentationWrite]):
        keys = [(item.label, item.quantity) for item in value]
        if len(keys) != len(set(keys)):
            raise ValueError("No se puede repetir una presentación con la misma cantidad")
        return value


class StationeryItemOut(ORMModel):
    id: uuid.UUID
    client_id: uuid.UUID
    catalog_version_id: uuid.UUID
    row_number: int
    code: str
    description: str
    brand: str
    is_available: bool
    availability_source: str
    updated_at: datetime
    presentations: list[StationeryPresentationOut]


class StationeryVersionOut(ORMModel):
    id: uuid.UUID
    client_id: uuid.UUID
    version_number: int
    status: str
    source_filename: str
    source_sha256: str
    source_sheet: str
    row_count: int
    created_at: datetime
    activated_at: datetime | None
    created_by_user_id: uuid.UUID | None


class StationeryPreviewItem(BaseModel):
    row_number: int
    code: str
    description: str
    brand: str
    is_available: bool
    presentations: list[StationeryPresentationWrite]


class StationeryImportPreview(BaseModel):
    valid: bool
    filename: str
    sheet_name: str | None = None
    total_products: int = 0
    available_products: int = 0
    unavailable_products: int = 0
    total_presentations: int = 0
    headers: dict[str, str] = Field(default_factory=dict)
    errors: list[str] = Field(default_factory=list)
    sample: list[StationeryPreviewItem] = Field(default_factory=list)
    version: StationeryVersionOut | None = None


class StationeryCatalogPage(BaseModel):
    version: StationeryVersionOut | None
    items: list[StationeryItemOut]
    total: int
    offset: int
    limit: int


class StationeryAuditOut(ORMModel):
    id: uuid.UUID
    client_id: uuid.UUID
    catalog_version_id: uuid.UUID
    item_id: uuid.UUID | None
    user_id: uuid.UUID | None
    action: str
    details: dict
    created_at: datetime
