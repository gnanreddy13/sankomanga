# Deploying

sankomanga is one Python program that serves the website too, so any host
that can run Python works. These steps are for [Railway](https://railway.com).

## Steps

1. **Create the service.** New Project → Deploy from GitHub repo → pick the
   repository. Railway sees `requirements.txt`, installs the packages, uses
   the Python version in `.python-version`, and sets `PORT` itself.
2. **Set the start command** (Settings → Deploy → Custom Start Command):
   `python main.py`. Without it, Railway guesses a FastAPI command that
   skips the app's own setup (`create_app` and the server settings in
   `main.py`) and fails to start.
3. **Set the variables** (Variables tab):

   | Variable | Value | Why |
   |---|---|---|
   | `TRUSTED_PROXY_HEADER` | `X-Real-IP` | Railway's proxy passes each visitor's address in this header. Without it, all visitors share one rate limit. |
   | `SITE_URL` | `https://your-domain` | Only with your own domain. Otherwise link previews use Railway's address automatically. |

4. **Check two settings** (Settings tab):
   - **Replicas: 1** (the default). The AniList rate limit is counted inside
     the program, so there must be exactly one copy.
   - **Healthcheck path: `/api/health`**, so a broken deploy never replaces a
     working one.
5. **Get an address:** Settings → Networking → Generate Domain, or add your
   own domain and set `SITE_URL`.

Every push to GitHub then deploys a new version.

## After the first deploy

- `/api/health` answers `{"status":"ok"}`.
- The home page, a search and a title page work.
- Visitors are told apart: keep one computer over the limit for a minute with
  the command below (most lines should be `429`). While it runs, a phone on
  mobile data should still search normally. The limit recovers within seconds,
  so a short burst isn't enough.

  ```bash
  for i in {1..200}; do curl -s -o /dev/null -w '%{http_code}\n' "https://your-domain/api/search?q=berserk"; done | sort | uniq -c
  ```

- Pasting the address into a chat app shows the link preview.

## Playing fair with AniList

AniList's [terms of use](https://docs.anilist.co/guide/terms-of-use) shape a
few choices:

- **No storing their data:** the cache lives only in memory, every entry
  expires (10 minutes for searches, 1 hour for title pages, 6 hours for the
  home covers), and it holds at most 1,000 entries.
- **No mass collection:** data is fetched only when someone looks something
  up, plus the home covers about five times a day.
- **Their rate limit** (currently 30 a minute): the app stays at 20 a minute
  and pauses when AniList says "too many requests". Hence one copy only.
- **Credit:** every page says "Data from AniList", and each title page links
  to it.
- **No list or progress tracking:** AniList doesn't allow competing tracker
  services.
