"""Web search, image generation, voice output and CSV tasks."""
import ast
import base64
import builtins
import io
import os
import re

import numpy as np
import pandas as pd
import requests
from ddgs import DDGS
from gtts import gTTS

from core import llm


def web_search(query, n=6):
    return [(r.get("title", ""), r.get("href", ""), r.get("body", ""))
            for r in DDGS().text(query, max_results=n)]


def generate_image(prompt):
    account = os.getenv("CF_ACCOUNT_ID", "").strip()
    token = os.getenv("CF_API_TOKEN", "").strip()
    if not account or not token:
        raise RuntimeError("Add CF_ACCOUNT_ID and CF_API_TOKEN to the .env file (see README).")
    model = os.getenv("IMAGE_MODEL", "@cf/black-forest-labs/flux-1-schnell")
    response = requests.post(
        f"https://api.cloudflare.com/client/v4/accounts/{account}/ai/run/{model}",
        headers={"Authorization": f"Bearer {token}"},
        json={"prompt": prompt[:2000], **({"steps": 8} if "flux-1-schnell" in model else {})},
        timeout=120,
    )
    if not response.ok:
        raise RuntimeError(f"Image service error {response.status_code}: {response.text[:300]}")
    if response.headers.get("content-type", "").startswith("image/"):
        return response.content
    return base64.b64decode(response.json()["result"]["image"])


SCRIPTS = [("\u0900-\u097f", "hi"), ("\u0980-\u09ff", "bn"), ("\u0a80-\u0aff", "gu"),
           ("\u0b80-\u0bff", "ta"), ("\u0c00-\u0c7f", "te"), ("\u0c80-\u0cff", "kn"),
           ("\u0d00-\u0d7f", "ml"), ("\u0600-\u06ff", "ur"), ("\u3040-\u30ff", "ja"),
           ("\u4e00-\u9fff", "zh-CN")]


def guess_language(text):
    for chars, code in SCRIPTS:
        if re.search(f"[{chars}]", text):
            return code
    return "en"


def speak(text, language=None):
    text = re.sub(r"```.*?```", " code shown on screen. ", text, flags=re.S)
    text = re.sub(r"https?://\S+|[*#`_|>]", "", text).strip()[:1500]
    if not text:
        return None
    audio = io.BytesIO()
    gTTS(text, lang=language or guess_language(text)).write_to_fp(audio)
    return audio.getvalue()


def write_code(df, task):
    """Ask the model for pandas code. Nothing runs until the user clicks Run."""
    prompt = (
        "Write Python code for this task on a pandas DataFrame called df.\n"
        "pd and np are already imported. Put the final answer in a variable called result "
        "(DataFrame, Series or value). Do not read or write files, use the network or import anything.\n"
        f"Columns and types:\n{df.dtypes.to_string()}\nFirst rows:\n{df.head(3).to_csv(index=False)}\n"
        f"Task: {task}\nReply with code only."
    )
    code = llm.ask(prompt, light=True).strip()
    return re.sub(r"^```(?:python)?\s*|\s*```$", "", code)


BLOCKED = {"eval", "exec", "query", "open", "compile", "getattr", "setattr", "delattr", "globals",
           "locals", "vars", "input", "breakpoint", "io", "os", "sys", "api", "compat", "core", "util",
           "testing", "lib", "ctypeslib", "f2py", "load", "save", "savez", "savetxt", "loadtxt",
           "genfromtxt", "fromfile", "tofile", "memmap", "dump", "dumps", "ExcelFile", "ExcelWriter",
           "HDFStore", "plot", "style", "format", "format_map", "pipe", "mro", "fromregex",
           "savez_compressed"}
ALLOWED_TO = {"to_numeric", "to_datetime", "to_timedelta", "to_frame", "to_list", "to_dict",
              "to_numpy", "to_period", "to_timestamp"}
SAFE_NAMES = ("abs", "all", "any", "bool", "dict", "enumerate", "float", "int", "isinstance", "len",
              "list", "max", "min", "print", "range", "round", "set", "sorted", "str", "sum", "tuple",
              "zip", "map")


def check_code(code):
    """Reject imports, file/network access and Python internals."""
    for node in ast.walk(ast.parse(code)):
        if isinstance(node, (ast.Import, ast.ImportFrom, ast.ClassDef, ast.Global, ast.While, ast.Match)):
            raise ValueError("Blocked: this kind of statement is not allowed.")
        name = node.attr if isinstance(node, ast.Attribute) else node.id if isinstance(node, ast.Name) else ""
        # pandas also accepts method names as text, e.g. df.agg("to_csv")
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value.isidentifier():
            name = node.value
        if name and (name.startswith("_") or name in BLOCKED or name.startswith("read_")
                     or (name.startswith("to_") and name not in ALLOWED_TO)):
            raise ValueError(f"Blocked: '{name}' is not allowed.")


def run_code(df, code):
    # Extra protection only, not a perfect sandbox. Runs on your own PC after you read it.
    check_code(code)
    safe = {name: getattr(builtins, name) for name in SAFE_NAMES}
    scope = {"__builtins__": safe, "df": df.copy(), "pd": pd, "np": np}
    exec(code, scope)
    return scope.get("result", scope["df"])
