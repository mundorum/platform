# Platform Architecture

The Mundorum platform hosts several subprojects. The ones that need a backend
share **one Django server, one PostgreSQL database and one sign-in**. Each
still keeps its own code in its own folder.

```
https://<domain>/
├── /            portal: choose a subproject        server/portal/
├── /noid/       noid scene editor + /noid/api/      noid/authoring/
├── /vp/         VP Studio + /vp/api/                vp/server/, vp/web/
├── /agents/     LLM Agents (proxied to its container) agents/server/ → agents/app/
├── /auth/       shared Google sign-in               server/accounts/
├── /admin/      Django admin
└── /static/     shared static files (whitenoise)    server/static/
```

`gno/` is a standalone client-side app and doesn't use the server.

## Repository layout

```
platform/
├── server/                 shared Django project: the one gunicorn runs
│   ├── config/             settings, root urls.py, wsgi
│   ├── accounts/           Google sign-in, Profile, PreAuthorization
│   ├── portal/             "/" page
│   ├── llm/                LLM gateway (see llm-gateway.md)
│   ├── static/common/      tokens.css, auth.js (shared by portal and vp)
│   └── Dockerfile
├── noid/
│   ├── authoring/          noid's Django apps: scenes, editor, libraries, resources, folders
│   ├── processing/         noid's FastAPI execution server (own container)
│   ├── runner/             noid_runner, shared by both noid servers
│   └── docs/
├── vp/
│   ├── server/vp_studio/   VP Studio Django app (label "vp")
│   ├── web/                VP Studio frontend
│   └── docs/
├── agents/
│   ├── server/agents_app/  /agents/ proxy Django app (label "agents")
│   └── app/                git submodule: the LLM Agents app (FastAPI), own container
├── secrets/                LLM provider key files (gitignored)
├── docker-compose.yml      db + server + noid-processing
└── docs/                   this documentation (platform level)
```

### How subproject apps join the server

`server/config/settings.py` puts `noid/authoring/` and `vp/server/` on
`sys.path`, then lists their apps in `INSTALLED_APPS` under their plain
names. noid's apps kept their original names and labels when the server
became shared, so their tables and migration history are unchanged.

Each subproject also owns its URL tree:

| Mount | Module |
|-------|--------|
| `/noid/` | `noid/authoring/noid_urls.py` |
| `/vp/` | `vp/server/vp_studio/urls.py` |
| `/agents/` | `agents/server/agents_app/urls.py` |

`/api/` is a temporary alias of `/noid/api/`, kept for one release so editor
tabs opened before the move keep working.

## Shared database

One PostgreSQL database. Django prefixes every table with its app label, so
subprojects never collide: `scenes_*`, `resources_*`, `folders_*`, `accounts_*`, `vp_*`,
`llm_*`, `agents_*`.

## Shared sign-in

- Google Identity Services in redirect mode. Every app uses the same callback,
  `/auth/google/callback/`, and adds `?next=noid`, `?next=vp` or nothing (the
  portal). The server resolves `next` through an allowlist
  (`AUTH_NEXT_PATHS`) and redirects to `/<app>/?auth_token=…`.
- The DRF token is stored in the browser's `localStorage` under
  `mundorum_token`. That storage belongs to the whole origin, so signing in
  once covers the portal, noid and vp.
- Access is by pre-authorization (`PreAuthorization`, managed in `/admin/`).
  Every signed-in user can use every subproject.

## Frontend stack

No build step. Each app is an HTML page that loads Vue 3 (where needed) from
a CDN. Fonts are Lora, Outfit and JetBrains Mono; icons are the Tabler
webfont. Colours come from the Marginalium-inspired token set in
`server/static/common/tokens.css`. noid's `editor.html` keeps its own inline
copy of the same palette.

## Containers

| Service | Image | Notes |
|---------|-------|-------|
| `db` | `postgres:16` | volume `mundorum_db` (external) |
| `server` | `server/Dockerfile` | gunicorn, sync workers (`WEB_CONCURRENCY`, default 4), `--timeout 3700` (see the Dockerfile for why) |
| `noid-processing` | `noid/processing/Dockerfile` | internal only, bearer-token protected |
| `agents` | `agents/app/Dockerfile` | LLM Agents (FastAPI), internal only, bearer-token protected; built with `WITH_OLLAMA=0` and `TORCH_VARIANT=cpu` (image ≈ 3 GB) |

Every image except `agents` is built from the repository root. The root
`.dockerignore` keeps secrets, `.env`, dev data and unrelated subprojects out
of the images. `agents` builds from `agents/app/` with that project's own
`Dockerfile` and `.dockerignore` (see *LLM Agents* below).

## LLM Agents

LLM Agents (the "Pub/Sub Multi-Agent System") composes pipelines of LLM,
NER, SQL and Prolog agents on a publish/subscribe bus. It is an independent
project that also deploys alone as a HuggingFace Space. The platform holds it
as a **git submodule** at `agents/app` (GitHub mirror of the Space's
repository) and runs it in its own container, as noid runs its processing
server.

```
browser ─▶ server /agents/<path> ──────────────▶ agents:7860/<path>
              page, static/, platform, health:   public, no key
              environment, status, execute,      DRF token required, then
              execute/agent, extract:            Authorization: Bearer AGENTS_API_KEY
browser ─▶ server /agents/api/configs/…          served here (database), not proxied
```

- **Sign-in.** The container runs with `MUNDORUM_PLATFORM=1`, so its page
  loads `/static/common/auth.js` and signs in like VP Studio (`next=agents`).
  The proxy (`agents/server/agents_app/views.py`) checks the token on the API
  paths; the container also refuses API calls without `AGENTS_API_KEY`.
- **Streaming.** Runs stream server-sent events; the proxy passes them through
  unbuffered (`StreamingHttpResponse`), and each run holds a gunicorn worker.
- **Models, as for noid.** Internal LLMs use one Ollama server,
  `AGENTS_OLLAMA_URL` (the one noid's LM components use, e.g. a GPU machine;
  default: the Docker host through `host.docker.internal`); NER models download into the
  `mundorum_agents_cache` volume, on CPU: the image installs PyTorch's
  CPU-only build (`TORCH_VARIANT=cpu`), without the ~4 GB of CUDA libraries
  the default build carries. External providers read the same
  `secrets/<provider>_api_key` files, through the app's own copy of the
  gateway (`agents/app/llm_gateway.py`): no usage log or per-user limit yet.
- **Storage.** *Save Config* and *Load Config* use the platform database:
  `agents/server/agents_app/configs.py` serves `/agents/api/configs/` (model
  `AgentConfig`, table `agents_agentconfig`: the app's configuration document
  as jsonb, plus owner, `is_public` and a `revision`). Sharing follows noid's
  scenes: private until the owner shares it; only the owner, or a manager for
  a shared one, may save, delete or share it; everyone else saves a copy of
  their own (a new version linked to it). A save names the revision it was
  based on; a stale one gets 409 and the page asks the user. The browser keeps
  its local storage as a working copy and sends pending saves later, so the
  app's own server stays stateless and unchanged on HuggingFace. The page
  learns the API's path from the container's `GET /agents/platform`
  (`configsApi`).
- **Its own docs** are in the submodule (`agents/app/CLAUDE.md`,
  `agents/app/docs/`). Change the app there, push it to both its remotes, then
  commit the new submodule commit here.

## Documentation

This site is built with Jekyll by GitHub Pages, straight from the `main`
branch (repository root), on every push. `_config.yml` configures it and
lists what stays out of it. It publishes `docs/` (platform), `gno/docs/`,
`noid/docs/` and `vp/docs/`, one page per subproject, and the gnō- editor
online at `gno/authoring/`.
