PYTHON ?= python3.12
BIN := .venv/bin

.PHONY: install data db up down test lint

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

down:
	docker compose down

test: install
	$(BIN)/pytest -q

lint: install
	$(BIN)/ruff check .
	$(BIN)/ruff format --check .
