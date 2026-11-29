from datetime import datetime, timezone
from pathlib import Path
from typing import Literal, TypeVar

from sqlalchemy import Column, MetaData, String, Table, Text, create_engine, delete, select
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.engine import URL

from .models import Project, ScanSession, Template

Record = TypeVar('Record', Project, Template, ScanSession)
Collection = Literal['exams', 'templates', 'scans']
schema = MetaData()
records = Table(
    'records', schema,
    Column('collection', String, primary_key=True),
    Column('id', String, primary_key=True),
    Column('payload', Text, nullable=False),
    Column('updated', String, nullable=False),
)


class Store:
    def __init__(self, path: Path) -> None:
        self.engine = create_engine(URL.create('sqlite', database=str(path)))
        schema.create_all(self.engine)

    def save(self, collection: Collection, key: str, record: Project | Template | ScanSession) -> None:
        values = dict(collection=collection, id=key, payload=record.model_dump_json(),
                      updated=datetime.now(timezone.utc).isoformat())
        statement = insert(records).values(**values)
        with self.engine.begin() as connection:
            connection.execute(statement.on_conflict_do_update(
                index_elements=['collection', 'id'],
                set_={'payload': statement.excluded.payload, 'updated': statement.excluded.updated},
            ))

    def get(self, collection: Collection, key: str, model: type[Record]) -> Record | None:
        with self.engine.connect() as connection:
            payload = connection.scalar(select(records.c.payload).where(
                records.c.collection == collection, records.c.id == key,
            ))
        return model.model_validate_json(payload) if payload is not None else None

    def list(self, collection: Collection, model: type[Record]) -> list[Record]:
        with self.engine.connect() as connection:
            payloads = connection.scalars(select(records.c.payload).where(
                records.c.collection == collection,
            ).order_by(records.c.updated.desc(), records.c.id)).all()
        return [model.model_validate_json(payload) for payload in payloads]

    def remove(self, collection: Collection, key: str) -> bool:
        with self.engine.begin() as connection:
            return connection.execute(delete(records).where(
                records.c.collection == collection, records.c.id == key,
            )).rowcount > 0