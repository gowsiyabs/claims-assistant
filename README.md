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

Then create the tables and load the data, and load the policy documents for search. Both are safe to run again.

```bash
cd backend
python -m claims_assistant.db_init       # tables, forms, endorsements, people, policies
python -m claims_assistant.rag ingest    # policy documents -> policy_chunks (see "Policy search" below)
```

| Table | What it holds |
|---|---|
| `policyholders` | Name and date of birth, checked at sign-up and password reset |
| `users` | Login accounts: username, Argon2 hashes of the password and security answers, failed-attempt counters |
| `policy_forms` | CA-HO3 and CA-HO5 forms and the perils they cover |
| `endorsements` | Add-ons such as CA-EQ1 Earthquake; CA-IL1 applies by state |
| `policies` | Policies, including the insured property address and the form edition that applies |
| `policy_chunks` | The policy documents cut into sections, with embeddings (pgvector) and a full-text index |
| `policy_endorsements` | Which endorsements are on which policy |
| `claims`, `escalations` | Records created by the agent |
| `checkpoints*` | Conversations, saved by thread ID (LangGraph `PostgresSaver`, created automatically) |
| `store*` | Long-term memory, namespace `("users", policyholder_id)` (LangGraph `PostgresStore`, created automatically) |

Forms, editions and endorsements come from [policy_docs/seed_forms_endorsements.json](policy_docs/seed_forms_endorsements.json), the same `CA-` codes the documents use. A policy's coverages are its form's perils plus any perils its endorsements add. Flood is never covered, because it needs a separate policy. Earthquake is covered only with the CA-EQ1 endorsement.

The demo people (addresses and birth dates are in your private `sample_data.json`):

| Policyholder | Policy | Login | Notes |
|---|---|---|---|
| `PH-003` Dana Whitfield | `HOME-3001` | register it yourself | CA-HO5 edition 07-26, Pasadena CA, CA-EQ1 earthquake and CA-SP1 scheduled valuables |
| `PH-001` Priya Raman | `HOME-2001`, `HOME-2002` | `priya` (demo) | CA-HO3; main home in Illinois (CA-IL1), second home in Wisconsin with CA-WB1 water back-up |
| `PH-002` Sam Okafor | `HOME-2003` | `sam` (demo) | CA-HO3, lapsed |

The tests use their own made-up people in `backend/tests/sample_data.json`, which is never loaded into Neon or a running app.

Useful queries in the Neon SQL editor:

```sql
-- Dana's policy with its form and endorsements
select p.policy_number, p.holder_name, p.property_address, p.status, f.name as form, p.form_edition,
       array_agg(e.code || ' ' || e.name) as endorsements
from policies p
join policy_forms f using (form_code)
left join policy_endorsements pe using (policy_number)
left join endorsements e on e.code = pe.endorsement_code
where p.policyholder_id = 'PH-003'
group by p.policy_number, f.name;

-- How the documents were cut
select doc_key, doc_type, count(*) as chunks, max(token_count) as largest
from policy_chunks group by doc_key, doc_type order by doc_type, doc_key;

-- Conversations saved by the checkpointer
select thread_id, checkpoint_id, metadata->>'step' as step from checkpoints order by checkpoint_id desc limit 10;

-- Long-term memory saved by the store
select prefix, key, value, updated_at from store where prefix like 'users.%';
```

## Policy search (RAG)

The assistant answers "is this covered?" questions from the policy's own wording, with section numbers. The documents are in [policy_docs/](policy_docs/): two forms (`CA-HO5` in two editions), six endorsements and a 10,000-word claims handling guide. All are fictional; the insurer is "Lakeside Demo Insurance Company".

The agent's `search_policy_wording(question, policy_number)` tool does this:

1. **Checks the policy belongs to the signed-in policyholder.** The documents to search come from the policy record: its form in its own edition, its endorsements, the state endorsement for where the home is, its declarations page, and the guide. The model only supplies the question and policy number, so it can't widen the search.
2. **Searches twice inside those documents:** vector search (meaning) and Postgres full-text search (exact words, such as `CA-WB2`, which vectors confuse with `CA-WB1`). Old codes such as `HO 04 54` are expanded to `CA-EQ1` first.
3. **Merges the two lists** with reciprocal rank fusion (k = 60), and keeps one part per section.
4. **Returns 5 chunks from the policy's documents, then 2 from the guide**, ranked separately, so the long guide can't push the contract out.

The documents are PDFs, read with pypdf ([rag/pdf.py](backend/claims_assistant/rag/pdf.py)). A PDF stores only pieces of text at positions on a page, so the reader works out the structure from fonts and positions: bold numbered lines are headings, larger gaps start a new paragraph or list item, and aligned pieces are table cells. It joins tables and sentences that run over a page, and drops page headers and footers. Each file is checked against [manifest.json](policy_docs/manifest.json) and the form code, edition and page numbers printed on its pages, so a wrong file, a missing page or a scan without text stops the ingest with an error. The reader is written for this layout; another insurer's PDFs would need their own rules or a tool such as Docling.

How the documents are cut ([rag/chunking.py](backend/claims_assistant/rag/chunking.py)): one chunk per numbered section, each starting with a breadcrumb (`Comprehensive Form (CA-HO5, edition 07-26) > 5. Water damage > 5.3 Continuous or repeated leakage`). Sections over 400 tokens (the model reads 512) are split at paragraph breaks, never inside a table or list item; a long table repeats its header row in each part. Tokens are counted with the model's own tokenizer.

Embeddings: `BAAI/bge-small-en-v1.5` through fastembed (free, CPU, 384 dimensions, about 70 MB downloaded once). Each chunk records the model that embedded it. If the model changes, the ingest re-embeds everything; if one section's wording changes, only that chunk is re-embedded (content hash).

```bash
cd backend
python -m claims_assistant.rag chunks                         # how each document was cut
python -m claims_assistant.rag show CA-HO5@07-26 --section 5.3
python -m claims_assistant.rag ingest                         # load or update policy_chunks
python -m claims_assistant.rag search --policy HOME-3001 "my chimney cracked in the earthquake" --mode all
python -m claims_assistant.rag eval --mode all                # score policy_docs/rag_test_questions.json
python scripts/rag_scale_demo.py                              # filtered search at 100,000 rows
```

`eval` runs the 38 test questions through retrieval only (no LLM) and checks that the expected sections come back. Against Neon: hybrid 29/38 with every expected section, vector only 28, keyword only 27. Hybrid had 1 miss and the other two modes up to 4.

**Scale.** With 201 chunks there is no vector index: Postgres filters to one policy's documents (about 150 chunks) and scans them exactly. [sql/rag_hnsw.sql](backend/claims_assistant/sql/rag_hnsw.sql) adds an HNSW index (`ingest --hnsw`) for when the corpus grows. The catch is filtering: HNSW finds its 40 nearest candidates and then applies the filter. `scripts/rag_scale_demo.py` shows it with 100,000 synthetic chunks in a temporary table that is rolled back afterwards. For a policy with 10% of the rows, filter-after returned 4 rows; for one with 1%, 0. With pgvector 0.8's iterative scans (`hnsw.iterative_scan = relaxed_order`, which every search sets), both returned 10.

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

The tests use a scripted model, a fake embedder and in-memory storage, so they need no API key, never load the embedding model and never touch Neon.

## Layout

| Path | Purpose |
|---|---|
| `backend/claims_assistant/api.py` | FastAPI: chat, history, health, CORS, rate limits; owner check per conversation |
| `backend/claims_assistant/auth.py` | Sign up, sign in, forgot password, `/me`, tokens, demo logins |
| `backend/claims_assistant/agent.py` | LangGraph model ⇄ tools loop; loads saved preferences into the prompt |
| `backend/claims_assistant/tools.py` | `lookup_policy`, `search_policy_wording`, `create_draft_claim`, `escalate_to_adjuster`, `save_preference`. The $5,000 rule is enforced here |
| `backend/claims_assistant/catalog.py` | Forms, editions, endorsements and old-code mapping, from `policy_docs/seed_forms_endorsements.json` |
| `backend/claims_assistant/store.py` | The `sample_data.json` loader, policies, in-memory store, and the switch to Postgres |
| `backend/claims_assistant/rag/` | Policy search: PDF reading, documents, chunking, declarations pages, embeddings, hybrid search, ingest, eval |
| `backend/claims_assistant/sql/rag_schema.sql`, `rag_hnsw.sql` | `policy_chunks` table (pgvector + full text); the optional HNSW index |
| `backend/scripts/rag_scale_demo.py` | Filtered vector search at 100,000 rows: exact scan, HNSW, iterative scans |
| `policy_docs/` | The fictional policy documents (PDF, with `manifest.json`), the catalog and the test questions. |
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
