.PHONY: test lint docs docs-test serve-docs clean

test:
	./venv/bin/pytest

lint:
	./venv/bin/mypy --strict src
	MYPYPATH=src ./venv/bin/mypy --strict examples

docs:
	./venv/bin/mkdocs build --strict

docs-test:
	./venv/bin/pytest tests/test_docs.py -o addopts=""

serve-docs:
	./venv/bin/mkdocs serve

clean:
	rm -rf htmlcov .coverage .pytest_cache .mypy_cache site dist build *.egg-info
