import os
from datetime import datetime, timezone

from sqlalchemy import URL, create_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker


def now():
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


url = URL.create(
    "postgresql+psycopg",
    username=os.getenv("PGUSER", "market_risk"),
    password=os.getenv("PGPASSWORD", "market_risk_local"),
    host=os.getenv("PGHOST", "localhost"),
    port=int(os.getenv("PGPORT", "5432")),
    database=os.getenv("PGDATABASE", "market_risk"),
)
engine = create_engine(url, pool_pre_ping=True)
Session = sessionmaker(engine, expire_on_commit=False)
