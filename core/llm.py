"""All calls to the Gemini API live here."""
import os
import time

from google import genai
from google.genai import types

CHAT_MODEL = os.getenv("CHAT_MODEL", "gemini-3.8-flash")
BACKUP_MODEL = os.getenv("BACKUP_MODEL", "gemini-3.5-flash-lite")
EMBED_MODEL = os.getenv("EMBED_MODEL", "gemini-embedding-001")

_client = None


def client():
    global _client
    key = os.getenv("GEMINI_API_KEY", "").strip()
    if not key:
        raise RuntimeError("GEMINI_API_KEY is missing. Add it to the .env file and restart.")
    if _client is None:
        # Fail quickly instead of retrying silently for minutes
        _client = genai.Client(api_key=key, http_options=types.HttpOptions(
            timeout=60000, retry_options=types.HttpRetryOptions(attempts=1)))
    return _client


def _busy(error):
    return getattr(error, "code", None) in (404, 429, 500, 503, 504) or "timeout" in type(error).__name__.lower()


_resting = {}  # model -> time until which we skip it after "limit reached"
last_model = ""


def _models(fast):
    order = [BACKUP_MODEL, CHAT_MODEL] if fast else [CHAT_MODEL, BACKUP_MODEL]
    ready = [m for m in order if _resting.get(m, 0) < time.time()]
    return ready or order


def _config(model, system=None, json_mode=False, functions=None):
    # Less "thinking" means a much faster first word
    level = "minimal" if "lite" in model else "low"
    return types.GenerateContentConfig(
        system_instruction=system,
        response_mime_type="application/json" if json_mode else None,
        tools=[types.Tool(function_declarations=functions)] if functions else None,
        thinking_config=types.ThinkingConfig(thinking_level=level) if "gemini-3" in model else None,
    )


def _failed(model, error):
    if not _busy(error):
        raise error
    if getattr(error, "code", None) == 429:
        _resting[model] = time.time() + 120


def ask(contents, system=None, json_mode=False, light=False):
    """Return the reply as text. light=True uses the fast model first."""
    global last_model
    last = None
    for model in _models(light):
        try:
            text = client().models.generate_content(
                model=model, contents=contents, config=_config(model, system, json_mode)).text
            if text:
                last_model = model
                return text
            last = "empty reply"
        except Exception as error:
            _failed(model, error)
            last = error
    raise RuntimeError(f"The AI could not answer (free limit may be used up): {last}")


def stream(contents, system=None, functions=None, fast=False):
    """Yield ("text", piece) and ("call", name, arguments) as they arrive."""
    global last_model
    last = None
    for model in _models(fast):
        started = False
        try:
            for chunk in client().models.generate_content_stream(
                    model=model, contents=contents, config=_config(model, system, functions=functions)):
                for candidate in (chunk.candidates or [])[:1]:
                    for part in (candidate.content.parts if candidate.content else None) or []:
                        if part.function_call:
                            started, last_model = True, model
                            yield ("call", part.function_call.name, dict(part.function_call.args or {}))
                        elif part.text and not part.thought:
                            started, last_model = True, model
                            yield ("text", part.text)
            if started:
                return
            last = "empty reply"
        except Exception as error:
            if started:
                raise
            _failed(model, error)
            last = error
    raise RuntimeError(f"The AI could not answer (free limit may be used up): {last}")


def file_part(data, mime_type):
    return types.Part.from_bytes(data=data, mime_type=mime_type)


def text_message(role, text):
    return types.Content(role=role, parts=[types.Part.from_text(text=text)])


def embed(texts, task):
    """task is RETRIEVAL_DOCUMENT or RETRIEVAL_QUERY."""
    vectors = []
    config = types.EmbedContentConfig(task_type=task, output_dimensionality=768)
    for start in range(0, len(texts), 50):
        batch = texts[start:start + 50]
        for attempt in range(4):
            try:
                result = client().models.embed_content(model=EMBED_MODEL, contents=batch, config=config)
                break
            except Exception as error:
                if getattr(error, "code", None) != 429 or attempt == 3 or task == "RETRIEVAL_QUERY":
                    raise
                time.sleep(20)
        vectors.extend(e.values for e in result.embeddings)
    return vectors
