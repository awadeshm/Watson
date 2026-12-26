# Watson

Awadesh's work assistant, shared with a few people. It collects tasks from
GitHub and GitLab repos, Google Sheets, meeting notes, email and WhatsApp into
one SQLite database, holds project docs, and serves both through a board web
app (`watson.awade.sh`) and an MCP connector for claude.ai. It runs on the Mac
Mini.

## Quick start

```sh
python3.13 -m venv .venv
.venv/bin/pip install -e ".[dev]"
.venv/bin/pytest -q                      # tests
.venv/bin/watson --help                  # admin CLI
.venv/bin/uvicorn watson.service:app --port 8766   # the service, by hand
```

On the Mac Mini it runs under launchd: see [docs/operations.md](docs/operations.md).

## More

- Documentation: [docs/README.md](docs/README.md)
- Tasks: [TASKS.md](TASKS.md)
- Shared Claude Code skills (`watson-tasks`, `watson-docs`): [skills/README.md](skills/README.md)
