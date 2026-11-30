.PHONY: install lint test check build run dry-run shell local-run local-dry-run golden tailor-demo

IMAGE ?= jobhunt:latest

install:
	pip install -e ".[dev]"

lint:
	ruff check src tests reference scripts

test:
	pytest -q

check: lint test

# Docker: config/ read-only, data/ read-write, .env and ~/.aws mounted only when present (never baked in).
# --user keeps files in data/ owned by you on a Linux host.
DOCKER_RUN = docker run --rm \
	--user "$$(id -u):$$(id -g)" \
	-v "$(CURDIR)/config:/app/config:ro" \
	-v "$(CURDIR)/data:/app/data" \
	$(if $(wildcard .env),-v "$(CURDIR)/.env:/app/.env:ro") \
	$(if $(wildcard $(HOME)/.aws),-v "$(HOME)/.aws:/home/app/.aws:ro")

build:
	docker build -t $(IMAGE) .

# Full pipeline (stages from profile.yaml pipeline.stages). dry-run: fake LLM, no email.
run:
	mkdir -p data
	$(DOCKER_RUN) $(IMAGE) run

dry-run:
	mkdir -p data
	$(DOCKER_RUN) $(IMAGE) run --dry-run

# Any other command in the container, e.g. `make shell` then `jobhunt list --min-score 70`.
shell:
	mkdir -p data
	$(DOCKER_RUN) -it --entrypoint bash $(IMAGE)

# The same pipeline from your local virtualenv (`make install` first).
local-run:
	jobhunt run

local-dry-run:
	jobhunt run --dry-run

# Regenerate golden outputs after an INTENDED change, then review the diff like code.
golden:
	UPDATE_GOLDEN=1 pytest -q tests/test_golden.py
	-git diff --stat tests/golden

tailor-demo:
	python reference/tailor.py reference/jds/dl_remote_mle.json out/dl
