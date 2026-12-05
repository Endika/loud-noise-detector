UV ?= uv
RUN := $(UV) run --locked

.PHONY: install
install:
	$(UV) sync --locked

.PHONY: lint
lint:
	$(RUN) ruff check .

.PHONY: format
format:
	$(RUN) ruff check --fix .
	$(RUN) ruff format .

.PHONY: format-check
format-check:
	$(RUN) ruff format --check .

.PHONY: types
types:
	$(RUN) mypy

.PHONY: test
test:
	$(RUN) pytest -q

.PHONY: test-cov
test-cov:
	$(RUN) pytest --cov --cov-report=term-missing
	rm -rf dist
	uv build
	uvx twine check dist/*

.PHONY: mutation
# MUTANTS narrows the run to some mutmut name globs; the mutants left out are "not checked".
# A timeout counts as caught, as in mutmut's own score.
mutation:
	$(RUN) mutmut run $(MUTANTS)
	test -z "$$($(RUN) mutmut results | grep -v -e ': not checked$$' -e ': timeout$$')"

.PHONY: check
check: lint format-check types test

.PHONY: clean
clean:
	rm -rf build/ dist/ *.egg-info/ .pytest_cache/ .mypy_cache/ mutants/
	find . -name __pycache__ -type d | xargs rm -rf
	find . -name "*.pyc" -delete
	find . -name "*.pyo" -delete
	find . -name "*.pyd" -delete

.PHONY: run
run:
	@echo "Running noise detector..."
	$(RUN) python -m loud_noise_detector.main

.PHONY: help
help:
	@echo "Available commands:"
	@echo "  make install       - Install all dependencies from the lockfile"
	@echo "  make lint          - Run ruff checks"
	@echo "  make format        - Fix lint issues and format code"
	@echo "  make format-check  - Verify code is properly formatted"
	@echo "  make types         - Run mypy"
	@echo "  make test          - Run tests"
	@echo "  make test-cov      - Run tests with the CI coverage gate"
	@echo "  make mutation      - Run mutation tests; fail on survivors"
	@echo "  make check         - lint, format-check, types and test"
	@echo "  make clean         - Remove temporary files"
	@echo "  make run           - Run the application"
