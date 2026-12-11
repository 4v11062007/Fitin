# Dayora backend (Flask + SQL database)

## Run it on your computer
```
cd dayora-backend
pip install -r requirements.txt
python app.py
```
Open http://localhost:5000. The server serves the Dayora app and the API together.
The database file `dayora.db` (SQLite) is created automatically on first run.

## Database tables
| Table | What it stores |
|---|---|
| users | email, name, hashed password, work day start/end |
| tasks | one-off tasks: title, length, priority, due date, fixed start, picked day, done |
| repeats | repeating tasks: title, length, priority, usual time, reminder, weekdays |
| repeat_days | per date: repeating task done, skipped, or moved to a picked time |

## API (all under /api, JSON)
Send `Authorization: Bearer <token>` on every call except register, login and health.

| Method | Path | Does |
|---|---|---|
| POST | /auth/register | `{name,email,password}` → `{token,user}` |
| POST | /auth/login | `{email,password}` → `{token,user}` |
| GET / PATCH / DELETE | /me | read profile; change `name`, `start`, `end`; delete account |
| POST | /me/password | `{password}` |
| GET / PUT | /data | whole planner state (what the app syncs) |
| GET / POST | /tasks | list (`?done=true`, `?due=YYYY-MM-DD`) / create |
| PATCH / DELETE | /tasks/<id> | update / delete a task |
| GET / POST | /repeats | list / create repeating tasks |
| DELETE | /repeats/<id> | delete a repeating task and its history |
| GET | /stats | totals and minutes finished per day |
| GET | /health | server check |

## Putting it online (so the phone app can use it)
1. Push this folder to GitHub.
2. On Render.com: New > Web Service > pick the repo.
   Build: `pip install -r requirements.txt`  Start: `gunicorn app:app`
3. Add environment variables: `SECRET_KEY` (long random text) and `DATABASE_URL`
   (a free Render PostgreSQL URL; also add `psycopg2-binary` to requirements.txt).
   SQLite works for testing, but free hosts erase its file when they restart.
4. Open the Render link on your phone and "Add to Home Screen". Because the server serves the app,
   nothing else needs changing. If you host the app somewhere else, set `API_BASE` near the top of
   the script in `static/index.html` to your server address.

## Keep it safe
- Always set your own `SECRET_KEY` when it is online.
- Set `CORS_ORIGINS` to your app's address instead of `*` once you know it.
