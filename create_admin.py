
from getpass import getpass

from pwdlib import PasswordHash
from sqlalchemy import select

from database import SessionLocal
from models import User

password_hasher = PasswordHash.recommended()


def create_admin():
    name = input("Admin name: ").strip()
    email = input("Admin email: ").strip().lower()
    password = getpass("Admin password: ")

    if not name or not email or not password:
        print("Name, email, and password are required.")
        return

    if len(password) < 12:
        print("Use a password with at least 12 characters.")
        return

    db = SessionLocal()

    try:
        existing_user = db.scalar(
            select(User).where(User.email == email)
        )

        if existing_user:
            print("This email already exists. Choose a new email.")
            return

        admin = User(
            name=name,
            email=email,
            password_hash=password_hasher.hash(password),
            role="admin",
        )

        db.add(admin)
        db.commit()

        print("Admin account created successfully!")
        print("Email:", email)

    finally:
        db.close()


if __name__ == "__main__":
    create_admin()

