# My GPT (Python 3.12)

Chat and voice, RAG (documents + past chats + web), database, auto dashboard, CSV tasks, images.

## One chat for everything
Just type or speak: "send this as a PDF", "generate an image of...", "make an Excel of...", "latest news on...".
Attach a CSV with + to get a dashboard, then type changes like "use green".

## Run on Windows
1. Copy your .env (keys) into this folder, or run run.bat and fill in Notepad.
2. Double-click run.bat. The page is at http://localhost:8501.
3. Problems? Open Settings > Test connections.

## Database
Local: nothing to do; a file mygpt.db is created. It stores chats, documents, CSVs, dashboards and images.
Online: create a free PostgreSQL database at https://neon.com and copy its connection string.

## Before pushing to GitHub
Run `git add .` then `.\.venv\Scripts\python.exe check_secrets.py`. Push only if it says OK.

## Deploy (free, Streamlit Community Cloud)
1. Create a PostgreSQL database at https://neon.com and copy its connection string.
2. Run `.\.venv\Scripts\python.exe make_password.py` and copy the line it prints.
3. Push to GitHub, then at https://share.streamlit.io create an app with main file app.py.
4. Advanced settings: Python 3.12, paste secrets.toml.example filled in.
5. Open the link and log in. Never add LOCAL or ALLOW_CODE_RUN to online secrets.

## Good to know
- Single-user app: everyone with the password sees the same chats and files. See SECURITY.md.
- Free limits are small. When the main model's limit ends, the lighter model answers (shown under the reply).
- Google may use free-tier data to improve its products. Do not upload private or office data.
- Running AI-written CSV code is allowed only on your PC (run.bat), not online.
