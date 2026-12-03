
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from database import get_db
from models import Claim, HandoverRecord, User, Item, AuditLog
from auth import require_admin


router = APIRouter(prefix="/handover", tags=["Handover"])


class HandoverCreate(BaseModel):
    claim_id: int = Field(gt=0)
    notes: str | None = Field(default=None, max_length=2000)


@router.post("/confirm", status_code=201)
def confirm_handover(
    data: HandoverCreate,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    claim = db.get(Claim, data.claim_id)

    if not claim:
        raise HTTPException(
            status_code=404,
            detail="Claim not found",
        )

    if claim.status != "approved":
        raise HTTPException(
            status_code=400,
            detail="Only approved claims can be handed over",
        )

    existing = db.scalar(
        select(HandoverRecord).where(
            HandoverRecord.claim_id == claim.id
        )
    )

    if existing:
        raise HTTPException(
            status_code=409,
            detail="Handover already confirmed for this claim",
        )

    item = db.get(Item, claim.item_id)

    if not item:
        raise HTTPException(
            status_code=404,
            detail="Item not found",
        )

    record = HandoverRecord(
        claim_id=claim.id,
        official_id=admin.id,
        notes=data.notes,
        confirmed_at=datetime.utcnow(),
    )

    audit = AuditLog(
        actor_id=admin.id,
        claim_id=claim.id,
        action="handover_confirmed",
        details=data.notes or "Item handover confirmed by admin",
    )

    try:
        db.add(record)
        db.add(audit)

        item.status = "returned"

        db.commit()
        db.refresh(record)

    except Exception:
        db.rollback()
        raise HTTPException(
            status_code=500,
            detail="Could not save handover record",
        )

    return {
        "message": "Handover confirmed successfully",
        "handover_id": record.id,
        "claim_id": record.claim_id,
        "item_id": item.id,
        "item_status": item.status,
        "confirmed_at": record.confirmed_at,
    }
