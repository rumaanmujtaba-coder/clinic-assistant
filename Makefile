# Developer shortcuts. Everything runs offline from the uv-locked environment.
.PHONY: test safety lint eval eval-dev datasets-check

test:
	uv run pytest

safety:
	uv run pytest -m safety

lint:
	uv run pre-commit run --all-files

datasets-check:
	uv run python -m datasets.tools check

# Acceptance run on the frozen test splits (ADR 0012). Writes eval/results/<date>/report.{json,md}.
eval:
	uv run python -m eval.run

# Iteration run on dev splits (never tune on test: CLAUDE.md rule 8).
eval-dev:
	uv run python -m eval.run --split dev
