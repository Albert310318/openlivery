from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..database import get_db
from ..deps import get_current_user
from ..legal_content import DOCUMENTS, LEGAL_VERSION
from ..models import LegalDocumentVersion, LegalSettings, User
from ..schemas import LegalDocumentUpdate, LegalSettingsUpdate


router = APIRouter(prefix="/legal", tags=["Legal"])
DOCUMENT_TYPES = tuple(DOCUMENTS)


def _settings(db: Session) -> LegalSettings:
    settings = db.get(LegalSettings, 1)
    if settings is None:
        settings = LegalSettings(id=1)
        db.add(settings)
        db.flush()
    return settings


def _documents(db: Session, *, prefer_published: bool = False) -> list[LegalDocumentVersion]:
    existing = list(db.scalars(select(LegalDocumentVersion).order_by(LegalDocumentVersion.created_at.desc())))
    found = {item.document_type for item in existing}
    for document_type, content in DOCUMENTS.items():
        if document_type not in found:
            item = LegalDocumentVersion(
                document_type=document_type,
                version=LEGAL_VERSION,
                status="draft",
                content_snapshot=content,
            )
            db.add(item)
            existing.append(item)
    db.flush()
    latest = {}
    for document_type in DOCUMENT_TYPES:
        candidates = [item for item in existing if item.document_type == document_type]
        if prefer_published:
            published = [item for item in candidates if item.status == "published"]
            if published:
                candidates = published
        latest[document_type] = max(candidates, key=lambda value: value.created_at)
    return [latest[key] for key in DOCUMENT_TYPES]


def _pending(settings: LegalSettings) -> list[str]:
    fields = (
        (settings.public_legal_name, "Razón social o nombre legal"),
        (settings.public_tax_id, "RUC o identificación tributaria aplicable"),
        (settings.public_address, "Domicilio legal o comercial"),
        (settings.public_privacy_email, "Correo de privacidad"),
        (settings.public_support_email, "Correo de soporte"),
    )
    pending = [label for value, label in fields if not value]
    if settings.review_status != "reviewed":
        pending.append("Revisión jurídica registrada")
    return pending


def _serialize(settings: LegalSettings, documents: list[LegalDocumentVersion], *, admin: bool = False):
    pending = _pending(settings)
    payload = {
        "operator": {
            "trade_name": settings.trade_name,
            "legal_name": settings.public_legal_name,
            "tax_id": settings.public_tax_id,
            "address": settings.public_address,
            "privacy_email": settings.public_privacy_email,
            "support_email": settings.public_support_email,
        },
        "review_status": settings.review_status,
        "pending_requirements": pending,
        "documents": [
            {
                "type": item.document_type,
                "version": item.version,
                "status": item.status,
                "effective_at": item.effective_at,
                "updated_at": item.updated_at,
                "content": item.content_snapshot,
            }
            for item in documents
        ],
    }
    if admin:
        payload["internal_notes"] = settings.internal_notes
    return payload


def _require_global_admin(user: User) -> None:
    if not user.is_vendiq_admin:
        raise HTTPException(status_code=403, detail="AYV general administrator required")


@router.get("/public")
def public_legal(db: Session = Depends(get_db)):
    settings = _settings(db)
    documents = _documents(db, prefer_published=True)
    db.commit()
    return _serialize(settings, documents)


@router.get("/admin")
def admin_legal(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _require_global_admin(user)
    settings = _settings(db)
    documents = _documents(db)
    db.commit()
    return _serialize(settings, documents, admin=True)


@router.put("/admin/settings")
def update_settings(payload: LegalSettingsUpdate, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _require_global_admin(user)
    settings = _settings(db)
    values = payload.model_dump()
    for field in ("public_legal_name", "public_tax_id", "public_address"):
        value = values[field]
        values[field] = value.strip() if value and value.strip() else None
    for field in ("public_privacy_email", "public_support_email"):
        values[field] = str(values[field]).lower() if values[field] else None
    for key, value in values.items():
        setattr(settings, key, value)
    settings.reviewed_at = datetime.now(timezone.utc) if settings.review_status == "reviewed" else None
    documents = _documents(db)
    db.commit()
    db.refresh(settings)
    return _serialize(settings, documents, admin=True)


@router.put("/admin/documents/{document_type}")
def update_document(document_type: str, payload: LegalDocumentUpdate, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _require_global_admin(user)
    if document_type not in DOCUMENTS:
        raise HTTPException(status_code=404, detail="Unknown legal document")
    settings = _settings(db)
    current = next(item for item in _documents(db) if item.document_type == document_type)
    if payload.status == "published" and _pending(settings):
        raise HTTPException(status_code=409, detail="Complete the public operator data and legal review before publishing")
    if current.version != payload.version:
        if db.scalar(select(LegalDocumentVersion.id).where(
            LegalDocumentVersion.document_type == document_type,
            LegalDocumentVersion.version == payload.version,
        )):
            raise HTTPException(status_code=409, detail="That document version already exists")
        current = LegalDocumentVersion(
            document_type=document_type,
            version=payload.version,
            status=payload.status,
            content_snapshot=current.content_snapshot,
        )
        db.add(current)
    elif current.status == "published" and payload.status != "published":
        raise HTTPException(status_code=409, detail="Published versions are immutable; create a new version")
    else:
        current.status = payload.status
    if payload.status == "published" and current.effective_at is None:
        current.effective_at = datetime.now(timezone.utc)
    db.commit()
    return _serialize(settings, _documents(db), admin=True)
