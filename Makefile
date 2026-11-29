.PHONY: install lint test check golden tailor-demo

install:
	pip install -e ".[dev]"

lint:
	ruff check src tests reference

test:
	pytest -q

check: lint test

# Regenerate golden outputs after an INTENDED change, then review the diff like code.
golden:
	UPDATE_GOLDEN=1 pytest -q tests/test_golden.py
	-git diff --stat tests/golden

tailor-demo:
	python reference/tailor.py reference/jds/dl_remote_mle.json out/dl
