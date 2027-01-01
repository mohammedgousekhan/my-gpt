# Security review (single-user app)

| Area | Status |
|---|---|
| Login / access control | Deny by default online; scrypt password hash; 5 tries per 5 minutes per visitor (100 per hour in total); 8 hour session |
| Secrets | Only in .env (PC) or Streamlit secrets (online); hidden from errors; check_secrets.py |
| SQL injection | All queries go through SQLAlchemy with parameters |
| XSS / data leaks | No raw HTML from users or AI; markdown images disabled |
| Uploads | Server checks type, content and size; files are never saved as programs |
| Prompt injection | Outside text marked untrusted; fewer tools after web search; code needs a click |
| AI code | Off by default, PC only. The block list can be bypassed: read code before running |
| Rate limits | 12 messages/minute, 300/day, 30 images/day (reset when the app restarts) |
| CSRF / CORS | Streamlit protections switched on |
| Errors / debug | Details hidden |
| Spreadsheet formulas | Escaped in exports |

## Limits
- One password, one user. Everyone who knows it sees all data. Not for multiple customers.
- Streamlit Community Cloud does not let an app set its own HTTP security headers (CSP, etc).
- Data in the database is encrypted in transit, not by the app itself. Do not store sensitive data.
- Heavy password guessing by others can temporarily block your own login.
- A link in an answer shows its address. Do not click addresses you do not trust.
- Pillow 13.0.0 has CVE-2026-137940 (ImageMath); this app does not use ImageMath. Update when fixed.

## Not applicable
Payments, prices, quantities, coupons, roles/admin pages, OTP, OAuth, JWT, WebSockets of our own,
server templates, JavaScript prototype pollution, user-supplied URL fetching (SSRF).

## If a key leaks
Delete it at the provider and create a new one. Removing it from GitHub is not enough.
