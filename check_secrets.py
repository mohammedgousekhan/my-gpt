"""Run before 'git push'. Looks for secrets in tracked files and in all git history."""
import re
import subprocess
import sys
from pathlib import Path

PATTERNS = {"Google API key": r"AIza[0-9A-Za-z_-]{30,}", "Google key": r"AQ\.[0-9A-Za-z_-]{30,}",
            "Database password": r"postgres(ql)?(\+\w+)?://[^\s:/'\"]+:[^\s@'\"]{6,}@[\w.-]+",
            "Private key": r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
            "Quoted secret": r"(GEMINI_API_KEY|CF_API_TOKEN|DATABASE_URL|APP_PASSWORD_HASH)[\"'\]]*[ \t]*[:=][ \t]*[\"'][A-Za-z0-9_:/+=.@-]{16,}",
            "Filled-in secret": r"(?m)^[+]?(GEMINI_API_KEY|CF_API_TOKEN|CF_ACCOUNT_ID|DATABASE_URL|APP_PASSWORD_HASH)[ \t]*=[ \t]*[\"']?[A-Za-z0-9_:/+=.-]{8,}"}


def decode(data):
    # Dropping zero bytes also lets us read UTF-16 files made by PowerShell
    return data.replace(b"\x00", b"").decode("utf-8", errors="replace")


def git(*args):
    done = subprocess.run(["git", *args], capture_output=True)
    if done.returncode:
        sys.exit("Could not run git. Run this inside your project after 'git init' and 'git add .'")
    return decode(done.stdout)


def own_values():
    values = {}
    for path in (Path(".env"), Path(".streamlit/secrets.toml")):
        if not path.exists():
            continue
        for line in decode(path.read_bytes()).lstrip("\ufeff\ufffd").splitlines():
            name, sep, value = line.partition("=")
            value = value.strip().strip("\"'")
            if sep and not name.startswith("#") and len(value) >= 8:
                values[name.strip()] = value
    return values


files = git("ls-files").splitlines()
if not files:
    sys.exit("Nothing is added yet. Run 'git add .' first.")
problems = []
for name in files:
    base = Path(name).name
    if base in (".env", "secrets.toml") or base.endswith((".db", ".sqlite", ".pem", ".key")):
        problems.append(f"Private file is tracked: {name}")

has_commit = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True).returncode == 0
places = {"staged files": git("diff", "--cached")}
places.update({name: decode(Path(name).read_bytes()) for name in files if Path(name).is_file()})
if has_commit:
    places["git history"] = git("log", "--all", "-p", "--text", "--no-color")
    names = git("log", "--all", "--name-only", "--pretty=format:").splitlines()
    problems += [f"Private file is in history: {n}" for n in set(names)
                 if Path(n).name in (".env", "secrets.toml") or n.endswith((".db", ".sqlite"))]

for where, text in places.items():
    for label, pattern in PATTERNS.items():
        if re.search(pattern, text):
            problems.append(f"{label} found in {where}")
    for label, value in own_values().items():
        if value in text:
            problems.append(f"Your {label} value found in {where}")

if problems:
    print("STOP. Do not push:")
    print("\n".join(sorted(set(problems))))
    sys.exit(1)
print(f"OK: no secrets found in {len(files)} files" + (" or in git history." if has_commit else "."))
