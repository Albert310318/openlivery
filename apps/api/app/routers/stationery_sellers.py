"""Administrative seller API, intentionally not registered in ``main.py``."""

import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..database import get_db
from ..deps import get_current_user
from ..models import User
from ..schemas_stationery_access import (
    StationerySellerCreate,
    StationerySellerOut,
    StationerySellerStatusUpdate,
    StationerySellerUpdate,
)
from ..services.stationery_access import (
    DuplicateStationerySeller,
    InvalidPhoneNumber,
    StationeryAccessError,
    StationeryAdminDenied,
    StationerySellerNotFound,
    list_stationery_sellers,
    register_stationery_seller,
    set_stationery_seller_active,
    update_stationery_seller,
)


router = APIRouter(prefix="/stationery/sellers", tags=["Stationery sellers"])


def _admin_error(user: User, exc: StationeryAdminDenied) -> HTTPException:
    if user.role != "admin":
        return HTTPException(status_code=403, detail="Solo el administrador asignado puede gestionar vendedoras")
    return HTTPException(status_code=404, detail="Empresa de Papelería no encontrada")


@router.get("", response_model=list[StationerySellerOut])
def sellers(
    client_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    try:
        return list_stationery_sellers(db, user, client_id)
    except StationeryAdminDenied as exc:
        raise _admin_error(user, exc) from exc


@router.post("", response_model=StationerySellerOut, status_code=status.HTTP_201_CREATED)
def create_seller(
    payload: StationerySellerCreate,
    client_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    try:
        seller = register_stationery_seller(
            db,
            user,
            client_id,
            name=payload.name,
            whatsapp_number=payload.whatsapp_number,
            is_active=payload.is_active,
        )
        db.commit()
        db.refresh(seller)
        return seller
    except StationeryAdminDenied as exc:
        db.rollback()
        raise _admin_error(user, exc) from exc
    except (DuplicateStationerySeller, IntegrityError) as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="Ese número de WhatsApp ya está registrado en esta papelería") from exc
    except (InvalidPhoneNumber, StationeryAccessError) as exc:
        db.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.put("/{seller_id}", response_model=StationerySellerOut)
def edit_seller(
    seller_id: uuid.UUID,
    payload: StationerySellerUpdate,
    client_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    try:
        seller = update_stationery_seller(
            db,
            user,
            client_id,
            seller_id,
            name=payload.name,
            whatsapp_number=payload.whatsapp_number,
        )
        db.commit()
        db.refresh(seller)
        return seller
    except StationeryAdminDenied as exc:
        db.rollback()
        raise _admin_error(user, exc) from exc
    except StationerySellerNotFound as exc:
        db.rollback()
        raise HTTPException(status_code=404, detail="Vendedora no encontrada") from exc
    except (DuplicateStationerySeller, IntegrityError) as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="Ese número de WhatsApp ya está registrado en esta papelería") from exc
    except (InvalidPhoneNumber, StationeryAccessError) as exc:
        db.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.patch("/{seller_id}/status", response_model=StationerySellerOut)
def change_seller_status(
    seller_id: uuid.UUID,
    payload: StationerySellerStatusUpdate,
    client_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    try:
        seller = set_stationery_seller_active(
            db, user, client_id, seller_id, is_active=payload.is_active
        )
        db.commit()
        db.refresh(seller)
        return seller
    except StationeryAdminDenied as exc:
        db.rollback()
        raise _admin_error(user, exc) from exc
    except StationerySellerNotFound as exc:
        db.rollback()
        raise HTTPException(status_code=404, detail="Vendedora no encontrada") from exc
