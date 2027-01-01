"""Database layer. SQLite on your PC; PostgreSQL (DATABASE_URL) when deployed."""
import json
import os
from datetime import datetime, timezone

from sqlalchemy import (Column, Integer, LargeBinary, MetaData, String, Table, Text,
                        create_engine, delete, func, insert, select, update)
from sqlalchemy.engine import make_url

meta = MetaData()
chats = Table("chats", meta, Column("id", Integer, primary_key=True),
              Column("title", String(100)), Column("created", String(40)))
messages = Table("messages", meta, Column("id", Integer, primary_key=True),
                 Column("chat_id", Integer, index=True), Column("role", String(12)),
                 Column("text", Text), Column("created", String(40)))
chunks = Table("chunks", meta, Column("id", Integer, primary_key=True),
               Column("kind", String(8), index=True), Column("source", Text),
               Column("chat_id", Integer), Column("file", Text), Column("text", Text), Column("embedding", LargeBinary))
datasets = Table("datasets", meta, Column("id", Integer, primary_key=True),
                 Column("name", Text), Column("data", LargeBinary), Column("spec", Text))
attachments = Table("attachments", meta, Column("id", Integer, primary_key=True),
                    Column("message_id", Integer, index=True), Column("kind", String(12)),
                    Column("name", Text), Column("data", LargeBinary))

_engine = None


def engine():
    global _engine
    if _engine is None:
        url = os.getenv("DATABASE_URL", "").strip() or "sqlite:///mygpt.db"
        for prefix in ("postgresql://", "postgres://"):
            if url.startswith(prefix):
                url = "postgresql+psycopg://" + url[len(prefix):]
        # Always encrypt the connection to an online database
        host = make_url(url).host
        if url.startswith("postgresql") and host not in (None, "localhost", "127.0.0.1") and "sslmode" not in url:
            url += ("&" if "?" in url else "?") + "sslmode=require"
        new = create_engine(url, pool_pre_ping=True, hide_parameters=True)
        meta.create_all(new)
        _engine = new
    return _engine


def now():
    return datetime.now(timezone.utc).isoformat()


def run(statement):
    with engine().begin() as connection:
        return connection.execute(statement)


def rows(statement):
    with engine().connect() as connection:
        return [dict(r._mapping) for r in connection.execute(statement)]


def add(table, **values):
    with engine().begin() as connection:
        return connection.execute(insert(table).values(**values)).inserted_primary_key[0]


# Chats
def new_chat(title):
    return add(chats, title=title[:80], created=now())


def list_chats():
    return rows(select(chats).order_by(chats.c.id.desc()).limit(50))


def save_message(chat_id, role, text):
    return add(messages, chat_id=chat_id, role=role, text=text, created=now())


def get_messages(chat_id):
    return rows(select(messages).where(messages.c.chat_id == chat_id).order_by(messages.c.id))


def save_attachment(message_id, kind, name, data):
    add(attachments, message_id=message_id, kind=kind, name=name, data=data)


def get_attachments(chat_id):
    ids = select(messages.c.id).where(messages.c.chat_id == chat_id)
    return rows(select(attachments).where(attachments.c.message_id.in_(ids)).order_by(attachments.c.id))


def delete_chat(chat_id):
    ids = select(messages.c.id).where(messages.c.chat_id == chat_id)
    run(delete(attachments).where(attachments.c.message_id.in_(ids)))
    run(delete(messages).where(messages.c.chat_id == chat_id))
    run(delete(chunks).where(chunks.c.chat_id == chat_id))
    run(delete(chats).where(chats.c.id == chat_id))


# Documents
def document_names():
    query = select(chunks.c.file.label("name"), func.count().label("parts")).where(
        chunks.c.kind == "doc").group_by(chunks.c.file)
    return rows(query)


def delete_document(name):
    run(delete(chunks).where(chunks.c.kind == "doc", chunks.c.file == name))


# Datasets (CSV + dashboard design)
def save_dataset(name, data, spec):
    found = rows(select(datasets.c.id).where(datasets.c.name == name))
    if found:
        run(update(datasets).where(datasets.c.id == found[0]["id"]).values(data=data, spec=json.dumps(spec)))
        return found[0]["id"]
    return add(datasets, name=name, data=data, spec=json.dumps(spec))


def save_spec(dataset_id, spec):
    run(update(datasets).where(datasets.c.id == dataset_id).values(spec=json.dumps(spec)))


def list_datasets():
    return rows(select(datasets.c.id, datasets.c.name).order_by(datasets.c.id.desc()))


def get_dataset(dataset_id):
    return rows(select(datasets).where(datasets.c.id == dataset_id))[0]


def delete_dataset(dataset_id):
    run(delete(datasets).where(datasets.c.id == dataset_id))
