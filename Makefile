PYTHON ?= python3.12
BIN := .venv/bin

.PHONY: install data db up worker down test lint eval-extraction

install: .venv/installed

.venv/installed: pyproject.toml
	$(PYTHON) -m venv .venv
	$(BIN)/pip install -q -e ".[dev]"
	touch $@

data: install
	$(BIN)/datagen --out data

db:
	docker compose up --detach --wait db

up:
	@test -f data/generated/erp.json || { echo "No data yet. Run 'make data' first."; exit 1; }
	docker compose up --build --detach --wait

# Settings may come from .env; see .env.example.
worker: install
	set -a; [ ! -f .env ] || . ./.env; $(BIN)/desk migrate && exec $(BIN)/desk worker

down:
	docker compose down

test: install
	$(BIN)/pytest -q

lint: install
	$(BIN)/ruff check .
	$(BIN)/ruff format --check .

# Takes about half an hour with the default local model. It can be stopped and continued.
eval-extraction: install
	set -a; [ ! -f .env ] || . ./.env; exec $(BIN)/python -m evaluation.extraction
