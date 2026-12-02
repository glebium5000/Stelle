# Decisions

Newest first. Each entry names the task it came from.

## Planning, 2 Dec 2026

- One public monorepo, MIT licence, one Python package `stelle` with extras per tool.
- Python core with FastAPI, Typer and the official MCP SDK v2; React web UI; runs as a local app in the browser; single user.
- Approvals happen in Stelle's own UI and CLI, never inside an MCP call.
- Permissive licences only. PyMuPDF, Ghostscript, psycopg, mysqlclient, pingouin and python-igraph are excluded.
- CI is lean because minutes are shared with other projects: one Linux job on pull requests and pushes to `main`; end-to-end and cross-platform checks only on manual runs and release tags.
- Reduced scope after library research: PDF/A preparation and validation, not full conversion; redaction by rasterising first; no Postman script conversion; SQL cells reactive in v1, Python cells on request.
