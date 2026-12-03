
from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from database import get_db
from models import AuditLog, User
from auth import require_admin

router = APIRouter(prefix="/audit-logs", tags=["Audit Logs"])


@router.get("/")
def get_audit_logs(
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    logs = db.scalars(
        select(AuditLog).order_by(AuditLog.created_at.desc())
    ).all()

    return [
        {
            "id": log.id,
            "actor_id": log.actor_id,
            "claim_id": log.claim_id,
            "action": log.action,
            "details": log.details,
            "created_at": log.created_at,
        }
        for log in logs
    ]
