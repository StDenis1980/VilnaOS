<!-- SPDX-License-Identifier: GPL-3.0-or-later -->

# Contributing to Vilna

**English** · [Українська](CONTRIBUTING.uk.md)

## Before you start

The project is not accepting outside code contributions yet: a contributor licence agreement (CLA) has to be in place first ([LICENSING.md](LICENSING.md)). Bug reports and ideas are welcome as [issues](https://github.com/StDenis1980/VilnaOS/issues). This guide explains how to build your own copy, run the tests and prepare a change for review once outside code is accepted.

Report vulnerabilities privately, as described in [SECURITY.md](SECURITY.md), not in a public issue.

## Get the code and check your environment

Clone the repository. This command needs network access.

```sh
git clone https://github.com/StDenis1980/VilnaOS.git
cd VilnaOS
```

Every following command block starts in the root of the repository. You need Linux, Git, Python 3.11 or newer and uv. Check which programs are installed:

```sh
python3 tools/contributor_check.py --enable
```

The check is off by default; `--enable` or `VILNA_CONTRIBUTOR_CHECK=1` turns it on. It only looks for programs and asks them for their versions. It installs nothing. By default Git, Python and uv are required, and missing programs for other components are warnings. To require the programs of a component, choose a profile:

```sh
python3 tools/contributor_check.py --enable --profile rust
python3 tools/contributor_check.py --enable --profile shell
python3 tools/contributor_check.py --enable --profile flatpak
```

Exit code 0 means that everything required is usable, 1 means that a program is missing or unusable, and 2 means a wrong call or a switched-off check. For example, the Flatpak profile returns 1 if `flatpak-builder` is not installed; you need it only to build the Flatpak yourself.

On Aeon Desktop the system is immutable; work inside a Distrobox container as described in [Getting started](docs/getting-started.md). The same guide explains how to set up the optional GTK window, which needs PyGObject, GTK 4 and libadwaita.

## Build

Vilna is a monorepo; each component has its own folder ([README.md](README.md)). For Gloxi, uv builds the package and installs it together with its dependencies and development tools into `gloxi/.venv`. The first run downloads packages from the network. With `--locked`, the command fails instead of changing the lock file.

```sh
(
  cd gloxi
  uv sync --locked
  uv run gloxi --help
)
```

Other Python components (`sandro/`, `privacy-gateway/`, `mcp/files/` and others with a `pyproject.toml`) are prepared in the same way in their own folder. To run Gloxi with a local model, follow [Getting started](docs/getting-started.md); no model is needed for the tests below.

For the Rust part of Sandro, CI uses the current stable Rust toolchain with rustfmt and Clippy:

```sh
(
  cd sandro/rs
  cargo build --locked
)
```

The Gloxi Flatpak is built by [the Flatpak workflow](.github/workflows/flatpak.yml), RPM packages are described in [obs/README.md](obs/README.md), and the system image in [image/README.md](image/README.md). You do not need to build them for most changes.

## Run the tests

The tests need no real model. Start with the test file related to your change:

```sh
(
  cd gloxi
  uv run pytest tests/test_i18n.py
)
```

Then run all tests of the component you changed. Without a file argument, `uv run pytest` runs every test of the component in the current folder. For example, the privacy gateway:

```sh
(
  cd privacy-gateway
  uv sync --locked
  uv run pytest
)
```

The full Gloxi test suite takes a long time; CI runs it in parallel (see [the CI workflow](.github/workflows/ci.yml)).

Rust, the GNOME Shell extension and repository tools:

```sh
(
  cd sandro/rs
  cargo test --locked
)
(
  cd shell-extension
  node --test tests/*.test.js
)
python3 tools/test_contributor_check.py
```

The GNOME Shell extension also has tests in a headless GNOME Shell; see [shell-extension/README.md](shell-extension/README.md). CI runs the tests of Python components on Python 3.11 and 3.13 in jobs with a version matrix. The complete list of checks is in [.github/workflows/ci.yml](.github/workflows/ci.yml).

Add or update tests for every behaviour change. Use invented test data, for example addresses at `example.com`, and never personal data, passwords or keys.

## Style

Python code is checked and formatted with Ruff. The main settings are a line length of 100 characters and Python 3.11 as the target (`[tool.ruff]` in each component's `pyproject.toml`).

```sh
(
  cd gloxi
  uv run ruff check .
  uv run ruff format --check .
)
(
  cd sandro/rs
  cargo fmt --check
  cargo clippy --locked --all-targets -- -D warnings
)
```

Write Gloxi interface strings in English inside `_("...")` or `N_("...")` and translate them with gettext ([ADR 0009](docs/adr/0009-languages.md)). Keep placeholders such as `{host}` unchanged in translations. After changing interface strings, update and compile the catalogues as described in [gloxi/README.md](gloxi/README.md), commit the compiled files, and check the result:

```sh
(
  cd gloxi
  python3 tools/i18n.py check
)
```

Call the security layer Sandro in all texts. Most project documents are currently in Ukrainian; when you change a document that exists in several languages, update the other languages too.

## Repository checks

Before submitting, run the repository checks. Several of them read tracked files, so add new files to Git with `git add` first:

```sh
git diff --check
python3 tools/check_spdx.py
python3 tools/check_reuse.py
python3 tools/check_licence_mix.py
python3 tools/check_secrets.py
python3 tools/check_personal_data.py
python3 tools/check_md_links.py
python3 tools/check_readmes.py
python3 tools/check_old_name.py
python3 tools/check_po_format.py
python3 tools/check_ci_coverage.py
python3 tools/check_deps.py
```

Every new test and every new `tools/check_*.py` script must run in CI; `tools/check_ci_coverage.py` reports missing entries.

## Review

1. Find or open an issue in this repository for the change ([docs/tracker.md](docs/tracker.md)).
2. Open a pull request against `main` and fill in [the pull request template](.github/pull_request_template.md): what changed, what you checked and what you did not check.
3. Add a separate line to the description that names the issue, for example `Task: #123` or `Задача: #123`. `Closes`, `Fixes`, `Resolves` and `Refs` also work. The `pr-task` check fails without such a line.
4. Wait for CI and fix failures.
5. Every new pull request goes through code review before merging. Respond to the review comments and update the pull request.

## Licences

The authoritative description is [LICENSING.md](LICENSING.md).

- **GPL-3.0-or-later** by default: the operating system and its image, Gloxi, Sandro and the documentation.
- **Apache-2.0** for shared components: `privacy-gateway/`, `mcp/` and `sdk/`. The `LICENSE` file in that folder applies.
- Some graphics and the sound themes are under **CC-BY-SA-4.0**; the city name data from GeoNames is under **CC-BY-4.0**. Data under non-commercial (NC) licences is not used.

Start every code file with the SPDX identifier of its folder, for example:

```text
SPDX-License-Identifier: GPL-3.0-or-later
```

Put it in a comment that fits the file format. Use `Apache-2.0` in the shared components. Files that cannot carry a comment, such as images and JSON, need a neighbouring `.license` file or another record described by `tools/check_reuse.py`.

A CLA will be introduced before outside contributions are accepted, to keep the option of changing the licence of individual components. The text of the CLA is still being prepared.

## Code written with AI

The rules for code and other contributions written with the help of AI are a decision of the maintainer that **has not been made yet**. This guide neither permits nor forbids such contributions and sets no disclosure requirements for them.
