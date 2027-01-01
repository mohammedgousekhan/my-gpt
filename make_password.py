"""Run on your PC to create APP_PASSWORD_HASH for deployment."""
from getpass import getpass

from core.security import hash_password

first = getpass("New app password (12+ characters, hidden while typing): ")
if len(first) < 12:
    raise SystemExit("Too short. Use at least 12 characters.")
if first != getpass("Type it again: "):
    raise SystemExit("Passwords do not match.")
print('\nPaste this into Streamlit secrets:\n')
print(f'APP_PASSWORD_HASH = "{hash_password(first)}"')
