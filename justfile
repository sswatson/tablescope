set shell := ["bash", "-cu"]

default:
    just --list

clean-dist:
    mkdir -p dist
    find dist -maxdepth 1 -type f -name 'tablescope-*' -delete

frontend-install:
    npm install

frontend-build: frontend-install
    npm run build

install: frontend-build
    uv tool install . --reinstall

sync:
    uv sync

test:
    uv run pytest

build: clean-dist
    uv build --no-sources

check-release: frontend-build build
    uvx twine check dist/tablescope-*

publish: frontend-build build
    uvx --from twine twine upload dist/tablescope-* --verbose
