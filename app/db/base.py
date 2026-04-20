import os

from sqlalchemy import create_engine
from sqlalchemy.orm import declarative_base, sessionmaker
from dotenv import load_dotenv

load_dotenv()

# SQLAlchemy declarative metadata root used by ORM models and Alembic discovery.
Base = declarative_base()

# Runtime engine uses the pooler URL (port 6543, transaction mode).
# Never use DATABASE_URL_DIRECT here — that is for Alembic migrations only.
_database_url = os.environ.get("DATABASE_URL", "")

# Engine is optional in test/doc environments where DATABASE_URL is unset.
# Runtime requests can sit idle between chat events, so we proactively validate
# pooled connections and recycle them before the Supabase pooler drops them.
engine = (
    create_engine(
        _database_url,
        pool_pre_ping=True,
        pool_recycle=300,
    )
    if _database_url
    else None
)

# Session factory for request-scoped DB work when engine exists.
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine) if engine else None
