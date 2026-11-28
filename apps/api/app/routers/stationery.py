"""Administrative, tenant-scoped stationery catalog API."""

import uuid
from copy import deepcopy

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, status
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, selectinload

from ..database import get_db
from ..deps import get_current_user
from ..models import Client, User
from ..models_stationery import (
    StationeryCatalogAudit, StationeryCatalogItem, StationeryCatalogPresentation, StationeryCatalogVersion,
)
from ..schemas_stationery import (
    StationeryAuditOut, StationeryCatalogPage, StationeryImportPreview, StationeryItemOut, StationeryItemWrite,
    StationeryPreviewItem, StationeryPresentationWrite, StationeryVersionOut,
)
from ..schemas_stationery_access import StationeryAssignedClientOut
from ..services.stationery_catalog import (
    MAX_XLSX_BYTES, CatalogImportError, activate_catalog, next_catalog_version_number,
    normalize_search_text, persist_validated_catalog, validate_xlsx,
)
from ..services.stationery_access import (
    StationeryAdminDenied,
    list_stationery_admin_clients,
    require_stationery_client_admin,
)


router = APIRouter(prefix="/stationery", tags=["Stationery catalog"])


@router.get("/clients", response_model=list[StationeryAssignedClientOut])
def assigned_clients(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    return list_stationery_admin_clients(db, user)


def _admin_client(db: Session, user: User, client_id: uuid.UUID) -> Client:
    if user.role != "admin":
        raise HTTPException(status_code=403, detail="Solo el administrador asignado puede gestionar Papelería")
    try:
        return require_stationery_client_admin(db, user, client_id)
    except StationeryAdminDenied as exc:
        raise HTTPException(status_code=404, detail="Empresa de Papelería no encontrada") from exc


def _version(db: Session, client_id: uuid.UUID, version_id: uuid.UUID) -> StationeryCatalogVersion:
    version = db.scalar(select(StationeryCatalogVersion).where(
        StationeryCatalogVersion.id == version_id,
        StationeryCatalogVersion.client_id == client_id,
    ))
    if not version:
        raise HTTPException(status_code=404, detail="Versión de catálogo no encontrada")
    return version


def _preview(catalog, *, version=None) -> StationeryImportPreview:
    return StationeryImportPreview(
        valid=True,
        filename=catalog.filename,
        sheet_name=catalog.sheet_name,
        total_products=len(catalog.rows),
        available_products=sum(row.is_available for row in catalog.rows),
        unavailable_products=sum(not row.is_available for row in catalog.rows),
        total_presentations=sum(len(row.presentations) for row in catalog.rows),
        headers=catalog.headers,
        sample=[StationeryPreviewItem(
            row_number=row.row_number,
            code=row.code,
            description=row.description,
            brand=row.brand,
            is_available=row.is_available,
            presentations=[StationeryPresentationWrite(
                label=item.label, quantity=item.quantity, price=item.price
            ) for item in row.presentations],
        ) for row in catalog.rows[:25]],
        version=version,
    )


async def _read_upload(file: UploadFile) -> bytes:
    data = await file.read(MAX_XLSX_BYTES + 1)
    if len(data) > MAX_XLSX_BYTES:
        raise HTTPException(status_code=413, detail="El archivo excede el límite permitido")
    return data


@router.post("/catalog/preview", response_model=StationeryImportPreview)
async def preview_catalog(
    client_id: uuid.UUID,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    _admin_client(db, user, client_id)
    data = await _read_upload(file)
    try:
        return _preview(validate_xlsx(data, file.filename or "catalogo.xlsx"))
    except CatalogImportError as exc:
        return StationeryImportPreview(valid=False, filename=file.filename or "catalogo.xlsx", errors=exc.errors)


@router.post("/catalog/import", response_model=StationeryImportPreview, status_code=status.HTTP_201_CREATED)
async def import_catalog(
    client_id: uuid.UUID,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    _admin_client(db, user, client_id)
    data = await _read_upload(file)
    try:
        catalog = validate_xlsx(data, file.filename or "catalogo.xlsx")
    except CatalogImportError as exc:
        raise HTTPException(status_code=422, detail={"message": "El catálogo contiene errores", "errors": exc.errors}) from exc
    version = persist_validated_catalog(db, client_id, catalog, user_id=user.id)
    db.commit()
    db.refresh(version)
    return _preview(catalog, version=version)


@router.get("/catalog/versions", response_model=list[StationeryVersionOut])
def list_versions(
    client_id: uuid.UUID, db: Session = Depends(get_db), user: User = Depends(get_current_user)
):
    _admin_client(db, user, client_id)
    return db.scalars(select(StationeryCatalogVersion).where(
        StationeryCatalogVersion.client_id == client_id
    ).order_by(StationeryCatalogVersion.version_number.desc())).all()


@router.post("/catalog/versions/{version_id}/activate", response_model=StationeryVersionOut)
def activate_version(
    version_id: uuid.UUID, client_id: uuid.UUID,
    db: Session = Depends(get_db), user: User = Depends(get_current_user),
):
    _admin_client(db, user, client_id)
    _version(db, client_id, version_id)
    version = activate_catalog(db, client_id, version_id, user_id=user.id)
    db.commit()
    db.refresh(version)
    return version


@router.post("/catalog/versions/{version_id}/copy", response_model=StationeryVersionOut, status_code=201)
def copy_version(
    version_id: uuid.UUID, client_id: uuid.UUID,
    db: Session = Depends(get_db), user: User = Depends(get_current_user),
):
    _admin_client(db, user, client_id)
    source = db.scalar(select(StationeryCatalogVersion).options(
        selectinload(StationeryCatalogVersion.items).selectinload(StationeryCatalogItem.presentations)
    ).where(StationeryCatalogVersion.id == version_id, StationeryCatalogVersion.client_id == client_id))
    if not source:
        raise HTTPException(404, "Versión de catálogo no encontrada")
    next_number = next_catalog_version_number(db, client_id)
    target = StationeryCatalogVersion(
        client_id=client_id, version_number=next_number, status="validated",
        source_filename=f"copia-v{source.version_number}", source_sha256=source.source_sha256,
        source_sheet=source.source_sheet, row_count=source.row_count,
        import_metadata={**deepcopy(source.import_metadata), "copied_from": str(source.id)},
        created_by_user_id=user.id,
    )
    db.add(target)
    db.flush()
    for source_item in source.items:
        item = StationeryCatalogItem(
            id=uuid.uuid4(), client_id=client_id, catalog_version_id=target.id,
            row_number=source_item.row_number, code=source_item.code,
            description=source_item.description, description_normalized=source_item.description_normalized,
            brand=source_item.brand, presentation=source_item.presentation, price=source_item.price,
            availability_source=source_item.availability_source, is_available=source_item.is_available,
            source_data=deepcopy(source_item.source_data),
        )
        db.add(item)
        db.add_all([StationeryCatalogPresentation(
            client_id=client_id, item_id=item.id, label=p.label, quantity=p.quantity, price=p.price,
            position=p.position, source_column=p.source_column, source_text=p.source_text,
        ) for p in source_item.presentations])
    db.add(StationeryCatalogAudit(
        client_id=client_id, catalog_version_id=target.id, user_id=user.id,
        action="version_copied", details={"source_version_id": str(source.id)},
    ))
    db.commit()
    db.refresh(target)
    return target


@router.get("/catalog", response_model=StationeryCatalogPage)
def list_catalog(
    client_id: uuid.UUID,
    version_id: uuid.UUID | None = None,
    q: str = Query(default="", max_length=180),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db), user: User = Depends(get_current_user),
):
    _admin_client(db, user, client_id)
    if version_id:
        version = _version(db, client_id, version_id)
    else:
        version = db.scalar(select(StationeryCatalogVersion).where(
            StationeryCatalogVersion.client_id == client_id,
            StationeryCatalogVersion.status == "active",
        ))
    if not version:
        return StationeryCatalogPage(version=None, items=[], total=0, offset=offset, limit=limit)
    filters = [StationeryCatalogItem.client_id == client_id, StationeryCatalogItem.catalog_version_id == version.id]
    if q.strip():
        normalized = normalize_search_text(q)
        filters.append(or_(StationeryCatalogItem.code == q.strip(), StationeryCatalogItem.description_normalized.contains(normalized)))
    total = db.scalar(select(func.count()).select_from(StationeryCatalogItem).where(*filters)) or 0
    items = db.scalars(select(StationeryCatalogItem).options(
        selectinload(StationeryCatalogItem.presentations)
    ).where(*filters).order_by(StationeryCatalogItem.code).offset(offset).limit(limit)).all()
    return StationeryCatalogPage(version=version, items=items, total=total, offset=offset, limit=limit)


@router.patch("/catalog/items/{item_id}", response_model=StationeryItemOut)
def update_item(
    item_id: uuid.UUID, client_id: uuid.UUID, payload: StationeryItemWrite,
    db: Session = Depends(get_db), user: User = Depends(get_current_user),
):
    _admin_client(db, user, client_id)
    item = db.scalar(select(StationeryCatalogItem).options(selectinload(StationeryCatalogItem.presentations)).where(
        StationeryCatalogItem.id == item_id, StationeryCatalogItem.client_id == client_id,
    ))
    if not item:
        raise HTTPException(404, "Producto no encontrado")
    version = _version(db, client_id, item.catalog_version_id)
    if version.status == "active":
        raise HTTPException(409, "Copia la versión activa antes de editar; las versiones activas son inmutables")
    duplicate = db.scalar(select(StationeryCatalogItem.id).where(
        StationeryCatalogItem.catalog_version_id == version.id,
        StationeryCatalogItem.code == payload.code,
        StationeryCatalogItem.id != item.id,
    ))
    if duplicate:
        raise HTTPException(409, "Ya existe otro producto con ese código en esta versión")
    before = {
        "code": item.code, "description": item.description, "brand": item.brand,
        "is_available": item.is_available,
        "presentations": [{"label": p.label, "quantity": p.quantity, "price": str(p.price)} for p in item.presentations],
    }
    item.code = payload.code
    item.description = payload.description
    item.description_normalized = normalize_search_text(payload.description)
    item.brand = payload.brand
    item.is_available = payload.is_available
    item.availability_source = "S" if payload.is_available else "N"
    item.presentation = payload.presentations[0].label
    item.price = payload.presentations[0].price
    for presentation in list(item.presentations):
        db.delete(presentation)
    db.flush()
    item.presentations = [
        StationeryCatalogPresentation(
            client_id=client_id, label=p.label, quantity=p.quantity, price=p.price,
            position=position, source_column="edición manual", source_text="",
        ) for position, p in enumerate(payload.presentations)
    ]
    after = payload.model_dump(mode="json")
    db.add(StationeryCatalogAudit(
        client_id=client_id, catalog_version_id=version.id, item_id=item.id,
        user_id=user.id, action="item_updated", details={"before": before, "after": after},
    ))
    db.commit()
    db.refresh(item)
    return item


@router.get("/catalog/audit", response_model=list[StationeryAuditOut])
def list_audit(
    client_id: uuid.UUID, limit: int = Query(default=100, ge=1, le=500),
    db: Session = Depends(get_db), user: User = Depends(get_current_user),
):
    _admin_client(db, user, client_id)
    return db.scalars(select(StationeryCatalogAudit).where(
        StationeryCatalogAudit.client_id == client_id
    ).order_by(StationeryCatalogAudit.created_at.desc()).limit(limit)).all()
