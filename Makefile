.PHONY: install lint test check run dry-run golden tailor-demo

install:
	pip install -e ".[dev]"

lint:
	ruff check src tests reference scripts

test:
	pytest -q

check: lint test

# Full pipeline (stages from profile.yaml pipeline.stages). dry-run: fake LLM, no email.
run:
	jobhunt run

dry-run:
	jobhunt run --dry-run

# Regenerate golden outputs after an INTENDED change, then review the diff like code.
golden:
	UPDATE_GOLDEN=1 pytest -q tests/test_golden.py
	-git diff --stat tests/golden

tailor-demo:
	python reference/tailor.py reference/jds/dl_remote_mle.json out/dl
