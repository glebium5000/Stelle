# Documentation

This page lists every document in the repository and what it covers. Start with the [README](../README.md) to install Stelle and use it.

## Using Stelle

- [README](../README.md): what Stelle is, how to install it, getting started, notebooks, Claude Code, commands and development.
- [CHANGELOG](../CHANGELOG.md): what changed in each release.
- [Demo workspace](../examples/demo/README.md): a workspace with one source and one notebook to try.

## Architecture

- [Core](architecture/core.md): the workspace, settings, errors, actions, the dispatcher, approvals, the audit log and secrets.
- [Data engine](architecture/data-engine.md): sources, the read-only query path, results, history, profiles, explain and paths.
- [API engine](architecture/api-engine.md): collection files, variables, sending, history and what MCP clients get back.
- [Notebooks](architecture/notebooks.md): the file format, how cells depend on each other, SQL and Python execution, and outputs.
- [Chart templates](architecture/chart-templates.md): the template file, matching templates to columns, applying, saving your own, and how to add one.
- [Security](architecture/security.md): what approvals, the local server and secret host binding protect against, and what they don't.

## Design and plans

- [Core spec](spec-core.md): the shared core, server and web app that every tool uses.
- [Data workbench brief, stage 1](brief-data-stage1.md): what stage 1 delivers and when it's done.
- [API client brief, stage 1](brief-api-stage1.md): what API client stage 1 delivers and when it's done.
- [Roadmap](roadmap.md): tasks and their status.
- [Decisions](decisions.md): decisions made along the way, newest first.
- [Design](design.md): the look of the web UI and its tokens.
- [Voice](voice.md): how to write anything people read in this repository.
- [Licence exceptions](licence-exceptions.md): dependencies the licence check lets through, and why.

## Releases

- [v0.1.0 checklist](release/v0.1.0-checklist.md): each stage 1 done criterion, how it was checked and the result.
- [v0.1.0 security review](release/v0.1.0-security.md): what the review found, what was fixed and what was accepted.
- [v0.1.0 demo](release/v0.1.0-demo.md): the demo video, its captions and how to record it again.

## Task briefs

Each task's GitHub issue, saved as it was given:

- [STL-01](handoffs/STL-01.md): repository scaffold, tooling and CI
- [STL-02](handoffs/STL-02.md): core: workspace, actions, approvals, audit log and secrets
- [STL-03](handoffs/STL-03.md): server, CLI and MCP bridge
- [STL-04](handoffs/STL-04.md): data engine: sources, read-only queries, paging and history
- [STL-05](handoffs/STL-05.md): profiling, explain and schema
- [STL-06](handoffs/STL-06.md): design system, app shell and Data view
- [STL-07](handoffs/STL-07.md): notebooks and charts
- [STL-08](handoffs/STL-08.md): profile, explain, approvals and audit in the UI
- [STL-09](handoffs/STL-09.md): hardening and the v0.1.0 release
- [STL-10](handoffs/STL-10.md): API client engine
- [STL-15](handoffs/STL-15.md): chart templates and gallery
