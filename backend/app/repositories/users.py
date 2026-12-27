from __future__ import annotations

from sqlalchemy import func, select

from app.models.user import User
from app.repositories.base import BaseRepository


class UserRepository(BaseRepository[User]):
    model = User

    def get_by_email(self, email: str) -> User | None:
        stmt = select(User).where(func.lower(User.email) == email.strip().lower())
        return self.db.scalars(stmt).first()

    def list_all(self, limit: int = 100) -> list[User]:
        stmt = select(User).order_by(User.full_name).limit(limit)
        return list(self.db.scalars(stmt).all())
