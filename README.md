# Learning Odyssey

Learning Odyssey is an educational adventure platform built with FastAPI,
WebSockets, Supabase, OpenAI, and Gemini models. It delivers 10-chapter,
story-driven learning sessions where players choose a story world and a
lesson topic, make an agency choice in the opening chapter, answer lesson
questions, revisit ideas in reflect chapters, and finish with a dedicated
summary experience.

## Current Experience

- Storybook-style landing page with Google sign-in and guest access.
- Responsive 3D carousels for story-world and lesson-topic selection, with
  Playwright screenshot coverage for desktop and mobile layouts.
- A fixed 10-chapter adventure structure managed by `AdventureState`,
  covering story, lesson, reflect, and conclusion chapters, followed by a
  separate summary page.
- An agency system introduced in chapter 1 and carried through the story,
  reflect chapters, and conclusion.
- AI-generated text, image prompts, and chapter illustrations with tracked
  character and agency visuals.
- Resume and abandon flows for authenticated and guest adventures backed by
  Supabase persistence.
- A sticky reader header with chapter progress and an overflow-aware context
  ticker that keeps the active story world and lesson topic visible, including
  mobile and reduced-motion fallbacks.
- A loading overlay with 45 rotating phrases served by
  `/api/loading-phrases`.
- A once-per-user feedback prompt after chapter 5, with optional follow-up
  contact collection for guest users who leave negative feedback.
- A standalone summary application served under `/adventure/summary`,
  including a chapter timeline, question review, and telemetry-based
  time-spent stats.

## Architecture

- Backend: FastAPI routes in `app/routers/` handle the landing flow,
  WebSocket gameplay, summary APIs, and feedback APIs.
- Adventure orchestration: `AdventureStateManager`, `ChapterManager`, and
  `StateStorageService` manage flow, persistence, reconstruction, and
  server-authoritative state handling. `AdventureState` is the single source
  of truth.
- AI services: `app/services/llm/` routes story and image-scene text generation
  to GPT-5.6 Luna with low reasoning through the Responses API. Story and
  reflect chapters use structured outputs with exactly three validated choices;
  summaries, prompt synthesis, and formatting remain on Gemini Flash Lite.
- Frontend: Jinja templates and modular ES modules drive login, selection,
  live chapter streaming, resume modals, context ribbon, and feedback UX.
  The summary page is served as a separate built bundle from
  `app/static/summary-chapter/`.
- Persistence and analytics: Supabase stores adventures, telemetry events,
  and user feedback. Telemetry powers summary statistics, and the optional
  `feedback-notify` Edge Function can send feedback emails through Resend.
- Testing: pytest covers backend services and data loaders, simulation
  scripts exercise the WebSocket flow, deterministic Playwright tests guard
  the complete browser UI and focused regressions, and Codex Browser performs
  the live model-driven release journey.

## Content Library

### Story worlds

- Circus & Carnival Capers (`circus_and_carnival_capers`)
- Clockwork Sky City (`clockwork_sky_city`)
- Dream Library of Lost Stories (`dream_library_of_lost_stories`)
- Enchanted Forest Tales (`enchanted_forest_tales`)
- Festival of Lights & Colors (`festival_of_lights_and_colors`)
- Jade Mountain (`jade_mountain`)
- Living Inside Your Own Drawing (`living_inside_your_own_drawing`)
- Tiny World Under the Floorboards (`tiny_world_under_the_floorboards`)
- Underwater Kingdom of Sunken Ships
  (`underwater_kingdom_of_sunken_ships`)
- Whispering Desert Oasis (`whispering_desert_oasis`)

### Lesson topics

- Ancient Civilizations
- Astronomy
- Dinosaurs and Prehistoric Life
- Farm Animals
- Human Body
- Inventions and Inventors
- Music and Sound
- Oceans and Marine Life
- Singapore History
- Volcanoes Earthquakes and Weather

## Getting Started

### Prerequisites

- Python 3.10 or newer
- Node.js and npm
- A Supabase project
- An OpenAI API key for story and image-scene text generation
- A Google API key for Gemini Flash Lite support tasks and image generation

### Local setup

1. Create and activate the virtual environment:

   ```bash
   python -m venv .venv
   source .venv/bin/activate
   ```

2. Install Python dependencies:

   ```bash
   pip install -r requirements.txt
   ```

3. Install Node-based tooling used for Playwright and summary bundle
   maintenance:

   ```bash
   npm install
   ```

4. Create a local `.env` file in the repository root.

5. Apply the Supabase schema if you are provisioning a project from scratch:

   ```bash
   npx supabase login
   npx supabase link --project-ref <project-ref>
   npx supabase db push
   ```

   Existing projects need the [start_adventure migration](supabase/migrations/20261226010000_start_adventure.sql)
   before running this version. It adds a PostgreSQL function that the server
   calls with the service role to create a playable adventure.

6. Start the app:

   ```bash
   python -m uvicorn app.main:app --reload
   ```

7. Open `http://127.0.0.1:8000/`.

### Environment variables

| Variable | Required | Purpose |
| --- | --- | --- |
| `SECRET_KEY` | Yes | Signs app session cookies; required at startup and separate from Supabase Auth. |
| `GOOGLE_API_KEY` | Yes | Gemini Flash Lite support tasks and image-generation workflows. |
| `SUPABASE_URL` | Yes | Supabase project URL for storage, browser clients, and Auth verification. |
| `SUPABASE_ANON_KEY` | Yes | Publishable (`sb_publishable_...`) API key for browser login and backend Auth verification. Legacy `anon` keys remain supported during migration. |
| `SUPABASE_SERVICE_KEY` | Yes | Server-only secret (`sb_secret_...`) API key for adventures, telemetry, and feedback storage. Legacy `service_role` keys remain supported during migration. |
| `APP_ENVIRONMENT` | Recommended | Environment label for telemetry and logging. Set to `production`/`prod` to omit LLM bodies from rotating logs and hide `/openapi.json`, `/docs` and `/redoc`. Any Railway deployment (`RAILWAY_ENVIRONMENT` set) is treated as production too. |
| `OPENAI_API_KEY` | Yes | GPT-5.6 Luna story and image-scene text generation. |
| `ALLOWED_HOSTS` | Optional | Comma-separated host allowlist for `TrustedHostMiddleware`. |
| `PROXY_TRUSTED_HOSTS` | Optional | Comma-separated trusted proxy hosts for proxy-header handling. |
| `CORS_ALLOW_ORIGINS` | Optional | Comma-separated CORS allowlist. Defaults to local dev origins. |
| `CORS_ALLOW_CREDENTIALS` | Optional | Enables or disables credentialed CORS requests. |
| `HTTPS_ONLY` | Optional | Forces secure session cookies when enabled. |
| `RESEND_API_KEY` | Optional | Supabase Edge Function secret for feedback notification email delivery. |
| `FEEDBACK_NOTIFICATION_EMAIL` | Optional | Supabase Edge Function secret for the feedback notification recipient. |

The app runtime loads local `.env` values in development. Keep `.env` and
`.env.*` untracked and out of Docker build contexts; see
`docs/security/deployment-model.md` for the deployment policy.

HTTP and WebSocket token checks share `app/auth/supabase_auth.py`, which calls
`/auth/v1/user` on the configured Supabase project and uses Auth's returned user
UUID. The app does not read `SUPABASE_JWT_SECRET`. Follow the
[credential and signing key migration order](docs/security/deployment-model.md#supabase-credential-and-signing-key-migration)
before replacing or revoking existing keys.

## Common Commands

Run commands from the repository root with `.venv` activated. For pytest,
prefer `python -m pytest` over bare `pytest` if your shell does not place the
repo root on `PYTHONPATH`.

### Daily development

| Task | Command |
| --- | --- |
| Start the FastAPI app | `python -m uvicorn app.main:app --reload` |
| Run the full Python test suite | `python -m pytest` |
| Run a focused test module | `python -m pytest tests/test_summary_service.py -q` |
| Replay migrations in a temporary PostgreSQL database with PGlite | `npm run test:migrations` |
| Check adventure progress, retries and summary reveal with TLC | `bash tools/run_formal_verification.sh` |
| Run deployment guardrails locally | `bash tools/check_deployment_security.sh` |

### Browser regression

| Task | Command |
| --- | --- |
| Run the main Playwright suite | `npm run test:browser` |
| Run deterministic CI browser tests | `npm run test:browser:ci` |
| Run carousel visual regression tests | `npm run test:visual:carousel` |
| Refresh carousel screenshots | `npm run test:visual:carousel:update` |
| Audit a completed live E2E run in Supabase | `.venv/bin/python tools/audit_e2e_supabase.py --state-id <uuid>` |

Pull requests run the deterministic Chromium browser suite. Scheduled and
manual CI runs add WebKit/mobile coverage and compare six carousel screenshots
in Chromium on Ubuntu 24.04. Local macOS runs use separate Darwin baselines.
See [browser testing](memory-bank/testingGuidelines.md#browser-regression)
for how to refresh the screenshots.

For release validation, follow the
[live release journey](memory-bank/testingGuidelines.md#live-release-journey):
run the automated preflight first, complete the real 10-chapter journey and Memory Lane
handoff in Codex Browser, then audit the saved adventure and telemetry directly
in Supabase.

### Memory Lane from Chapter 10

Both commands resume a [saved Clockwork Sky City adventure](tests/memory_lane/chapter_10.json)
at the conclusion. You can try the ending without generating the first nine
chapters or setting up a Supabase project, API keys or a local `.env` file.

Complete steps 1 and 2 of [local setup](#local-setup) to install the Python
dependencies in `.venv`. Then run these commands from the repository root once.

```bash
npm ci
npx playwright install chromium
```

- `npm run preview:memory-lane` opens Chromium at Chapter 10 with **2 of 3**
  astronomy questions correct **(67%)**. Click **Take a Trip Down Memory Lane**
  to explore the ten recaps and review each answer. Close the window to stop
  the server. Run the command again to reset the adventure.
- `npm run test:memory-lane` checks **0/3 (0%), 1/3 (33%), 2/3 (67%) and
  3/3 (100%)** in Chromium. Each test checks the score at the ending, clicks
  the button, verifies the saved completion and summary API response, expands
  all ten recaps and checks the grading of every answer. Three more cases
  cover an unfinished save, a missing explanation and a completed adventure
  with no answers. CI runs these tests on pull requests.

Run one command at a time. Each starts the app on `127.0.0.1:8179` with a
temporary SQLite database. The browser uses the app's WebSocket and summary
page. The local server simulates sign-in and telemetry, supplies a fixed
Chapter 10 recap and uses a local illustration. No model calls are needed.

Memory Lane counts each recorded lesson answer once. If a saved review is
incomplete, it can recover answers and explanations from the corresponding
lesson chapters. Unanswered prompts earn no grade. With no recorded answers,
the page shows zero questions answered and keeps the chapter recaps.

When a direct Gemini summary request fails, the chapter manager retries by
streaming. If generation fails, an excerpt can fill a missing recap. A fallback
preserves any title or recap already saved for that chapter.

### Simulations and summary tooling

| Task | Command |
| --- | --- |
| Fully automated simulation run with server management | `python tests/simulations/run_test_analysis.py --runs 3` |
| Analyze the most recent simulation log only | `python tests/simulations/run_test_analysis.py --analyze-only` |
| Run raw WebSocket simulations against an existing server | `python tests/simulations/adventure_test_runner.py --runs 5 --host localhost --port 8000` |
| Generate one reusable full-adventure state file | `python tests/simulations/generate_all_chapters.py --category enchanted_forest_tales --topic "Singapore History"` |
| Generate chapter summaries from the latest saved simulation state | `python tests/simulations/generate_chapter_summaries.py --compact` |
| Generate React-compatible summary JSON | `python tests/simulations/generate_chapter_summaries.py --react-json --react-output tests/summary_data.json` |
| Preview the summary page with saved simulation data | `python tests/summary_chapter_preview.py --state-file logs/simulations/simulation_state_<timestamp>_<run_id>.json --port 8001` |
| Check summary reconstruction and formatting in Python | `python -m pytest tests/test_summary_button_flow.py -q` |

### Utilities

| Task | Command |
| --- | --- |
| Analyze large files by line count | `python tools/code_complexity_analyzer.py -s code -n 20` |
| Generate optimized image variants | `python tools/optimize_images.py app/static/images/stories` |
| Refresh the served assets from a separate React checkout | `python tools/build_summary_app.py --source-dir /path/to/summary-app --output-dir app/static/summary-chapter` |

The repository already includes the served summary bundle in
`app/static/summary-chapter/`, so most local development does not need to
rebuild it. To build locally, omit `--output-dir` and look in the React
checkout's `dist/` directory. When updating the served bundle, the tool
keeps the existing HTML page and runtime scripts and updates the script
and stylesheet references. Use `--skip-install` if dependencies are installed.

## HTTP and WebSocket Surface

### UI routes

| Route | Purpose |
| --- | --- |
| `GET /` | Landing page with Google login and guest entry. |
| `GET /select` | Story-world and lesson-topic selection flow. |
| `GET /story/{chapter}` | Legacy chapter URL that renders the current single-page adventure flow for chapters 1-10. |
| `GET /adventure/summary` | Standalone summary front-end. |
| `GET /api/loading-phrases` | Returns the rotating loader phrase list. |

### Adventure state and summary APIs

| Route | Purpose |
| --- | --- |
| `GET /api/user/current-adventure` | Returns the current authenticated user's incomplete adventure, if any. |
| `GET /api/adventure/active_by_client_uuid/{client_uuid}` | Looks up an active guest-linked adventure for the authenticated user. |
| `POST /api/adventure/{adventure_id}/abandon` | Abandons an incomplete adventure owned by the authenticated user. |
| `GET /adventure/api/adventure-summary?state_id=<uuid>` | Returns summary data for a completed adventure. Unfinished or abandoned adventures return HTTP 400. |
| `POST /adventure/api/store-adventure-state` | Imports a finished adventure for an authenticated user. Omit `adventure_id`. An existing owned ID returns HTTP 409. The last story chapter must be a conclusion, optionally followed by a summary. Other endings return HTTP 422. |
| `GET /adventure/api/get-adventure-state/{state_id}` | Fetches a stored adventure state by ID. |

Both active adventure lookups return `story_category_id` for comparison
and WebSocket connections, and `story_category` for display.

The summary API checks the stored completion flag and the original ending
before reconstructing chapters. Abandonment and expiry also set the completion
flag. To distinguish those cases at Chapter 10, the server marks the checkpoint
with `state_data.summary_pending` until the final save. Older records that end
at the conclusion and lack this marker still use the saved completion flag.

### Feedback APIs

| Route | Purpose |
| --- | --- |
| `POST /api/feedback` | Stores positive or negative feedback for an adventure. |
| `GET /api/feedback/check` | Returns whether the current user or guest client has already submitted feedback. |

### WebSocket gameplay endpoint

The live adventure flow runs through:

```text
/ws/story/{story_category}/{lesson_topic}
```

Supported query parameters:

- `client_uuid`: guest identity and guest-resume tracking
- `difficulty`: optional lesson difficulty hint
- `token`: authenticated JWT for secure ownership checks
- `resume_adventure_id`: explicit adventure ID to resume

The server enforces ownership checks for resumed authenticated adventures,
keeps the authoritative state for summary reveal, and applies an in-memory
concurrent-connection limit per client IP.

To continue an existing adventure, connect with `resume_adventure_id` and
send choices over the WebSocket. The server saves the resulting progress.

Resume uses the story world and lesson topic from the saved row, then the
saved metadata, then the browser if both are missing. New adventures also
store the lesson topic in metadata.

When a plan is missing or incomplete, the server keeps the recorded chapter
types and answers and finds a valid continuation. A saved start can resume
at Chapter 1. A completed legacy story keeps its original chapters, with any
summary outside the story length.

If the recorded history has no valid continuation or the final story slot
lacks a recorded conclusion, the server sends `resume_failed` and closes the
socket. The player can return home to check the save. Resume leaves the
original record intact. A retired checkpoint cannot be reopened to reveal
a summary.

A saved chapter starts with `chapter_update` carrying `replay: true`. The reader
clears previous text and choices even when the chapter number is unchanged.
Only the conclusion can generate a new illustration during replay. A progress
update after a streamed ending keeps the ending in place. The reader treats
JSON objects with a string `type` as messages and other text frames as prose.
The server wraps words resembling JSON objects in a `story` message so the
reader can display literal control examples safely.

### Saving and retrying an adventure

The reader sends each choice with `id`, `text` and `chapter_number`. The server
checks the number and the offered option against the current unanswered chapter
before grading or generating anything. Simulation messages can omit the number
when `chosen_path` and `choice_text` match a current option. An unnumbered
message cannot distinguish identical options on different chapters.

Confirming a different adventure keeps the previous save available until the
new row commits. PostgreSQL creates the row and retires earlier incomplete
rows for the same user in one transaction. This includes anonymous users with
a Supabase user ID. A guest without a user ID retires no other saves. Choosing
**Start Fresh** on the landing page still explicitly abandons the selected save.
A failed lookup stops the start so the player can check again.

The server reserves an ID and a story plan for the first `start` on a socket.
After three unsuccessful attempts it sends `save_failed` with
`retryable: true` and `retry_action: "start"`. **Try Again** resends the start
on that socket. A lost acknowledgement can leave a committed row, so a retry
checks the saved ID, owner and contents before accepting it. Only a confirmed
save allows Chapter 1 to begin. If the connection closes during recovery, the
reader offers **Return home** to check saved progress.

Generation errors also direct the player home. A saved start with no chapters
can resume at Chapter 1. Later save failures keep the current choices available.
At the ending, another Memory Lane click retries only the summary save.

The [lifecycle model](formal/AdventureLifecycle.tla) checks three chapters,
one previous save, three attempts per message, retries on one socket and one
background recap task. TLC checks whether a retry and successful recovery are
possible. The player may leave or the service may stay unavailable. The
verification script checks the clean model and prints the counterexample for
each of the [bug replays](formal/replays). Playwright exercises the reader
controls and WebSocket messages. PGlite exercises the database transaction.

## Repository Layout

- `app/`
  - FastAPI app, routers, data loaders, services, templates, and frontend
    assets.
- `app/data/`
  - Story YAML files and lesson CSV files.
- `app/services/llm/`
  - Prompt construction, provider integrations, and model routing.
- `app/services/websocket/`
  - Choice processing, content generation, streaming, image orchestration, and
    summary reveal.
- `app/services/summary/`
  - Summary DTOs, chapter/question/stat processors, and the summary service.
- `app/static/summary-chapter/`
  - Served summary front-end bundle plus runtime patches.
- `tests/`
  - pytest coverage, simulation tooling, Playwright coverage, and state
    fixtures.
- `supabase/migrations/`
  - Schema changes for adventures, telemetry, auth ownership, and feedback.
- `supabase/functions/feedback-notify/`
  - Optional email notification function for feedback submissions.
- `tools/`
  - Guardrail checks, complexity analysis, image optimization, and summary
    bundle tooling.

## Deployment and Security

Production deploys flow from GitHub to Railway. The `Procfile` runs:

```bash
uvicorn app.main:app --host 0.0.0.0 --port $PORT --proxy-headers
```

Deployment security policy lives in `docs/security/deployment-model.md`.
Repository guardrails are enforced by
`.github/workflows/deployment-security-guardrails.yml`, which runs
`bash tools/check_deployment_security.sh` on pull requests and on pushes to
`main` and `master`.

If you are working on simulation tooling, the detailed command reference lives
in `tests/simulations/README.md`.
