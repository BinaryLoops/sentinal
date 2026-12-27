from __future__ import annotations

import uuid
from typing import Generic, TypeVar

from sqlalchemy.orm import Session

from app.db.base import Base

ModelT = TypeVar("ModelT", bound=Base)


class BaseRepository(Generic[ModelT]):
    model: type[ModelT]

    def __init__(self, db: Session):
        self.db = db

    def get(self, entity_id: uuid.UUID | int) -> ModelT | None:
        return self.db.get(self.model, entity_id)

    def add(self, obj: ModelT) -> ModelT:
        self.db.add(obj)
        return obj

    def delete(self, obj: ModelT) -> None:
        self.db.delete(obj)

    def flush(self) -> None:
        self.db.flush()

    def commit(self) -> None:
        self.db.commit()

    def refresh(self, obj: ModelT) -> None:
        self.db.refresh(obj)
