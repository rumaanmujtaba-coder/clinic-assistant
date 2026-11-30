# AI Clinic Assistant

An on-premises AI assistant for an outpatient clinic, running on one shared NVIDIA DGX Spark.
No PHI leaves the premises, and the system uses open-weight models only.

- **Rules:** [CLAUDE.md](CLAUDE.md). Read it before changing anything.
- **Progress:** [PROGRESS.md](PROGRESS.md)
- **Decisions:** [docs/adr/](docs/adr/)

```bash
uv sync
uv run pytest
uv run pre-commit install
uv run pre-commit run --all-files
```
