# AI Meeting Scheduler: React + FastAPI + LangChain + Google Calendar

A full-stack AI agent platform that manages your Google Calendar in plain English: book, reschedule and cancel meetings, find free slots (including with other people), and create recurring meetings.

- **Frontend:** React + Vite + TypeScript chat app with live progress.
- **Backend:** FastAPI with "Sign in with Google", encrypted sessions and saved conversations.
- **Agent:** a LangChain ReAct-style agent. The **`openai/gpt-oss-120b`** model, served by **Groq**, decides which calendar tool to call.

```
You:        Book a 45 min design review with priya@example.com tomorrow at 3pm
            ⟳ Booking the meeting…
Assistant:  Done! "Design review" is booked for 2026-11-24, 15:00–15:45 IST with priya@example.com.
```

## Setup

### 1. Create and activate a virtual environment

```bash
python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
```

### 2. Install dependencies

```bash
pip install -r requirements.txt
```

This also installs `pytest` for the test suite.

### 3. Configure secrets (local development)

```bash
cp .env.example .env
```

Fill in `GROQ_API_KEY` (free key, no credit card: https://console.groq.com/keys). `.env` is for your machine only and is git-ignored; production uses real environment variables instead (see **Production secrets** below).

### 4. Google Calendar OAuth (one-time, done by the app's developer)

The OAuth **client ID and secret** identify **the app** to Google, not a user. Users never see them; they just click **Sign in with Google**. Locally you can keep them in a downloaded `credentials.json`; in production they must come from environment variables (`GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`).

1. Go to https://console.cloud.google.com
2. Create a new project -> enable **Google Calendar API**
3. Create an **OAuth 2.0 Client ID**. Locally, either download it as `credentials.json` into the project root, or copy its **Client ID** and **Client secret** into `GOOGLE_CLIENT_ID` / `GOOGLE_CLIENT_SECRET` in `.env`:
   - **Local use:** a **Desktop app** client is enough (it allows `http://localhost` redirects).
   - **Deployed web app:** a **Web application** client, with your redirect URI added under **Authorized redirect URIs**: `https://<your-domain>/auth/callback`. For local development with a Web client, add `http://localhost:5173/auth/callback`.
4. **OAuth consent screen:** while the app is in **Testing** status, only the Google accounts listed under **Test users** (up to 100) can sign in. To let *anyone* sign in, publish the app and complete Google's verification. Calendar access is a sensitive scope, so Google reviews the app first.

### 5. Run the web app (React + FastAPI)

Needs **Node.js 20.19+** for the frontend. One-time setup:

```bash
cd frontend && npm install && cd ..
# Keep users signed in across server restarts: add a key to .env
python -c "from cryptography.fernet import Fernet; print('TOKEN_ENCRYPTION_KEY=' + Fernet.generate_key().decode())" >> .env
```

**Development** (two terminals, auto-reload on changes):

```bash
uvicorn backend.main:app --reload --reload-dir backend --port 8000   # terminal 1: API (run from the project root)
cd frontend && npm run dev                                           # terminal 2: React app on :5173
```

Open **http://localhost:5173** and click **Sign in with Google**. Vite forwards `/api` and `/auth` to the backend, so everything runs on one origin (no CORS setup).

**Production-style run** (one process, one port):

```bash
cd frontend && npm run build && cd ..
APP_URL=http://localhost:8000 uvicorn backend.main:app --port 8000
```

The backend then serves the built React app too. On a real server, set `APP_URL=https://<your-domain>` (the cookie then becomes HTTPS-only), register `https://<your-domain>/auth/callback` with Google, and run behind HTTPS.

**Production secrets: no secret files on the server.** `credentials.json` and `.env` are for local development only. In production, every secret is an **environment variable injected by the platform's secrets manager**:

| Secret                   | What it is                               |
| ------------------------ | ---------------------------------------- |
| `GOOGLE_CLIENT_ID`     | OAuth client ID (Web application client) |
| `GOOGLE_CLIENT_SECRET` | OAuth client secret                      |
| `TOKEN_ENCRYPTION_KEY` | Fernet key for stored Google tokens      |
| `GROQ_API_KEY`         | LLM API key                              |

Examples of injecting them (the values live in the secrets manager, never in the repository or the image):

```bash
# Google Cloud Run (Secret Manager)
gcloud run deploy scheduler --source . \
  --set-env-vars APP_URL=https://scheduler.example.com \
  --set-secrets GOOGLE_CLIENT_ID=google-client-id:latest,GOOGLE_CLIENT_SECRET=google-client-secret:latest,TOKEN_ENCRYPTION_KEY=token-key:latest,GROQ_API_KEY=groq-key:latest

# Kubernetes: a Secret referenced from the Deployment
#   envFrom:
#     - secretRef: { name: scheduler-secrets }
```

**Safety checks:** when `APP_URL` is `https://…`, the server **refuses to start** if `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` or `TOKEN_ENCRYPTION_KEY` is missing, and it never falls back to `credentials.json`. Secrets are left out of logged settings and error messages. To rotate the Google client secret, update it in the secrets manager and restart; existing logins keep working. Changing `TOKEN_ENCRYPTION_KEY` signs everyone out (stored tokens can't be decrypted), which is also how you'd invalidate all sessions after a leak.

**How it works:**

- **Sign-in:** Google's web OAuth flow with PKCE and a one-time `state`, requesting *offline* access so a login lasts `SESSION_DAYS` (default 7) instead of one hour.
- **Sessions:** the browser only gets an **HttpOnly, SameSite=Lax session cookie**; it never sees a Google token. The server stores the Google credentials **encrypted** (`TOKEN_ENCRYPTION_KEY`) and only a **hash** of the session cookie, in `scheduler.db` (SQLite). State-changing requests also need an `X-CSRF-Token` header.
- **Saved conversations:** your chat is stored per account and survives refreshes, other devices and server restarts. The last 20 turns are kept. **New conversation** clears it; **Sign out** keeps it.
- **Live progress:** replies stream as Server-Sent Events, so you see "Looking for free slots…" while the agent works.
- **Limits:** one message at a time per user (a second tab gets "still working"), 20 messages a minute, 2000 characters per message.
- **API docs:** http://localhost:8000/api/docs

| Setting (env / `.env`)                        | Default                                         | Purpose                                                                          |
| ----------------------------------------------- | ----------------------------------------------- | -------------------------------------------------------------------------------- |
| `APP_URL`                                     | `http://localhost:5173`                       | Where users open the app                                                         |
| `OAUTH_REDIRECT_URI`                          | `{APP_URL}/auth/callback`                     | Google's redirect target                                                         |
| `GOOGLE_CLIENT_ID` / `GOOGLE_CLIENT_SECRET` | - (required in production)                      | The app's OAuth client                                                           |
| `TOKEN_ENCRYPTION_KEY`                        | random per start in dev; required in production | Encrypts stored Google tokens                                                    |
| `DATABASE_PATH`                               | `scheduler.db`                                | Sessions and conversations                                                       |
| `SESSION_DAYS`                                | `7`                                           | Login lifetime                                                                   |
| `COOKIE_SECURE`                               | `true` if `APP_URL` is https                | HTTPS-only cookie                                                                |
| `GOOGLE_CLIENT_SECRETS`                       | `credentials.json`                            | Dev-only fallback: OAuth client file, used if the ID/secret variables aren't set |

### 6. Run the tests

```bash
pytest                                # offline: fake calendar + scripted LLM, ~2s
RUN_LIVE_TESTS = 1 pytest -m live     # optional: real Groq LLM, fake calendar (uses quota)
cd frontend && npm test               # frontend unit tests (Vitest)
cd frontend && npm run typecheck      # TypeScript check
```

The default suite never touches Google Calendar or Groq, so it is free and immune to rate limits. Live tests pause 20 s between tests to stay under Groq's free-tier limits; change this with `LIVE_TEST_PAUSE=<seconds>`.

To record a known bug before fixing it, add a test marked `@pytest.mark.xfail(strict = True, reason = ...)`. Once the bug is fixed, that test starts failing as a reminder to remove the marker.

## What you can ask

| Request                                                        | Tool used                    |
| -------------------------------------------------------------- | ---------------------------- |
| "Schedule a 1:1 with Rahul on Friday at 4pm"                   | `create_event`             |
| "Weekly team sync every Monday at 10 for 6 weeks"              | `create_event` (recurring) |
| "Move my design review to 5pm" / "Rename it to Design sync"    | `update_event`             |
| "Cancel tomorrow's standup"                                    | `delete_event`             |
| "What's on my calendar on the 28th?"                           | `get_calendar_events`      |
| "When are priya@x.com and I both free for 30 min on Thursday?" | `find_free_slots`          |
| "What are my meeting habits?"                                  | `analyse_booking_patterns` |

If a requested time clashes, the agent analyses your booking habits and suggests 2 to 3 alternative slots. The habit analysis covers every timed meeting in the last 30 days that you didn't decline. The "lightest day" is the Monday to Friday day with the fewest meetings, including days with none.

## Features by task

| Task | Feature                                                                                                                                                                     |
| ---- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 2    | Natural language -> create Google Calendar event                                                                                                                            |
| 3    | Past-date guard, conflict detection before creating                                                                                                                         |
| 4    | Smart alternative suggestions using booking pattern analysis                                                                                                                |
| 5    | Reschedule/rename an existing event (`update_event`), matched by date + title                                                                                             |
| 6    | Cancel an existing event (`delete_event`), matched by date + title                                                                                                        |
| 7    | Multi-attendee scheduling: `create_event`, `update_event` and `find_free_slots` check attendees' calendars via the freebusy API                                       |
| 8    | Recurring events: `create_event` accepts `repeat_frequency` (DAILY/WEEKLY/MONTHLY) with `repeat_count` or `repeat_until`                                            |
| 9    | Web app: React frontend + FastAPI backend with Google sign-in and saved multi-turn conversations; modular `backend/` packages (api, services, agent, tools, integrations) |

## Scheduling rules

- **Time zone:** dates and times use **your Google Calendar's time zone** (Settings -> General -> Time zone). It is read once per sign-in, so sign in again after changing it. Each signed-in user gets their own time zone. If it can't be read, the app uses Asia/Kolkata (IST) and tries again on the next request. Daylight-saving time is handled: London meetings are labelled GMT in winter and BST in summer, and durations stay correct when the clocks change.
- **Working hours:** free slots are searched between 09:00 and 18:00 in your time zone, on a 30-minute grid.
- **No past bookings:** events can't be created or moved into the past. For today, free slots start at the next :00 or :30.
- **What counts as busy:**
  - Normal timed events block their time. Back-to-back meetings are allowed (10:00 – 11:00 then 11:00 – 12:00).
  - Events marked **"Show as: Free"** never block.
  - Invitations **you declined** never block. Ones you accepted, marked "maybe", or haven't answered still do.
  - Ordinary **all-day** events (birthdays, holidays) don't block, but an all-day **Out of office** event blocks the whole day.
- **Attendees:** availability is checked through the freebusy API. Calendars that aren't shared with you can't be checked, so they don't block a booking. `find_free_slots` lists them as "could not check availability" instead of treating them as free. When rescheduling, the organizer and attendees who declined are not checked.
- **Matching events:** `update_event` and `delete_event` find events by date plus a case-insensitive part of the title. If more than one event matches, the agent asks you to pick one.
- **Recurring meetings:**
  - Only the first occurrence is checked for conflicts.
  - Updating or deleting a recurring event affects only that one occurrence, not the whole series.
  - All-day events can't be rescheduled with `update_event`.
- **Default duration:** 30 minutes if you don't specify one.

## Project structure

```
Meet_Scheduler/
├── .env.example                  # list of settings, no values (safe to commit)
├── .env                          # dev only: your local secrets (secret, don't share)
├── credentials.json              # dev only: OAuth client file (secret, don't share)
├── scheduler.db                  # sessions + conversations, auto-created (secret, don't share)
├── requirements.txt
├── pytest.ini                    # test config (test path, `live` marker)
│
├── backend/                      # Python: FastAPI server + AI agent
│   ├── main.py                   # create_app(): wires everything together  (uvicorn backend.main:app)
│   ├── core/
│   │   └── config.py             # settings from environment variables, production checks
│   ├── api/                      # HTTP layer
│   │   ├── deps.py               # session cookie + CSRF checks
│   │   ├── rate_limit.py         # per-user rate limiter
│   │   ├── schemas.py            # request/response models
│   │   └── routes/
│   │       ├── auth.py           # /auth/login, /auth/callback, /auth/logout
│   │       ├── chat.py           # /api/me, /api/conversation, /api/chat (SSE), /api/health
│   │       └── frontend.py       # serves the built React app in production
│   ├── services/
│   │   └── chat.py               # runs agent turns: per-user lock, history, errors
│   ├── db/
│   │   └── store.py              # SQLite: hashed sessions, encrypted tokens, saved conversations
│   ├── agent/                    # the LLM agent
│   │   ├── prompts.py            # system prompt and one-off instructions
│   │   ├── llm.py                # Groq call: retry + friendly error messages
│   │   └── loop.py               # ReAct loop (LLM -> tools -> LLM ...)
│   ├── tools/                    # what the agent can do (LangChain tools)
│   │   ├── __init__.py           # ALL_TOOLS / TOOL_MAP registry
│   │   ├── event_tools.py        # create / update / delete / list events, RRULE builder
│   │   └── scheduling_tools.py   # free-slot finder, booking-pattern analysis
│   └── integrations/             # external services
│       ├── google_calendar.py    # per-user context, Calendar API, busy-time/conflict helpers
│       └── google_oauth.py       # "Sign in with Google" (web flow, PKCE, sign-out)
│
├── frontend/                     # React + Vite + TypeScript
│   ├── index.html                # sets the theme before first paint
│   ├── vite.config.ts            # dev proxy: /api and /auth -> localhost:8000
│   ├── src/
│   │   ├── main.tsx              # entry point
│   │   ├── app/App.tsx           # loading / signed-out / signed-in switch
│   │   ├── api/
│   │   │   ├── client.ts         # typed API client (cookie + CSRF header)
│   │   │   └── sse.ts            # streamed-response parser
│   │   ├── features/
│   │   │   ├── auth/             # LoginPage.tsx, authErrors.ts, login.css
│   │   │   └── chat/
│   │   │       ├── ChatPage.tsx  # page layout
│   │   │       ├── useChat.ts    # chat state + server calls
│   │   │       ├── toolLabels.ts # "Looking for free slots…" texts
│   │   │       ├── chat.css
│   │   │       └── components/   # ChatHeader, EmptyState, MessageList, UserMessage,
│   │   │                         # AssistantMessage, ActivityCard, Composer
│   │   ├── components/           # shared UI: Alert, Brand, GoogleIcon, AccountMenu, ThemeSwitcher
│   │   ├── theme/useTheme.ts     # light / dark / system
│   │   ├── lib/initials.ts       # small helpers
│   │   └── styles/               # global CSS: tokens (colours, spacing), base, components
│   └── tests/                    # Vitest, mirrors src/ (api, features, lib, theme)
│
└── tests/                        # pytest, mirrors backend/
    ├── conftest.py               # fixtures for every test (frozen clock, fake calendar, API guard)
    ├── support/                  # clock.py (fixed "now"), fake_calendar.py (fake Google Calendar)
    ├── agent/test_loop.py        # ReAct loop with a scripted LLM
    ├── tools/                    # test_event_tools.py, test_scheduling_tools.py
    ├── integrations/             # test_google_calendar.py, test_google_oauth.py
    ├── api/test_api.py           # cookies, CSRF, streaming, saved history, limits
    ├── core/test_config.py       # secrets from env vars, production checks
    └── live/test_live_llm.py     # optional, real Groq LLM
```

## How it works

```mermaid
flowchart TD
    U[User message] --> E{Web app: POST /api/chat}
    E --> A["run_agent()<br/>load user time zone<br/>add date/time prefix"]
    A --> L["LLM call<br/>ChatGroq gpt-oss-120b + tool schemas"]
    L -->|Groq API error| ERR[Friendly error reply]
    L -->|no tool calls| ANS[Final answer]
    L -->|tool calls| T["Run each tool<br/>Pydantic validation → tool body"]
    T --> G[(Google Calendar API)]
    G --> T
    T -->|"ToolMessage (tool_call_id)"| C{Round < 10?}
    C -->|yes| L
    C -->|no| S["Summary call<br/>tool_choice = none"]
    S --> ANS
    ERR --> R["Return (reply, history)"]
    ANS --> R
    R --> E
```

1. You type a message. The agent adds the current date, time, weekday and your time zone, so words like "tomorrow" can be resolved.
2. The LLM either replies directly or asks to call one or more tools.
3. The agent runs those tools against Google Calendar and sends the results back to the LLM.
4. Steps 2–3 repeat until the LLM gives a final answer, with a limit of 10 rounds. If the limit is reached, one more call is made with tools disabled, so the LLM can tell you what the last round actually did (e.g. that a meeting *was* booked).

**Errors:**

- **Tool errors** (bad arguments, an impossible date, an unknown tool) are sent back to the LLM so it can correct itself.
- **Format checks:** the tool schemas enforce `YYYY-MM-DD` dates and `HH:MM` 24-hour times. Pydantic rejects anything else before the tool runs, and `strptime` then rejects dates that look right but don't exist (`2030-02-30`).
- **Groq API errors** (rate limit, network, bad API key) end the turn with a short explanation instead of crashing. Groq's client already retries rate limits, timeouts and server errors twice. A malformed tool call (`tool_use_failed`) is retried once by the agent.

Tool calls and results are printed in the backend's log (`[Agent] -> Calling tool ...`) so you can see what the agent did; the browser only sees tool names as progress events.

## Code documentation

Every module, function and test has a docstring in Google style, Python's equivalent of Doxygen comments (`Args:` = `@param`, `Returns:` = `@return`, `Raises:` = `@throws`). To read them:

- **VS Code:** hover over any function name.
- **Terminal:** `python -c "import backend.integrations.google_calendar as m; help(m)"`
- **HTML site:** `pip install pdoc && pdoc backend`

> The docstrings of the six `@tool` functions are also sent to the LLM as the tool descriptions. Changing their wording changes how the agent uses the tools.

## Troubleshooting

| Problem                                                                    | Fix                                                                                                                                                                                                                     |
| -------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `ModuleNotFoundError` (e.g. `langchain_groq`)                          | Activate the environment first: `source .venv/bin/activate`                                                                                                                                                           |
| "You've been signed out" / `invalid_grant` from Google                   | The Google login expired or access was revoked (e.g. in the Google account's security settings). Sign in again                                                                                                          |
| `redirect_uri_mismatch` on Google's sign-in page                         | The app's URL isn't allowed for your OAuth client. Use a **Web application** client with `OAUTH_REDIRECT_URI` (default `http://localhost:5173/auth/callback`) listed under **Authorized redirect URIs** |
| `Access blocked: app has not completed verification` / `access_denied` | The account isn't in **Test users** on the OAuth consent screen. Add it, or publish and verify the app                                                                                                            |
| "Calendar access wasn't granted"                                           | On Google's consent screen, tick the calendar permission and sign in again                                                                                                                                              |
| Signed out after refreshing the page                                       | Expected: sign-ins last for one browser session. Click **Sign in with Google** again                                                                                                                              |
| `groq.GroqError` / 401                                                   | `GROQ_API_KEY` is missing or wrong in `.env`                                                                                                                                                                        |
| Groq 429 rate-limit errors                                                 | You've hit the free-tier limit; wait a minute and retry                                                                                                                                                                 |
