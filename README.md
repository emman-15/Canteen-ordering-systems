# CMDI Canteen Portal

A web-based canteen ordering system built with Flask. Students order ahead, pay by wallet, GCash, Maya or cash, and track their orders. Canteen admins manage the menu, orders and top-ups.

## Features

**Students**
- Register and sign in with a School ID
- Browse, search and filter the menu of two canteens
- Order for pickup or delivery
- Pay with the in-app wallet, GCash, Maya or cash
- Request custom dishes (cook-to-order) and receive a price quote
- Track orders, get notifications and edit your profile
- Reset a forgotten password with an emailed code

**Canteen admins**
- Dashboard for their own canteen
- Manage menu items, photos, stock and availability
- Update order status, verify payments and upload proof of delivery
- Approve cash top-ups and set GCash/Maya QR details
- Switch the canteen online or offline, and print a QR poster

**Weak signal support:** a service worker saves key pages for offline viewing, and "Add to Cart" taps are queued until the connection returns.

## Tech Stack

Python, Flask, Flask-SQLAlchemy, SQLite (local) or PostgreSQL such as Neon (production), HTML/Jinja2, Bootstrap 5, Gunicorn.

## Getting Started

Requires Python 3.10 or newer.

```bash
git clone https://github.com/emman-15/Canteen-ordering-systems.git
cd Canteen-ordering-systems
python -m venv venv
source venv/bin/activate        # Windows: venv\Scripts\activate
pip install -r requirements.txt
python app.py
```

Open http://localhost:5000. You can also double-click `start_windows.bat`, or run `bash start_mac_linux.command`.

### Default accounts

Sign in with the **User ID**, not the email.

| Role | User ID | Password |
|---|---|---|
| Canteen 1 admin | `ADMIN-001` | `admin123` |
| Canteen 2 admin | `ADMIN-002` | `admin123` (or `ADMIN2_PASSWORD`) |

These apply to a fresh database. Students create their own accounts on the Register page. **Change the admin passwords before real use.**

## Configuration

Copy `.env.example` to `.env`. All variables are optional for local testing.

| Variable | Purpose |
|---|---|
| `SECRET_KEY` | Signs sessions. Set a random value in production |
| `DATABASE_URL` | PostgreSQL URL. Blank uses local `canteen.db` |
| `PORT` | Server port (default 5000) |
| `ADMIN2_PASSWORD` | Initial password for the second admin |
| `XENDIT_SECRET_KEY` | Enables Xendit checkout for GCash/Maya |
| `XENDIT_CALLBACK_TOKEN` | Verifies Xendit webhooks |

For password reset emails, configure one of these:

- Gmail webhook: `GMAIL_WEBHOOK_URL`, optional `GMAIL_WEBHOOK_SECRET`
- SMTP: `MAIL_USERNAME`, `MAIL_PASSWORD`, optional `MAIL_SERVER`, `MAIL_PORT`, `MAIL_FROM`
- Brevo: `BREVO_API_KEY`, `MAIL_FROM_EMAIL`, optional `MAIL_FROM_NAME`
- Resend: `RESEND_API_KEY`, optional `MAIL_FROM`

## Deployment (Render)

1. Create a Web Service from this repository (`render.yaml` is included).
2. Set `DATABASE_URL` to your PostgreSQL connection string.
3. For Xendit, set both Xendit variables and point the webhook to `https://<your-app>/xendit/webhook`.

## Project Structure

The project uses a flat layout.

```
app.py            Routes, database models and offline support
dish_photos.py    Embedded dish photos and logo
*.html            Page templates (admin_*.html are admin pages)
style.css         Styles
requirements.txt  Dependencies
render.yaml       Render configuration
Procfile          Gunicorn start command
```

## Known Limitations

- Without Xendit, GCash/Maya reference numbers are **not verified**. Wallet top-ups are credited immediately and orders are marked paid.
- This is not ready for handling real money without further security work.
