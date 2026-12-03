
from sqlalchemy import select

from database import SessionLocal
from models import Claim, Item


def main():
    db = SessionLocal()

    try:
        approved_claims = db.scalars(
            select(Claim).where(Claim.status == "approved")
        ).all()

        updated = 0

        for claim in approved_claims:
            item = db.get(Item, claim.item_id)

            if item is None:
                continue

            if item.report_type == "found" and item.status == "active":
                item.status = "claimed"
                updated += 1

        db.commit()

        print(f"Migration complete. Items updated: {updated}")

    except Exception:
        db.rollback()
        raise

    finally:
        db.close()


if __name__ == "__main__":
    main()
