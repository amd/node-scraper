<!-- Copyright (c) 2026 Advanced Micro Devices, Inc. -->

# Build from source

AMD Node Scraper requires Python 3.10 or newer. After cloning the repository, run `dev-setup.sh` with `source`. The script uses [uv](https://docs.astral.sh/uv/) to create a Python 3.10+ virtual environment, perform an editable install, and configure pre-commit hooks.

```sh
source dev-setup.sh
```

Alternatively, follow these manual steps.

## Install uv

```sh
curl -LsSf https://astral.sh/uv/install.sh | sh
```

## Create a virtual environment (optional)

```sh
uv venv venv --python 3.10
source venv/bin/activate
```

On Debian or Ubuntu without uv, you can use `python3.10 -m venv venv` instead.

## Install from source

```sh
uv pip install -e . --group dev
```

This installs Node Scraper in editable mode with development dependencies. To verify, run `node-scraper --help`.

The equivalent using pip:

```sh
python3 -m pip install --editable .[dev] --upgrade
```

## Set up git hooks (optional)

```sh
pre-commit install
```

This sets up pre-commit hooks for code quality checks. On Debian or Ubuntu, you may need `sudo apt install pre-commit`.
