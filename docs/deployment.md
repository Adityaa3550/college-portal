# Putting the site online

This guide uses Render (the site), Neon (the database), Cloudinary (photos) and Brevo (email). Checked against their documentation on 24 December 2026. Plans and limits change, so check the linked pages before you rely on them.

## Before you start

1. **Make the GitHub repository private.** It is public, and its history contains the old student database (`udaanx.db` and two zip files) and the old admin password. On GitHub: Settings, General, Danger Zone, Change visibility. Deleting the files in a new commit is not enough, because the old commits keep them. If the old password is used anywhere else, change it there too.
2. **Choose a Render plan.** A free service [sleeps after 15 minutes without visitors and takes about a minute to wake](https://render.com/docs/free), and Render advises against using it for production. The smallest paid plan is listed on the [pricing page](https://render.com/pricing).
3. **Have an email address on a domain you control**, ideally the university's. Mail sent through a service "from" a Gmail address is often marked as spam.

Never paste the passwords and keys below into chat, email or GitHub.

## 1. Neon: the database

1. Create a project. Pick the region closest to your students that Render also offers, such as Singapore.
2. Open **Connect**, turn **connection pooling off**, and copy the connection string. The address must not contain `-pooler`: [database upgrades need the direct connection](https://neon.com/docs/connect/connection-pooling), and this app keeps its own small pool.

This is `DATABASE_URL`. Paste it as it is, starting with `postgresql://`.

## 2. Cloudinary: photos

Create an account, open **Settings, API Keys**, and copy the "API environment variable". It looks like `cloudinary://KEY:SECRET@CLOUD_NAME`. This is `CLOUDINARY_URL`. If the copied text begins with `CLOUDINARY_URL=`, leave that part out.

## 3. Brevo: email

Sign-up and password reset don't work without email. [Render's free services can only send it through a provider's web API](https://render.com/docs/outbound-connections), so the app supports Brevo's.

1. Create an account and [verify your sender address or domain](https://help.brevo.com/hc/en-us/articles/208836149). The verified address is `MAIL_FROM`.
2. Create an **API key** (not an SMTP key). This is `BREVO_API_KEY`.

On a paid Render plan you can use any SMTP provider instead: set `SMTP_HOST`, `SMTP_PORT=587`, `SMTP_USERNAME` and `SMTP_PASSWORD`, and leave `BREVO_API_KEY` empty.

## 4. Prepare the live database from this computer

Render's free plan has no command line, so the first admin is created from here.

1. Create a secret key:

   ```powershell
   .venv\Scripts\python.exe -c "import secrets; print(secrets.token_urlsafe(48))"
   ```

2. Create the file `var\live.env`. Git ignores this folder.

   ```
   ENVIRONMENT=production
   DATABASE_URL=the Neon address
   SECRET_KEY=the key you just made
   BASE_URL=https://your-service-name.onrender.com
   CLOUDINARY_URL=the Cloudinary value
   MAIL_FROM=your verified sender
   BREVO_API_KEY=the Brevo key
   TRUSTED_PROXY_COUNT=1
   UNIVERSITY_NAME=Your university
   PORTAL_NAME=UdaanX
   ```

3. Use that file in this PowerShell window only:

   ```powershell
   $env:ENV_FILE = "var\live.env"
   ```

4. Create the tables:

   ```powershell
   .venv\Scripts\python.exe -m alembic upgrade head
   ```

5. **Optional.** Copy in the original events, students and registrations. This puts student records online, so decide first whether you want them there. It only works while the database is empty.

   ```powershell
   .venv\Scripts\python.exe -m app.cli import-original var\legacy\udaanx.db
   ```

6. Create the first admin. The first line printed must say **Production database** and show the Neon address.

   ```powershell
   .venv\Scripts\python.exe -m app.cli create-admin
   ```

7. **Close this PowerShell window**, so later commands go back to the local database. Never run the tests from it.

## 5. Render: the site

The branch must be on GitHub first. It has not been pushed.

1. **New, Web Service**, connect the repository, and choose the branch.
2. Fill in:

   | Setting | Value |
   | --- | --- |
   | Language | Python 3 |
   | Region | the same as Neon |
   | Build command | `pip install -r requirements.txt` |
   | Start command | `alembic upgrade head && uvicorn app.main:app --host 0.0.0.0 --port $PORT --no-access-log` |
   | Health check path | `/healthz` |

   The Python version comes from `.python-version`. Keep `--no-access-log`: password links appear in addresses and must not be written to logs.
3. Under **Environment**, add every line of `var\live.env`.
4. Create the service. If the site refuses to start, the log names the missing setting.
5. When it works, store the values in a password manager and delete `var\live.env`. This project folder is inside OneDrive, so the file may also be in OneDrive's recycle bin.

## 6. Check the live site

- [ ] `/healthz` shows `{"ok":true}`, and the home page opens.
- [ ] You can sign in as the admin.
- [ ] **Check the visitor address.** In the admin panel open **Activity log, Connection check**. Compare it with your own public address (search the web for "what is my IP"). If it's different, find your address in the list shown and count its place **from the right**: last is 1, second from last is 2. Set `TRUSTED_PROXY_COUNT` to that number on Render. If it's wrong, sign-in limits either treat all visitors as one person or can be avoided.
- [ ] Create an account with a second email address. The email arrives and its link works.
- [ ] Create an event, upload a poster, publish it, and register with the second account.
- [ ] Redeploy, and confirm the poster is still there.
- [ ] Signed in as the viewer, `/admin` is refused.

## Looking after it

- **Updates:** test locally, then push to the chosen branch. Render deploys it, and the start command upgrades the database.
- **Undoing an update:** use **Rollback** on Render. It doesn't undo database changes, so back up before any update that adds a file in `migrations/versions`.
- **Backups:** Neon can [restore to an earlier moment](https://neon.com/docs/introduction/restore-window) for a limited time: 6 hours on the free plan when this was written, longer on paid plans. Also keep your own copy. It contains personal data, so store it safely:

  ```powershell
  & "C:\Program Files\PostgreSQL\18\bin\pg_dump.exe" -Fc -f var\backup.dump "THE NEON ADDRESS"
  ```

- **Package safety:** Pillow 13.0.0 has a known flaw, CVE-2026-137940, in its ImageMath feature. This app doesn't use that feature. The fix is expected in 13.1, which `requirements.txt` already allows, so a fresh build picks it up.
- **Changing `SECRET_KEY`** doesn't sign anyone out. It makes forms that are already open ask to be reloaded.

## Not tested yet

There were no accounts to try these with, so check them in step 6: real uploads to Cloudinary, real email through Brevo, and running on Render and Neon.
