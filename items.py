
from datetime import date
from pathlib import Path
from typing import Literal
from uuid import uuid4
from models import Item, User, Claim
from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    UploadFile,
    File,
    Form,
)
from pydantic import BaseModel, ConfigDict
from sqlalchemy.orm import Session
from sqlalchemy import select

from database import get_db

from auth import get_current_user


router = APIRouter(prefix="/items", tags=["Items"])

UPLOAD_DIR = Path(__file__).resolve().parent / "uploads"
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

MAX_IMAGE_SIZE = 5 * 1024 * 1024

ALLOWED_IMAGE_TYPES = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
}


class ItemResponse(BaseModel):
    id: int
    title: str
    description: str
    category: str
    color: str
    location: str
    item_date: str
    report_type: str
    status: str
    reporter_id: int
    photo_path: str | None = None

    model_config = ConfigDict(from_attributes=True)


def similarity_score(first: Item, second: Item) -> int:
    score = 0

    if first.category.casefold() == second.category.casefold():
        score += 30

    if first.color.casefold() == second.color.casefold():
        score += 20

    if first.location.casefold() == second.location.casefold():
        score += 20

    if first.title.casefold() == second.title.casefold():
        score += 15

    words_a = set(first.description.casefold().split())
    words_b = set(second.description.casefold().split())

    if words_a or words_b:
        overlap = len(words_a & words_b) / max(
            len(words_a | words_b), 1
        )
        score += round(overlap * 15)

    return min(score, 100)


@router.post("/", response_model=ItemResponse, status_code=201)
async def create_item(
    title: str = Form(..., min_length=2, max_length=150),
    description: str = Form(..., min_length=3, max_length=2000),
    category: str = Form(..., min_length=2, max_length=80),
    color: str = Form(default="", max_length=50),
    location: str = Form(..., min_length=2, max_length=150),
    item_date: date = Form(...),
    report_type: Literal["lost", "found"] = Form(...),
    photo: UploadFile | None = File(default=None),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    photo_path = None
    saved_file = None

    if photo is not None and photo.filename:
        if photo.content_type not in ALLOWED_IMAGE_TYPES:
            raise HTTPException(
                status_code=400,
                detail="Only JPG, PNG, and WebP images are allowed.",
            )

        contents = await photo.read(MAX_IMAGE_SIZE + 1)
        await photo.close()

        if len(contents) > MAX_IMAGE_SIZE:
            raise HTTPException(
                status_code=400,
                detail="Image size must be 5 MB or less.",
            )

        valid_signature = (
            photo.content_type == "image/jpeg"
            and contents.startswith(b"\xff\xd8\xff")
        ) or (
            photo.content_type == "image/png"
            and contents.startswith(b"\x89PNG\r\n\x1a\n")
        ) or (
            photo.content_type == "image/webp"
            and len(contents) >= 12
            and contents.startswith(b"RIFF")
            and contents[8:12] == b"WEBP"
        )

        if not valid_signature:
            raise HTTPException(
                status_code=400,
                detail="The uploaded file is not a valid supported image.",
            )

        filename = (
            f"{uuid4().hex}{ALLOWED_IMAGE_TYPES[photo.content_type]}"
        )
        saved_file = UPLOAD_DIR / filename

        try:
            saved_file.write_bytes(contents)
            photo_path = f"/uploads/{filename}"
        except OSError:
            raise HTTPException(
                status_code=500,
                detail="Unable to save the uploaded image.",
            )

    try:
        item = Item(
            title=title.strip(),
            description=description.strip(),
            category=category.strip(),
            color=color.strip(),
            location=location.strip(),
            item_date=item_date.isoformat(),
            report_type=report_type,
            status="active",
            reporter_id=user.id,
            photo_path=photo_path,
        )

        db.add(item)
        db.commit()
        db.refresh(item)

        return item

    except Exception:
        db.rollback()

        if saved_file and saved_file.exists():
            saved_file.unlink()

        raise


@router.get("/", response_model=list[ItemResponse])
def list_items(
    report_type: Literal["lost", "found"] | None = None,
    db: Session = Depends(get_db),
):
    # Only active items appear in the student browse page.
    query = select(Item).where(Item.status == "active")

    if report_type:
        query = query.where(Item.report_type == report_type)

    return db.scalars(
        query.order_by(Item.created_at.desc())
    ).all()


@router.get("/{item_id}/matches")
def find_matches(
    item_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    item = db.get(Item, item_id)

    if not item:
        raise HTTPException(
            status_code=404,
            detail="Item not found",
        )

    if item.status != "active":
        raise HTTPException(
            status_code=400,
            detail="Item is not active",
        )

    opposite_type = (
        "found" if item.report_type == "lost" else "lost"
    )

    candidates = db.scalars(
        select(Item).where(
            Item.status == "active",
            Item.report_type == opposite_type,
            Item.id != item.id,
        )
    ).all()

    matches = []

    for candidate in candidates:
        score = similarity_score(item, candidate)

        if score >= 30:
            matches.append({
                "item_id": candidate.id,
                "title": candidate.title,
                "category": candidate.category,
                "color": candidate.color,
                "location": candidate.location,
                "report_type": candidate.report_type,
                "match_score": score,
            })

    matches.sort(
        key=lambda result: result["match_score"],
        reverse=True,
    )

    return {
        "item_id": item.id,
        "matches": matches,
    }

@router.delete("/{item_id}")
def delete_my_item(
    item_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    item = db.get(Item, item_id)

    if not item:
        raise HTTPException(
            status_code=404,
            detail="Item not found",
        )

    # Students can delete only their own reports.
    if item.reporter_id != user.id:
        raise HTTPException(
            status_code=403,
            detail="You can delete only items you reported",
        )

    if item.status != "active":
        raise HTTPException(
            status_code=400,
            detail="Only active items can be deleted",
        )

    # Protect items with pending or approved claims.
    active_claim = db.scalar(
        select(Claim).where(
            Claim.item_id == item.id,
            Claim.status.in_(["pending", "approved"]),
        )
    )

    if active_claim:
        raise HTTPException(
            status_code=409,
            detail="This item has a pending or approved claim and cannot be deleted",
        )

    try:
        # Soft delete: hide the report without removing its DB record.
        item.status = "deleted"
        db.commit()

        return {
            "message": "Your item report was removed successfully",
            "item_id": item.id,
        }

    except Exception:
        db.rollback()
        raise HTTPException(
            status_code=500,
            detail="Could not remove the item report",
        )
