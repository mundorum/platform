# agents/ — LLM Agents in the Mundorum platform

| Path | What |
|---|---|
| `app/` | **git submodule**: the LLM Agents app (FastAPI + Vue page), an independent project that also deploys alone as a HuggingFace Space. Read `app/CLAUDE.md` before changing it. |
| `server/agents_app/` | Django app (label `agents`) mounted at `/agents/`: passes requests to the agents container (`views.py`), and stores the app's configurations (`models.py` `AgentConfig`, API in `configs.py` at `/agents/api/configs/`, tests in `test_configs.py`). |
| `index.md` | Its page on the public docs site. |

How it fits: `docs/architecture.md`, section *LLM Agents*.

Rules:

- **Changes to the app go to its own repository.** Edit in `app/`, commit
  there and push to both its remotes (HuggingFace and the GitHub mirror,
  `mundorum/llm-agents`), then commit the moved submodule pointer here. A
  platform commit must never pin a submodule commit that isn't pushed.
- **The app must keep running standalone.** Platform behaviour is switched on
  only by the container's environment (`MUNDORUM_PLATFORM`, `AGENTS_API_KEY`,
  `OLLAMA_BASE_URL`, `WITH_OLLAMA` build argument), set in the root
  `docker-compose.yml`.
- **Public vs signed-in paths** are listed in `server/agents_app/views.py`
  (`PUBLIC_PATHS`, `API_PATHS`). A new API endpoint in the app is 404 here
  until it is added to `API_PATHS`; never make an endpoint that calls a model
  or returns data public.
- **The configuration API is a contract with the app's page**
  (`app/static/js/platformstore.js`, which documents it). Change both
  together, and keep `PUT`'s revision check: without it a save from a stale
  browser copy would overwrite someone's newer work silently.
- The `agents` image builds from `app/` (its own `Dockerfile` and
  `.dockerignore`), the one exception to "every image builds from the
  repository root".
