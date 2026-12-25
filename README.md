# Campus events portal

A campus events website with two roles, Viewer and Admin. Built with FastAPI, Jinja2, SQLAlchemy and PostgreSQL.

## Run it on this computer

```powershell
powershell -ExecutionPolicy Bypass -File scripts\dev.ps1
```

This starts the project's own database (port 5433, data in `var\pgdata`) and the site at http://127.0.0.1:8000.

Create the first admin. You choose the password, and it is hidden while you type:

```powershell
.venv\Scripts\python.exe -m app.cli create-admin
```

Later admins are invited from **People** in the admin menu. In development no email is sent: links are saved in `var\outbox`.

## Set up from scratch

1. `python -m venv .venv`, then `.venv\Scripts\python.exe -m pip install -r requirements-dev.txt`
2. Copy `.env.example` to `.env` and fill it in. Development mode only accepts a database on this computer.
3. `.venv\Scripts\python.exe -m alembic upgrade head`
4. Optional: `.venv\Scripts\python.exe -m app.cli import-original path\to\udaanx.db` copies the original app's events, students and registrations into an empty database.

## Public site

Home, events (list and calendar), event pages, Campus Community and photo galleries are open to everyone. Signed-in people can register, join the waitlist, save events, give feedback and print certificates from My events.

- **Featured events:** tick "Feature this on the home page" on an event. If none are ticked, the soonest events are shown.
- **Series:** give repeated events the same series name to show them as one card.
- **Certificates:** available once an event has ended and the person is marked present or has a result.

## Admin panel

Sign in as an admin and open `/admin` to manage events, posters and galleries, registrations, the waitlist, attendance, results, Excel imports, accounts, schools and clubs, analytics and the activity log.

To post photos of an event, open **Photos** in the admin panel (`/admin/photos`), choose the event and drop the pictures in. Only admins can post; everyone can see photos of published events.

Photos are kept in `var/media` during development. On the live site they are kept in the database, or on Cloudinary if `CLOUDINARY_URL` is set, because the server's own disk is temporary.

## Sample data

Fills the local site with 33 invented events, 288 invented students, attendance, results, ratings and pictures, so that every page and chart has something to show. Dates are set around the day you add it.

```powershell
.venv\Scripts\python.exe -m app.cli sample-data add
.venv\Scripts\python.exe -m app.cli sample-data remove
```

Removing it leaves everything else, but also deletes any sign-ups real accounts made for sample events. On the live site, the `SAMPLE_DATA` setting controls it instead. The pictures in `app/sample_images` were drawn for this project.

## Tests

```powershell
.venv\Scripts\python.exe -m pytest
```

Tests use `TEST_DATABASE_URL` and erase it each time. Its name must end in `_test`.

## Good to know

- Every route must declare `public`, `signed_in` or `admin_only`. The app refuses to start otherwise.
- `var\` holds the local database, development mail and the original app's files, including student records. It is never committed.
- To put the site online, follow [docs/deployment.md](docs/deployment.md).
- Fonts: Fraunces and Outfit, under the SIL Open Font License (`app/static/fonts`).

## Report

`docs/detailed-report.docx` describes the features, design, statistics, security and tests. `docs/project-report.docx` is the original project report.
