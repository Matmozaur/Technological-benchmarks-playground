# Website of the published agentic_dev runs. See README.md.
PY ?= python3
PORT ?= 8000

.PHONY: help add build serve deploy test

help:
	@echo "make add RUN=<run_id>   publish a finalized run (copies it into published/)"
	@echo "make build              published/ -> _site/"
	@echo "make serve              build and preview on http://localhost:$(PORT)"
	@echo "make deploy             publish the site from main (commit and push first)"
	@echo "make test               unit tests"

add:
	$(PY) build.py add $(RUN)

build:
	$(PY) build.py build

serve: build
	$(PY) -m http.server $(PORT) --bind 127.0.0.1 --directory _site

deploy: test
	$(PY) build.py deploy

test:
	$(PY) -m unittest test_build -v
