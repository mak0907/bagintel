# Releasing to PyPI

Steps for the maintainer. Everything up to "Upload" is local and can be repeated; an
upload is permanent (a version number can never be reused on PyPI, even after deleting).

## 1. Before the first release (once)

1. Repository: <https://github.com/mak0907/bagintel>. Its URL is set in
   `pyproject.toml` (`[project.urls]`) and the README uses full links, because PyPI
   shows the README where relative links break.
2. Create accounts on <https://test.pypi.org> and <https://pypi.org>, turn on two-factor
   authentication, and create an API token on each (Account settings -> API tokens).
   Keep the tokens in a password manager; never commit them.

## 2. Every release

1. Set the version in `pyproject.toml` and in `src/bagintel/__init__.py`
   (`__version__`), and move the `CHANGELOG.md` entry from "unreleased" to the date.
2. Check and build:

   ```bash
   pip install -e ".[gui,dev,release]"
   python -m pytest
   ruff check src tests scripts
   git diff --stat v<previous> -- tests/golden/   # API/JSON changes: listed in CHANGELOG?
   rm -rf dist && python -m build          # dist/bagintel-X.Y.Z.tar.gz and .whl
   twine check --strict dist/*
   ```

3. Optional but recommended: install the wheel into a fresh environment and run the
   tests against it (the wheel, not the source folder):

   ```bash
   python -m venv /tmp/bi && /tmp/bi/bin/pip install "dist/bagintel-X.Y.Z-py3-none-any.whl[gui,dev]"
   /tmp/bi/bin/python -m pytest
   ```

## 3. Upload

1. Test server first:

   ```bash
   twine upload --repository testpypi dist/*      # user: __token__, password: the token
   python -m venv /tmp/t && /tmp/t/bin/pip install \
       --index-url https://test.pypi.org/simple/ \
       --extra-index-url https://pypi.org/simple/ "bagintel[all]"
   /tmp/t/bin/bagintel --version
   ```

   (`--extra-index-url` lets the dependencies come from the real PyPI.)
2. Real release: `twine upload dist/*`, then check <https://pypi.org/project/bagintel/>
   and `pip install bagintel` in a fresh environment.
3. Tag the release in git: `git tag v0.1.0 && git push --tags`.

## bagintel-mcp

`mcp/` is a separate package, released after bagintel when needed:

1. If bagintel's minor version changed, update `bagintel>=0.X,<0.Y` in
   `mcp/pyproject.toml` and run its tests against the new bagintel.
2. Set the version in `mcp/pyproject.toml` and `mcp/src/bagintel_mcp/__init__.py`,
   date `mcp/CHANGELOG.md`, then build and upload from `mcp/` as above.
3. Tag it `mcp-vX.Y.Z` (bagintel's own tags are `vX.Y.Z`).

## Later: publishing without a token

PyPI "Trusted Publishing" lets a GitHub Actions workflow upload a release without a
stored token. Set it up on the PyPI project page (Publishing -> Add a trusted publisher)
once the project exists.
