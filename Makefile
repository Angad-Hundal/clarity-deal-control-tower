# Prefer a 3.11+ interpreter. /usr/bin/python3 on macOS is often 3.9.
PYTHON_BOOTSTRAP := $(shell for c in python3.14 python3.13 python3.12 python3.11 python3; do \
	if command -v $$c >/dev/null 2>&1 && $$c -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)'; then \
		command -v $$c; \
		break; \
	fi; \
done)

PYTHON := .venv/bin/python
AS_OF_DATE ?= 2026-12-01

.PHONY: setup reset seed extract run-agent app eval eval-live test lint

setup:
	@test -n "$(PYTHON_BOOTSTRAP)" || (echo "Python 3.11+ is required" && exit 1)
	$(PYTHON_BOOTSTRAP) -m venv .venv
	$(PYTHON) -m pip install --upgrade pip
	$(PYTHON) -m pip install -r requirements.txt

reset:
	$(PYTHON) -c "from db.connection import init_db; init_db(reset=True)"

seed: reset
	$(PYTHON) -m datagen.generate --seed 42 --as-of 2026-12-01

extract:
	$(PYTHON) -m agent.extract
	$(PYTHON) -m agent.classify

run-agent:
	$(PYTHON) -m agent.pipeline --as-of $(AS_OF_DATE)

app:
	$(PYTHON) -m streamlit run app.py

eval:
	$(PYTHON) -m evals.run_evals

eval-live:
	$(PYTHON) -m evals.run_evals --mode live

test:
	$(PYTHON) -m pytest

lint:
	$(PYTHON) -m ruff check agent db datagen tests
