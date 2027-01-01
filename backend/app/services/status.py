from sqlalchemy import func, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.models import Brand, Category, FailedRecord, Product, ProductVariant
from app.schemas.status import CatalogStats


def database_is_healthy(session: Session) -> bool:
    """True when the database answers and migrations have been applied."""
    try:
        return session.scalar(text("SELECT count(*) FROM alembic_version")) == 1
    except SQLAlchemyError:
        return False


def catalog_stats(session: Session) -> CatalogStats:
    tables = {
        "products": Product,
        "variants": ProductVariant,
        "brands": Brand,
        "categories": Category,
        "failed_records": FailedRecord,
    }
    row = session.execute(
        select(
            *(
                select(func.count()).select_from(model).scalar_subquery().label(name)
                for name, model in tables.items()
            )
        )
    ).one()
    return CatalogStats(**row._mapping)
