# claims-assistant

AI claims assistant for homeowners insurance. A policyholder files a claim in one conversation, and hard cases go to an adjuster. Built with LangGraph and GLM-4.6 (through its OpenAI-compatible API). Data and memory are stored in Neon Postgres, and both parts deploy on Render.

The scope and guardrails come from [docs/decisions.md](docs/decisions.md).

```
frontend/  (Render static site)  --POST /chat-->  backend/  (Render web service: FastAPI + LangGraph)
                                                     |-- GLM-4.6
                                                     '-- Neon Postgres: policies, claims, checkpoints, store
```

## Setup

```bash
python -m venv .venv
.venv\Scripts\activate                 # Windows  (macOS/Linux: source .venv/bin/activate)
pip install -e "backend[dev]"
cp backend/.env.example backend/.env   # then set GLM_API_KEY, DATABASE_URL and JWT_SECRET
```

Generate `JWT_SECRET` with `python -c "import secrets; print(secrets.token_urlsafe(48))"`. To get the demo logins, also set `DEMO_PASSWORD`, `DEMO_SECURITY_ANSWER_1` and `DEMO_SECURITY_ANSWER_2` (see [Login](#login)).

`DATABASE_URL` is the Neon **pooled** connection string. If you leave it empty, everything runs in memory: data, conversations and preferences.

## Database (Neon)

The demo people and policies are personal data, so they are not in the repo. Put them in `backend/sample_data.json`, which git ignores:

```bash
cp backend/sample_data.example.json backend/sample_data.json   # then fill in your own people and policies
```

Then create the tables and load the data. This is safe to run again.

```bash
cd backend
python -m claims_assistant.db_init
```

| Table | What it holds |
|---|---|
| `policyholders` | Name and date of birth, checked at sign-up and password reset |
| `users` | Login accounts: username, Argon2 hashes of the password and security answers, failed-attempt counters |
| `policy_forms` | HO-3 and HO-5 forms and the perils they cover |
| `endorsements` | Add-ons such as HO 04 54 Earthquake |
| `policies` | Policies, including the insured property address |
| `policy_endorsements` | Which endorsements are on which policy |
| `claims`, `escalations` | Records created by the agent |
| `checkpoints*` | Conversations, saved by thread ID (LangGraph `PostgresSaver`, created automatically) |
| `store*` | Long-term memory, namespace `("users", policyholder_id)` (LangGraph `PostgresStore`, created automatically) |

A policy's coverages are its form's perils plus any perils its endorsements add. Flood is never covered, because it needs a separate policy. Earthquake is covered only with the HO 04 54 endorsement.

The demo people (addresses and birth dates are in your private `sample_data.json`):

| Policyholder | Policy | Login | Notes |
|---|---|---|---|
| `PH-003` Dana Whitfield | `HOME-3001` | register it yourself | HO-5, Pasadena CA, earthquake and scheduled valuables endorsements |
| `PH-001` Priya Raman | `HOME-2001`, `HOME-2002` | `priya` (demo) | HO-3, main home and second home |
| `PH-002` Sam Okafor | `HOME-2003` | `sam` (demo) | HO-3, lapsed |

The tests use their own made-up people in `backend/tests/sample_data.json`, which is never loaded into Neon or a running app.

Useful queries in the Neon SQL editor:

```sql
-- Dana's policy with its form and endorsements
select p.policy_number, p.holder_name, p.property_address, p.status, f.name as form,
       array_agg(e.code || ' ' || e.name) as endorsements
from policies p
join policy_forms f using (form_code)
left join policy_endorsements pe using (policy_number)
left join endorsements e on e.code = pe.endorsement_code
where p.policyholder_id = 'PH-003'
group by p.policy_number, f.name;

-- Conversations saved by the checkpointer
select thread_id, checkpoint_id, metadata->>'step' as step from checkpoints order by checkpoint_id desc limit 10;

-- Long-term memory saved by the store
select prefix, key, value, updated_at from store where prefix like 'users.%';
```

## Run locally

Two terminals:

```bash
# 1. Backend: API on http://127.0.0.1:8000 (docs at /docs)
cd backend
uvicorn claims_assistant.api:app --reload

# 2. Frontend: Next.js + Tailwind chat on http://localhost:3000
cd frontend
npm install        # first time only
npm run dev
```

Open http://localhost:3000. You land on the sign-in page: sign in as `priya` or `sam`, or create an account for Dana. The chat calls the API at `NEXT_PUBLIC_API_URL`, which defaults to `http://127.0.0.1:8000`. It remembers each policyholder's conversation in the browser, so reloading the page, or restarting the backend, continues the same conversation. The status line under the message box shows whether the API is reachable, whether memory is in Neon, and the current thread ID.

Terminal chat: `python -m claims_assistant --policyholder PH-003`. To continue an earlier conversation, add `--thread <id>`.

### Login

Only policyholders have accounts (role `user`). The `role` column leaves room for staff roles such as adjusters later.

- **Sign up** (`/register`): policy number, last name, date of birth and the property's ZIP code must all match the policy. Then a username, a password (8+ characters) and two security questions. One account per policyholder.
- **Sign in** (`/login`): username and password. The API returns a token that lasts `JWT_EXPIRE_MINUTES` (default 8 hours), and the browser sends it as `Authorization: Bearer <token>`.
- **Forgot password** (`/forgot-password`): username, then last name, date of birth and both security answers. A reset signs out every existing login for that account.
- **Limits**: 5 wrong passwords lock sign-in for 15 minutes, and 5 failed resets lock reset for 15 minutes. Each IP is also limited, for example 10 sign-in attempts a minute.
- **Storage**: passwords and security answers are stored only as Argon2 hashes. Names and answers ignore capital letters and extra spaces.

Libraries: `pwdlib[argon2]` for hashing, `PyJWT` for tokens, `slowapi` for the per-IP limits. The frontend uses none, just `fetch` and a React context ([auth.tsx](frontend/src/lib/auth.tsx)).

**Why a token and not a cookie:** the frontend is a static site on a different `onrender.com` subdomain from the API, and browsers treat those as different sites, so a login cookie would be a blocked third-party cookie. The token is kept in `localStorage`, where page scripts can read it. To move to an HttpOnly cookie, put both services on one domain you own (`app.example.com` and `api.example.com`).

**Demo logins:** with `DEMO_PASSWORD`, `DEMO_SECURITY_ANSWER_1` (first pet) and `DEMO_SECURITY_ANSWER_2` (birth city) set in `backend/.env`, `python -m claims_assistant.db_init` creates `priya` and `sam`. Without a database they are created each time the API starts. Like `sample_data.json`, these values live only on your machine.

### API

| Endpoint | Purpose |
|---|---|
| `POST /auth/register` | Create an account and sign in. Returns a token. |
| `POST /auth/login` | `{"username", "password"}`. Returns a token. |
| `GET /auth/security-questions` | The questions to choose from at sign-up |
| `POST /auth/forgot-password/questions` | `{"username"}`. Returns that account's two questions. |
| `POST /auth/reset-password` | Username, last name, date of birth, both answers, new password |
| `GET /me` | The signed-in account: name and policies |
| `POST /chat` | Send a message: `{"message": "...", "thread_id": "..."}`. Leave out `thread_id` to start a new conversation. |
| `GET /chat/{thread_id}` | Messages so far in a conversation |
| `GET /records` | The signed-in policyholder's claims and escalations |
| `GET /health` | Health check for Render |

`/me`, `/chat` and `/records` need `Authorization: Bearer <token>`. The policyholder ID is read from the token on the server, never from the browser or the model. In `/docs`, sign in with `/auth/login`, then paste the token into **Authorize**.

## Deploy on Render

1. Push to GitHub. In Render, choose **New → Blueprint** and select this repo. [render.yaml](render.yaml) creates two services:
   - `claims-assistant-api`: free web service, region Ohio (same region as Neon)
   - `claims-assistant-web`: static site. Render runs `npm ci && npm run build` and serves the `out/` folder.
2. When Render asks for the secret values, enter `GLM_API_KEY` and `DATABASE_URL` (the same values as in `backend/.env`). Render generates `JWT_SECRET` itself. If you ever change it, everyone is signed out. You can leave `FRONTEND_ORIGINS` and `NEXT_PUBLIC_API_URL` as placeholders for now.
3. After the first deploy, copy the two service URLs and set:
   - on **claims-assistant-api**: `FRONTEND_ORIGINS` = the static site's URL, for example `https://claims-assistant-web.onrender.com`
   - on **claims-assistant-web**: `NEXT_PUBLIC_API_URL` = the API's URL, for example `https://claims-assistant-api.onrender.com`. It's baked in at build time, so the site must be rebuilt after you change it.
   - then redeploy both.
4. Move both services into your Render project.

Free web services go to sleep after about 15 minutes idle, and the first request after that takes about a minute. Open the site once before a demo.

## Test

```bash
cd backend
pytest
```

The tests use a scripted model and in-memory storage, so they need no API key and never touch Neon.

## Layout

| Path | Purpose |
|---|---|
| `backend/claims_assistant/api.py` | FastAPI: chat, history, health, CORS, rate limits; owner check per conversation |
| `backend/claims_assistant/auth.py` | Sign up, sign in, forgot password, `/me`, tokens, demo logins |
| `backend/claims_assistant/agent.py` | LangGraph model ⇄ tools loop; loads saved preferences into the prompt |
| `backend/claims_assistant/tools.py` | `lookup_policy`, `create_draft_claim`, `escalate_to_adjuster`, `save_preference`. The $5,000 rule is enforced here |
| `backend/claims_assistant/store.py` | Policy forms and endorsements, the `sample_data.json` loader, in-memory store, and the switch to Postgres |
| `backend/sample_data.example.json` | Template for your private `sample_data.json` (people and policies) |
| `backend/claims_assistant/db.py` | Neon connection pool, Postgres repo, LangGraph checkpointer and store |
| `backend/claims_assistant/db_init.py`, `sql/schema.sql` | Create the tables and load the sample data |
| `backend/claims_assistant/prompts.py`, `config.py`, `llm.py`, `cli.py` | System prompt, settings, GLM client, terminal chat |
| `frontend/src/lib/api.ts` | Every call to the backend, with the sign-in token |
| `frontend/src/lib/auth.tsx` | Who is signed in: keeps the token, checks it with `/me`, signs out on 401 |
| `frontend/src/app/login`, `register`, `forgot-password` | The sign-in pages |
| `frontend/src/hooks/useChat.ts` | Chat state: remembers each policyholder's thread ID in the browser, reloads history, sends messages |
| `frontend/src/components/` | `ChatApp` (layout, signed-in user, suggestions), `forms` (shared form parts), `MessageBubble`, `Composer`, `StatusBar` |
| `frontend/next.config.ts` | Static export (`output: "export"`), so Render serves it as a static site |
| `render.yaml` | Render Blueprint for both services |
