"""Security helpers: login, rate limits, upload checks and output cleaning."""
import base64
import hashlib
import hmac
import io
import os
import re
import secrets
import threading
import time
import unicodedata
import zipfile
from collections import deque

import pandas as pd
from PIL import Image

MAX_UPLOAD = 10_000_000
MAX_UNZIPPED = 50_000_000
IMAGE_FORMATS = {".png": "PNG", ".jpg": "JPEG", ".jpeg": "JPEG", ".webp": "WEBP"}
TEXT_TYPES = {".txt", ".md", ".csv", ".json", ".py"}
_lock = threading.Lock()
_events = {}


# Passwords are stored only as a salted scrypt hash
def _scrypt(password, salt):
    return hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)


def hash_password(password):
    salt = secrets.token_bytes(16)
    return "scrypt:" + ":".join(base64.b64encode(x).decode() for x in (salt, _scrypt(password, salt)))


def check_password(password, stored):
    try:
        kind, salt, digest = stored.strip().split(":")
        salt, digest = base64.b64decode(salt), base64.b64decode(digest)
    except (ValueError, TypeError):
        return False
    return kind == "scrypt" and hmac.compare_digest(_scrypt(password, salt), digest)


# Rate limits are shared by all visitors, so opening a new tab does not reset them
def allow(name, limit, seconds):
    with _lock:
        queue = _events.setdefault(name, deque())
        while queue and queue[0] <= time.time() - seconds:
            queue.popleft()
        if len(queue) >= limit:
            return False
        queue.append(time.time())
        return True


def forget(name):
    with _lock:
        _events.pop(name, None)


def redact(error):
    """Make an error safe to show: no keys, tokens or database passwords."""
    text = str(error)
    for name in ("GEMINI_API_KEY", "CF_API_TOKEN", "CF_ACCOUNT_ID", "DATABASE_URL",
                 "APP_PASSWORD_HASH"):
        value = os.getenv(name, "").strip()
        if len(value) > 5:
            text = text.replace(value, "[hidden]")
    text = re.sub(r"\w[\w+]*://\S+@\S+", "[hidden address]", text)
    text = re.sub(r"AIza[\w-]{20,}|Bearer\s+\S+", "[hidden]", text)
    return safe_md(text[:300])


def safe_md(text):
    """Stop images in AI or file text from loading (they could leak chat data to a website)."""
    return str(text).replace("![", "! [")


def check_upload(name, data):
    """Check size and real content on the server. Raises ValueError if unsafe."""
    ext = os.path.splitext(name)[1].lower()
    if len(data) > MAX_UPLOAD:
        raise ValueError("File is larger than 10 MB.")
    if ext in IMAGE_FORMATS:
        try:
            with Image.open(io.BytesIO(data)) as image:
                if image.format not in (IMAGE_FORMATS[ext], "MPO" if ext in (".jpg", ".jpeg") else None) or image.width * image.height > 40_000_000:
                    raise ValueError
                image.verify()
        except Exception:
            raise ValueError("This is not a valid image.") from None
    elif ext == ".pdf":
        if not data.startswith(b"%PDF"):
            raise ValueError("This is not a real PDF.")
    elif ext in (".docx", ".xlsx"):
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                if sum(i.file_size for i in archive.infolist()) > MAX_UNZIPPED:
                    raise ValueError("File expands to a very large size.")
        except zipfile.BadZipFile:
            raise ValueError("This is not a real Office file.") from None
    elif ext in TEXT_TYPES:
        if b"\x00" in data[:4096]:
            raise ValueError("This is not a text file.")
    else:
        raise ValueError("This file type is not allowed.")


def clean_name(name):
    kept = "".join(c if c.isalnum() or c in " .-_" or unicodedata.category(c).startswith("M") else "_"
                   for c in os.path.basename(name))
    return kept.strip(" .")[-80:] or "file"


def safe_cells(frame):
    """Stop spreadsheet formula injection in exported CSV/Excel files."""
    def fix(value):
        if isinstance(value, str) and value.startswith(("=", "+", "-", "@", "\t", "\r")):
            return "'" + value
        return value
    frame = frame.copy()
    frame.columns = [fix(str(c)) for c in frame.columns]
    names = [fix(n) if n is not None else None for n in frame.index.names]
    if frame.index.nlevels == 1:
        frame.index = pd.Index([fix(i) for i in frame.index], name=names[0])
    else:
        frame.index = pd.MultiIndex.from_tuples([tuple(map(fix, i)) for i in frame.index], names=names)
    for position in range(frame.shape[1]):
        column = frame.iloc[:, position]
        if not column.dtype.kind in "biufcmM":
            frame.isetitem(position, column.astype(object).map(fix))
    return frame
