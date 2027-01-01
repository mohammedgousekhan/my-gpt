"""RAG over two memories stored in the database: uploaded documents and past chats."""
import io
import os

import numpy as np
import pandas as pd
from docx import Document
from pypdf import PdfReader
from sqlalchemy import insert, select

from core import db, llm

MAX_PARTS = 300
TYPES = ["pdf", "docx", "txt", "md", "csv", "xlsx", "json", "py"]


def chunk(text, size=1200, overlap=200):
    text = "\n".join(" ".join(line.split()) for line in text.splitlines() if line.strip())
    if not text:
        return []
    return [text[i:i + size] for i in range(0, max(len(text) - overlap, 1), size - overlap)]


def table_pieces(name, frame):
    """Keep the column names with every group of rows."""
    frame = frame.fillna("")
    pieces = [(f"{name} (overview)", f"{len(frame)} rows. Columns: {', '.join(map(str, frame.columns))}")]
    for start in range(0, len(frame), 20):
        block = frame.iloc[start:start + 20].to_csv(index=False)
        pieces.append((f"{name}, rows {start + 1}-{min(start + 20, len(frame))}", block))
    return pieces


def read_document(name, data):
    """Return a list of (source_label, text)."""
    kind = os.path.splitext(name)[1].lower()
    if kind == ".pdf":
        reader = PdfReader(io.BytesIO(data))
        pages = [(f"{name}, page {n}", p.extract_text() or "") for n, p in enumerate(reader.pages, 1)]
        if any(text.strip() for _, text in pages):
            return pages
        return [(name, llm.ask([llm.file_part(data, "application/pdf"),
                                "Transcribe all the text in this document."], light=True))]
    if kind == ".docx":
        doc = Document(io.BytesIO(data))
        lines = [p.text for p in doc.paragraphs]
        lines += [" | ".join(c.text for c in row.cells) for t in doc.tables for row in t.rows]
        return [(name, "\n".join(lines))]
    if kind == ".csv":
        from core.dashboard import load_csv
        return table_pieces(name, load_csv(data))
    if kind == ".xlsx":
        sheets = pd.read_excel(io.BytesIO(data), sheet_name=None)
        return [p for sheet, frame in sheets.items() for p in table_pieces(f"{name} [{sheet}]", frame)]
    return [(name, data.decode("utf-8", errors="replace"))]


def unit(vectors):
    array = np.array(vectors, dtype=np.float32)
    return array / (np.linalg.norm(array, axis=-1, keepdims=True) + 1e-9)


def add_document(name, data):
    pieces = [(source, c) for source, text in read_document(name, data) for c in chunk(text)]
    if not pieces:
        raise ValueError("No readable text found in this file.")
    if len(pieces) > MAX_PARTS:
        raise ValueError("This file is too big for the free limits. Upload a smaller part "
                         "(big CSV files work on the Dashboard page).")
    vectors = unit(llm.embed([c for _, c in pieces], "RETRIEVAL_DOCUMENT"))
    db.delete_document(name)
    with db.engine().begin() as connection:
        connection.execute(insert(db.chunks), [
            {"kind": "doc", "source": source, "chat_id": None, "file": name, "text": text, "embedding": v.tobytes()}
            for (source, text), v in zip(pieces, vectors)])
    return len(pieces)


def remember(chat_id, question, reply):
    text = f"User asked: {question}\nAssistant answered: {reply}"[:2000]
    vector = unit(llm.embed([text], "RETRIEVAL_DOCUMENT")[0])
    db.add(db.chunks, kind="chat", source="Past chat", chat_id=chat_id, text=text,
           embedding=vector.tobytes())


def search(question, chat_id=None, use_docs=True, use_chats=True):
    """Return (document_hits, chat_hits) as lists of (source, text)."""
    stored = []
    if use_docs:
        stored += db.rows(select(db.chunks).where(db.chunks.c.kind == "doc"))
    if use_chats:
        query = select(db.chunks).where(db.chunks.c.kind == "chat")
        if chat_id:
            query = query.where(db.chunks.c.chat_id != chat_id)
        stored += db.rows(query.order_by(db.chunks.c.id.desc()).limit(2000))
    if not stored:
        return [], []
    wanted = unit(llm.embed([question], "RETRIEVAL_QUERY")[0])
    matrix = np.vstack([np.frombuffer(r["embedding"], dtype=np.float32) for r in stored])
    scores = matrix @ wanted
    docs, past = [], []
    for i in np.argsort(scores)[::-1]:
        row = stored[i]
        if row["kind"] == "doc" and len(docs) < 5:
            docs.append((row["source"], row["text"]))
        elif row["kind"] == "chat" and len(past) < 3 and scores[i] >= 0.55:
            past.append((row["source"], row["text"]))
    return docs, past
