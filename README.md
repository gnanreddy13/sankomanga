# sankomanga

[![Tests](https://github.com/gnanreddy13/sankomanga/actions/workflows/test.yml/badge.svg)](https://github.com/gnanreddy13/sankomanga/actions/workflows/test.yml)

A minimal site for looking up Japanese manga: search a title, browse the
results, see the key facts. サンコー (sankō) means "reference".

**Live site:** https://sankomanga.up.railway.app

![The sankomanga home page: the name in the middle of a black page, with popular manga covers floating around it](docs/screenshot.jpg)

Python ([FastAPI](https://fastapi.tiangolo.com)) and plain HTML, CSS and
JavaScript, in a single program.

## Run

Needs [Python](https://www.python.org/downloads/) 3.12+.

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python main.py
```

Open <http://localhost:8080>. Restart after changing anything in `web/`.

## Test

```bash
.venv/bin/pytest
```

## Docs

- [Design](docs/design.md): how it looks and why
- [API](docs/api-contract.md): endpoints and responses
- [Deploying](docs/deploying.md): hosting, settings and AniList's terms

Data from [AniList](https://anilist.co). Not affiliated with AniList.
