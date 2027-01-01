import io
import json
import os
import threading
import time

import streamlit as st
from dotenv import load_dotenv

# Password-free mode only for run.bat on your own PC (read before any .env or secrets)
LOCAL = os.getenv("LOCAL") == "1" and st.get_option("server.address") in ("localhost", "127.0.0.1")
load_dotenv()
st.set_page_config(page_title="My GPT", page_icon="✨", layout="centered")
try:  # Streamlit Cloud secrets -> environment variables
    for key, value in st.secrets.items():
        os.environ.setdefault(key, str(value))
except FileNotFoundError:
    pass

import pandas as pd
from PIL import Image

from core import agent, db, llm, rag, security, tools
from core import dashboard as dash

LANGUAGES = {"Auto": None, "English": "en", "Hindi": "hi", "Kannada": "kn", "Tamil": "ta",
             "Telugu": "te", "Malayalam": "ml", "Marathi": "mr", "Bengali": "bn",
             "Gujarati": "gu", "Urdu": "ur", "Spanish": "es", "French": "fr",
             "German": "de", "Japanese": "ja"}
state = st.session_state
state.setdefault("chat_id", None)

st.markdown("""<style>
.block-container{padding-top:3rem;max-width:860px}
.hello{text-align:center;margin:12vh 0 24px}
.hello h1{font-size:2.4rem;background:linear-gradient(90deg,#4a3aa7,#2a78d6);
-webkit-background-clip:text;-webkit-text-fill-color:transparent}
.hello p{opacity:.65}
</style>""", unsafe_allow_html=True)


def login():
    """Deny by default: nothing below runs until this passes."""
    if LOCAL:
        return
    if time.time() - state.get("login_time", 0) < 8 * 3600:
        return
    state.pop("login_time", None)
    stored = os.getenv("APP_PASSWORD_HASH", "")
    if not stored:
        st.error("Set APP_PASSWORD_HASH in your secrets (run make_password.py).")
        st.stop()
    st.title("✨ My GPT")
    with st.form("login", clear_on_submit=True):
        typed = st.text_input("Password", type="password", max_chars=200)
        pressed = st.form_submit_button("Log in")
    if pressed and typed:
        visitor = f"login-{st.context.ip_address}"
        if not (security.allow(visitor, 5, 300) and security.allow("login-all", 100, 3600)):
            st.error("Too many attempts. Wait 5 minutes.")
        elif security.check_password(typed, stored):
            security.forget(visitor)
            state.login_time = time.time()
            st.rerun()
        else:
            time.sleep(1)
            st.error("Wrong password")
    st.stop()


login()
try:
    db.engine()
except Exception as error:
    st.error(f"Could not connect to the database. Check DATABASE_URL. ({type(error).__name__})")
    st.stop()


def test_services():
    checks = {
        "Chat": lambda: llm.ask("Reply with the word OK", light=True),
        "Memory search": lambda: llm.embed(["hello"], "RETRIEVAL_QUERY"),
        "Images": lambda: Image.open(io.BytesIO(tools.generate_image("a red apple"))).verify(),
        "Web search": lambda: tools.web_search("India news", 2) or (_ for _ in ()).throw(RuntimeError("No results")),
        "Voice": lambda: tools.speak("Hello"),
    }
    for name, check in checks.items():
        start = time.time()
        try:
            check()
            st.success(f"{name}: OK ({time.time() - start:.1f}s)")
        except Exception as error:
            st.error(f"{name}: {security.redact(error)}")


with st.sidebar:
    st.title("✨ My GPT")
    if st.button("➕ New chat", width="stretch", type="primary"):
        state.chat_id = None
        st.rerun()
    for chat in db.list_chats()[:12]:
        mark = "▸ " if chat["id"] == state.chat_id else ""
        if st.button(security.safe_md(mark + (chat["title"] or "Chat")[:30]), key=f"open{chat['id']}", width="stretch",
                     type="tertiary"):
            state.chat_id = chat["id"]
            st.rerun()
    with st.expander("⚙️ Settings"):
        language = st.selectbox("Reply language", list(LANGUAGES))
        voice_out = st.toggle("🔊 Speak replies")
        if state.chat_id and st.button("Delete this chat"):
            db.delete_chat(state.chat_id)
            state.chat_id = None
            st.rerun()
        for doc in db.document_names():
            if st.button(security.safe_md(f"Forget {doc['name'][:28]}"), key="doc" + doc["name"]):
                db.delete_document(doc["name"])
                st.rerun()
        for saved in db.list_datasets():
            if st.button(security.safe_md(f"Remove data {saved['name'][:24]}"), key=f"data{saved['id']}"):
                db.delete_dataset(saved["id"])
                st.rerun()
        if st.button("Test connections"):
            if security.allow("test", 2, 300) and security.allow("image", 30, 86400):
                test_services()
            else:
                st.warning("Please wait a few minutes.")
        if not LOCAL and st.button("Log out"):
            state.clear()
            st.rerun()


def show_dashboard(item):
    info = json.loads(item["data"])
    try:
        data = agent.load_data(info["dataset"])
    except IndexError:
        st.caption("This data file was removed.")
        return
    df, key = data["df"], item["id"]
    spec = dash.clean_spec(info["spec"], df)
    view = dash.apply_where(df, spec)
    with st.container(border=True):
        st.subheader(security.safe_md(spec["title"]))
        if view.empty:
            st.warning("No rows match.")
            return
        for start in range(0, len(spec["kpis"]), 2):
            for box, kpi in zip(st.columns(2), spec["kpis"][start:start + 2]):
                box.metric(security.safe_md(kpi["label"]), dash.kpi_value(view, kpi), border=True)
        for number, chart in enumerate(spec["charts"]):
            try:
                st.plotly_chart(dash.make_chart(view, chart, spec["palette"]), width="stretch",
                                key=f"chart{key}_{number}")
            except Exception:
                st.caption(security.safe_md(f"Could not draw: {chart['title']}"))
        try:
            st.download_button("⬇️ Download dashboard", dash.to_html(view, spec), "dashboard.html",
                               "text/html", key=f"html{key}")
        except Exception:
            pass
        st.caption("To change it, just type, for example: add a pie chart of Sales by Region.")


def show_code(item):
    code = item["data"].decode()
    st.code(code, language="python")
    if not (LOCAL and os.getenv("ALLOW_CODE_RUN") == "1"):
        st.caption("Running code is off for safety. To use it on your own PC, add ALLOW_CODE_RUN=1 to .env.")
        return
    key = f"result{item['id']}"
    if st.button("▶️ Run (after reading the code)", key=f"run{item['id']}"):
        try:
            df = agent.load_data(int(item["name"]))["df"]
            state[key] = tools.run_code(df, code)
        except Exception as error:
            st.error(security.redact(error))
    if key in state:
        result = state[key]
        if isinstance(result, (pd.DataFrame, pd.Series)):
            st.dataframe(result)
            keep = isinstance(result, pd.Series) or not isinstance(result.index, pd.RangeIndex)
            st.download_button("⬇️ Download result", security.safe_cells(result.to_frame() if isinstance(result, pd.Series) else result).to_csv(index=keep), "result.csv",
                               "text/csv", key=f"csv{item['id']}")
        else:
            st.text(result)


def show_attachment(item):
    if item["kind"] == "image":
        st.image(item["data"])
        st.download_button("⬇️ Download image", item["data"], f"image{item['id']}.jpg", "image/jpeg",
                           key=f"file{item['id']}")
    elif item["kind"] == "file":
        st.download_button(f"⬇️ {item['name']}", item["data"], item["name"], key=f"file{item['id']}")
    elif item["kind"] == "dashboard":
        show_dashboard(item)
    elif item["kind"] == "code":
        show_code(item)


history = db.get_messages(state.chat_id) if state.chat_id else []
saved_items = db.get_attachments(state.chat_id) if state.chat_id else []
by_message = {}
for item in saved_items:
    by_message.setdefault(item["message_id"], []).append(item)

welcome = st.empty()
if not history:
    welcome.markdown("<div class='hello'><h1>How can I help you?</h1><p>Type, speak or attach a file. "
                     "Ask for answers, code, images, PDFs or dashboards.</p></div>", unsafe_allow_html=True)
for message in history:
    with st.chat_message(message["role"]):
        st.markdown(security.safe_md(message["text"]))
        for item in by_message.get(message["id"], []):
            show_attachment(item)
for note in state.pop("notes", []):
    st.caption(security.safe_md(note))
if state.get("audio", (None,))[0] == state.chat_id and state.chat_id:
    st.audio(state.audio[1], format="audio/mp3", autoplay=True)

value = st.chat_input("Ask anything", accept_file="multiple", accept_audio=True,
                      file_type=rag.TYPES + ["png", "jpg", "jpeg", "webp"])


def handle(value):
    if not (security.allow("minute", 12, 60) and security.allow("day", 300, 86400)):
        st.warning("Too many messages. Please wait a little.")
        return False
    if len(value.files) > 5 or len(value.text or "") > 20_000:
        st.warning("Send at most 5 files and 20,000 characters at a time.")
        return False
    started = time.time()
    question, photos, notes = (value.text or "").strip(), [], []
    attached_text, csv_data, names = "", None, []
    for f in value.files:
        filename = security.clean_name(f.name)
        names.append(filename)
        try:
            security.check_upload(filename, f.getvalue())
            if f.type.startswith("image/"):
                photos.append((f.getvalue(), f.type))
            elif filename.lower().endswith(".csv"):
                df = dash.load_csv(f.getvalue())
                if df.empty or f.size > 5_000_000:
                    raise ValueError("use a CSV with data, under 5 MB")
                csv_data = agent.load_data(db.save_dataset(filename, f.getvalue(), dash.auto_spec(df)))
            else:
                with st.spinner(f"Reading {filename}..."):
                    pieces = rag.read_document(filename, f.getvalue())
                    attached_text += "\n".join(f"[{s}] {t}" for s, t in pieces)
                    rag.add_document(filename, f.getvalue())
        except Exception as error:
            notes.append(f"{filename}: {security.redact(error)}")
    if value.audio:
        with st.spinner("Listening..."):
            try:
                heard = llm.ask([llm.file_part(value.audio.getvalue(), "audio/wav"),
                                 "Write exactly what is said, in the original language. Only the words."],
                                light=True)
                question = f"{question} {heard.strip()}".strip()
            except Exception as error:
                st.error(f"Could not hear that: {security.redact(error)}")
                return
    if not question and photos:
        question = "Describe this picture."
    if not question and attached_text:
        question = "Summarise the attached file."
    if not question and not csv_data:
        state.notes = notes
        return bool(notes)

    # Which CSV are we talking about? The new one, else the last one in this chat.
    data = csv_data
    if not data:
        for item in reversed(saved_items):
            if item["kind"] in ("dashboard", "data"):
                try:
                    data = agent.load_data(json.loads(item["data"])["dataset"])
                    break
                except IndexError:
                    pass
    if not data and "dashboard" in question.lower() and db.list_datasets():
        data = agent.load_data(db.list_datasets()[0]["id"])

    shown = question or "Create a dashboard"
    if names:
        shown += "\n\n📎 " + ", ".join(names)
    welcome.empty()
    with st.chat_message("user"):
        st.markdown(security.safe_md(shown))
    with st.chat_message("assistant"):
        box = st.empty()
        box.markdown("…")
        if question:
            try:
                text, items, more = agent.reply(question, history, photos, data, language, state.chat_id,
                                                attached_text, lambda t: box.markdown(security.safe_md(t)))
            except Exception as error:
                box.error(security.redact(error))
                return
            notes += more
            model = f" · {llm.last_model}"
        else:
            text, items, model = "Here is your dashboard. Tell me what to change.", [], ""
        if csv_data and not any(kind == "dashboard" for kind, _, _ in items):
            items.insert(0, agent.dashboard_item(csv_data))
        box.markdown(security.safe_md(text))

    new_chat = state.chat_id is None
    if new_chat:
        state.chat_id = db.new_chat(shown)
    db.save_message(state.chat_id, "user", shown)
    message_id = db.save_message(state.chat_id, "assistant", text)
    for kind, name, blob in items:
        db.save_attachment(message_id, kind, name, blob)
    notes.append(f"Answered in {time.time() - started:.1f}s{model}")
    state.notes = notes
    # Saving memory happens in the background so you don't wait for it
    if question and not agent.SMALL_TALK.match(question):
        threading.Thread(target=remember, args=(state.chat_id, question, text), daemon=True).start()
    state.audio = (None, None)
    if voice_out:
        try:
            state.audio = (state.chat_id, tools.speak(text, LANGUAGES[language]))
        except Exception:
            notes.append("Voice output failed this time.")
    return True


def remember(chat_id, question, text):
    try:
        rag.remember(chat_id, question, text)
    except Exception:
        pass


if value and handle(value):
    st.rerun()
