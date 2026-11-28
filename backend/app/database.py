from contextlib import contextmanager

from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from .models import Base, engine

SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)

# 迭代新增列的轻量迁移：create_all 不会改已有表，这里补列（幂等）
_COLUMN_MIGRATIONS = [
    "ALTER TABLE dining_sessions ADD COLUMN IF NOT EXISTS party_size INTEGER NOT NULL DEFAULT 1",
    "ALTER TABLE dining_sessions ADD COLUMN IF NOT EXISTS current_table_id INTEGER REFERENCES dining_tables(id)",
    "ALTER TABLE dining_sessions ADD COLUMN IF NOT EXISTS current_combo_id INTEGER REFERENCES table_combos(id)",
    "ALTER TABLE work_items ADD COLUMN IF NOT EXISTS address_snapshot VARCHAR(32)",
    "ALTER TABLE work_items ADD COLUMN IF NOT EXISTS served_address VARCHAR(32)",
]


def init_db():
    Base.metadata.create_all(engine)
    with engine.begin() as conn:
        for stmt in _COLUMN_MIGRATIONS:
            conn.execute(text(stmt))


@contextmanager
def session_scope():
    db = SessionLocal()
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
