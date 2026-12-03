
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    UploadFile,
    File,
    Form,
)
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from database import get_db
from models import Claim, Item, User, Proof, AuditLog
from auth import get_current_user, require_admin


router = APIRouter(prefix="/claims", tags=["Claims"])

PROOF_DIR = Path(__file__).resolve().parent / "uploads" / "proofs"
PROOF_DIR.mkdir(parents=True, exist_ok=True)

MAX_PROOF_SIZE = 5 * 1024 * 1024

ALLOWED_PROOF_TYPES = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "application/pdf": ".pdf",
}


class ClaimCreate(BaseModel):
    item_id: int = Field(gt=0)


class ClaimResponse(BaseModel):
    id: int
    item_id: int
    claimant_id: int
    status: str
    official_notes: str | None = None


class AdminReview(BaseModel):
    status: str = Field(pattern="^(approved|rejected)$")
    official_notes: str = Field(min_length=3, max_length=2000)


def require_student(user: User = Depends(get_current_user)):
    if user.role != "student":
        raise HTTPException(
            status_code=403,
            detail="Student access required",
        )
    return user


@router.post("/", response_model=ClaimResponse, status_code=201)
def create_claim(
    data: ClaimCreate,
    db: Session = Depends(get_db),
    user: User = Depends(require_student),
):
    item = db.get(Item, data.item_id)

    if not item:
        raise HTTPException(
            status_code=404,
            detail="Item not found",
        )

    if item.report_type != "found" or item.status != "active":
        raise HTTPException(
            status_code=400,
            detail="Claims can only be submitted for active found items",
        )

    if item.reporter_id == user.id:
        raise HTTPException(
            status_code=400,
            detail="You cannot claim an item you reported as found",
        )

    existing = db.scalar(
        select(Claim).where(
            Claim.item_id == item.id,
            Claim.claimant_id == user.id,
            Claim.status.in_(["pending", "approved"]),
        )
    )

    if existing:
        raise HTTPException(
            status_code=409,
            detail="You already have an active claim for this item",
        )

    claim = Claim(
        item_id=item.id,
        claimant_id=user.id,
        status="pending",
    )

    try:
        db.add(claim)
        db.commit()
        db.refresh(claim)
        return claim

    except Exception:
        db.rollback()
        raise HTTPException(
            status_code=500,
            detail="Could not create claim",
        )


@router.get("/mine")
def my_claims(
    db: Session = Depends(get_db),
    user: User = Depends(require_student),
):
    claims = db.scalars(
        select(Claim)
        .where(Claim.claimant_id == user.id)
        .order_by(Claim.created_at.desc())
    ).all()

    results = []

    for claim in claims:
        item = db.get(Item, claim.item_id)

        proofs = db.scalars(
            select(Proof).where(Proof.claim_id == claim.id)
        ).all()

        results.append({
            "id": claim.id,
            "item_id": claim.item_id,
            "item_title": item.title if item else None,
            "status": claim.status,
            "official_notes": claim.official_notes,
            "created_at": claim.created_at,
            "proof_submitted": bool(proofs),
            "reviewed_at": claim.reviewed_at,
        })

    return results


@router.post("/{claim_id}/proof", status_code=201)
async def submit_proof(
    claim_id: int,
    description: str = Form(..., min_length=3, max_length=2000),
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    user: User = Depends(require_student),
):
    claim = db.get(Claim, claim_id)

    if not claim:
        raise HTTPException(
            status_code=404,
            detail="Claim not found",
        )

    if claim.claimant_id != user.id:
        raise HTTPException(
            status_code=403,
            detail="You can only submit proof for your own claim",
        )

    if claim.status != "pending":
        raise HTTPException(
            status_code=400,
            detail="Proof can only be submitted for a pending claim",
        )

    if file.content_type not in ALLOWED_PROOF_TYPES:
        await file.close()
        raise HTTPException(
            status_code=400,
            detail="Upload a JPG, PNG, WebP, or PDF proof file",
        )

    contents = await file.read(MAX_PROOF_SIZE + 1)
    await file.close()

    if len(contents) > MAX_PROOF_SIZE:
        raise HTTPException(
            status_code=400,
            detail="Proof file must be 5 MB or less",
        )

    valid = (
        file.content_type == "image/jpeg"
        and contents.startswith(b"\xff\xd8\xff")
    ) or (
        file.content_type == "image/png"
        and contents.startswith(b"\x89PNG\r\n\x1a\n")
    ) or (
        file.content_type == "image/webp"
        and len(contents) >= 12
        and contents.startswith(b"RIFF")
        and contents[8:12] == b"WEBP"
    ) or (
        file.content_type == "application/pdf"
        and contents.startswith(b"%PDF-")
    )

    if not valid:
        raise HTTPException(
            status_code=400,
            detail="The uploaded file is not a valid supported file",
        )

    filename = (
        f"{uuid4().hex}{ALLOWED_PROOF_TYPES[file.content_type]}"
    )
    saved_file = PROOF_DIR / filename

    try:
        saved_file.write_bytes(contents)

        proof = Proof(
            claim_id=claim.id,
            file_path=f"/uploads/proofs/{filename}",
            description=description.strip(),
        )

        db.add(proof)
        db.commit()
        db.refresh(proof)

        return {
            "message": "Ownership proof submitted successfully",
            "proof_id": proof.id,
            "claim_id": claim.id,
            "status": claim.status,
            "submitted_at": proof.submitted_at,
        }

    except Exception:
        db.rollback()

        if saved_file.exists():
            saved_file.unlink()

        raise HTTPException(
            status_code=500,
            detail="Could not save ownership proof",
        )


@router.patch("/{claim_id}/review", response_model=ClaimResponse)
def review_claim(
    claim_id: int,
    data: AdminReview,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    claim = db.get(Claim, claim_id)

    if not claim:
        raise HTTPException(
            status_code=404,
            detail="Claim not found",
        )

    if claim.status != "pending":
        raise HTTPException(
            status_code=400,
            detail="Only pending claims can be reviewed",
        )

    item = db.get(Item, claim.item_id)

    if not item:
        raise HTTPException(
            status_code=404,
            detail="The associated item was not found",
        )

    # Do not approve another claim for an already claimed item.
    if data.status == "approved" and item.status != "active":
        raise HTTPException(
            status_code=409,
            detail="This item is no longer available for approval",
        )

    if data.status == "approved" and item.report_type != "found":
        raise HTTPException(
            status_code=400,
            detail="Only found items can have approved claims",
        )

    proof = db.scalar(
        select(Proof).where(Proof.claim_id == claim.id)
    )

    if not proof:
        raise HTTPException(
            status_code=400,
            detail="Ownership proof is required before review",
        )

    try:
        claim.status = data.status
        claim.official_notes = data.official_notes.strip()
        claim.reviewed_by = admin.id
        claim.reviewed_at = datetime.utcnow()

        # KEY CHANGE:
        # Approval makes the item unavailable to all other students.
        if data.status == "approved":
            item.status = "claimed"

        audit = AuditLog(
            actor_id=admin.id,
            claim_id=claim.id,
            action=f"claim_{data.status}",
            details=claim.official_notes,
        )

        db.add(audit)
        db.commit()
        db.refresh(claim)

        return claim

    except Exception:
        db.rollback()
        raise HTTPException(
            status_code=500,
            detail="Could not save claim review",
        )


@router.get("/")
def get_all_claims(
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    claims = db.scalars(
        select(Claim).order_by(Claim.created_at.desc())
    ).all()

    results = []

    for claim in claims:
        item = db.get(Item, claim.item_id)
        claimant = db.get(User, claim.claimant_id)

        proofs = db.scalars(
            select(Proof).where(Proof.claim_id == claim.id)
        ).all()

        results.append({
            "id": claim.id,
            "item_id": claim.item_id,

            # Original found-item details
            "item_title": item.title if item else None,
            "item_photo": item.photo_path if item else None,
            "item_description": item.description if item else None,
            "item_category": item.category if item else None,
            "item_color": item.color if item else None,
            "item_location": item.location if item else None,
            "item_date": item.item_date if item else None,
            "item_report_type": item.report_type if item else None,

            # Claimant details
            "claimant_id": claim.claimant_id,
            "claimant_name": claimant.name if claimant else None,
            "claimant_email": claimant.email if claimant else None,

            # Review details
            "status": claim.status,
            "official_notes": claim.official_notes,
            "reviewed_by": claim.reviewed_by,
            "reviewed_at": claim.reviewed_at,
            "created_at": claim.created_at,

            # Ownership evidence
            "proofs": [
                {
                    "id": proof.id,
                    "file_path": proof.file_path,
                    "description": proof.description,
                    "submitted_at": proof.submitted_at,
                }
                for proof in proofs
            ],
        })

    return results
