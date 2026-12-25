# Putting the site online, free

This uses two free accounts: Neon (the database, including photos) and Render (the site). Email and Cloudinary are optional extras. Checked against their documentation on 25 December 2026. Plans change, so check the linked pages before you rely on them.

## 1. Neon: the database

1. Sign up at [neon.com](https://neon.com) and create a project. Choose the **AWS Singapore** region.
2. Choose **Connect** and copy the address that starts with `postgresql://`. It contains a password, so don't share it.

## 2. Render: the site

[![Deploy to Render](https://render.com/images/deploy-to-render-button.svg)](https://render.com/deploy?repo=https://github.com/Adityaa3550/college-portal)

1. Choose the button above and sign in. `render.yaml` fills in everything except these:

   | Setting | Value |
   | --- | --- |
   | `DATABASE_URL` | the Neon address |
   | `ADMIN_EMAIL` | the first admin's email address, for signing in |
   | `ADMIN_PASSWORD` | a new password of at least 10 characters |
   | `SAMPLE_DATA` | `yes` to fill the site with invented events, `no` to start empty |

2. Approve it and wait for the build. It creates the tables, the first admin and any sample events. If something is missing, the last lines of the build log say what.
3. Open the address Render shows, and sign in as the admin.
4. On Render, delete the `ADMIN_PASSWORD` setting. It is only used while there is no admin.

To remove the sample events later, change `SAMPLE_DATA` to `no` and deploy again. This also deletes sign-ups real people made for sample events.

## 3. Keep it awake

A free Render site [sleeps after 15 minutes without visitors and takes about a minute to wake](https://render.com/docs/free). On [cron-job.org](https://cron-job.org) (free), add a job that opens `https://your-site.onrender.com/static/img/icon.svg` every 10 minutes. Use that address, not the home page or `/healthz`, so the database can rest: Neon's free plan has [100 compute hours a month](https://neon.com/docs/introduction/plans). Render's 750 free hours a month are enough for one site.

## 4. Check the live site

- [ ] The home page opens, and you can sign in as the admin.
- [ ] **Check the visitor address.** In the admin panel open **Activity log, Connection check**. Compare it with your own public address (search the web for "what is my IP"). If it's different, find your address in the list shown and count its place **from the right**: last is 1, second from last is 2. Set `TRUSTED_PROXY_COUNT` to that number on Render. If it's wrong, sign-in limits either treat all visitors as one person or can be avoided.
- [ ] Create a viewer account, register for an event, and check that `/admin` is refused.
- [ ] Upload a poster, deploy again, and confirm the poster is still there.

## How it works without email

- People choose a password when they sign up. The site can't check that an address is really theirs, so it never links past records by email. An admin links them by roll number after checking the student's ID.
- Someone who forgets their password asks an admin. In **People**, **Password link** makes a link that works once. Send it to them privately.
- New admins get their link the same way. Waitlisted people see a new seat in **My events**.
- If the only admin forgets their password, run this in the project folder on this computer. It needs a file `var\live.env` with `ENVIRONMENT=production`, `DATABASE_URL`, `BASE_URL` and any `SECRET_KEY` of 32 characters. Delete the file afterwards.

  ```powershell
  $env:ENV_FILE = "var\live.env"; .venv\Scripts\python.exe -m app.cli create-admin; $env:ENV_FILE = $null
  ```

## Optional: email from a Gmail account

[Render's free services can't use the usual email ports](https://render.com/docs/free), so a small Google script sends the messages. It is free and needs no card or domain. A normal Gmail account can send [100 emails a day](https://developers.google.com/apps-script/guides/services/quotas).

1. Make a key:

   ```powershell
   .venv\Scripts\python.exe -c "import secrets; print(secrets.token_urlsafe(48))"
   ```

2. Open [script.google.com](https://script.google.com) signed in to the Gmail account that should send the emails. Choose **New project**, delete what is there, and paste in all of `docs/gmail-sender.gs`. Replace `PASTE-YOUR-KEY-HERE` with the key and save.
3. Choose **Deploy, New deployment**, then the type **Web app**. Set **Execute as** to **Me** and **Who has access** to **Anyone**. Choose **Deploy** and allow access. Google may warn that it hasn't verified the app. It is your own script, so choose **Advanced** and continue.
4. On Render, add `GMAIL_SCRIPT_URL` (the **Web app URL**, ending in `/exec`) and `GMAIL_SCRIPT_KEY` (the key).

Sign-up then sends a link to prove the address, and password reset works by email.

## Optional: photos on Cloudinary

Photos are kept in the database, up to 600 MB of Neon's free 1 GB. To use Cloudinary instead, set `CLOUDINARY_URL` on Render before uploading photos. Photos already in the database keep showing, but deleting one no longer frees its space there.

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

There were no accounts to try these with: the site on Render and Neon themselves, real email through Google, and Cloudinary. The same set-up command and settings were run on this computer against a local PostgreSQL database.
