<!-- Copyright (c) 2026 Advanced Micro Devices, Inc. -->

# Install AMD Node Scraper

AMD Node Scraper is published on [PyPI](https://pypi.org/project/amd-node-scraper/) as **amd-node-scraper**. Install it with Python 3.10 or newer:

```sh
pip install amd-node-scraper
```

With [uv](https://docs.astral.sh/uv/):

```sh
uv venv
source .venv/bin/activate
uv pip install amd-node-scraper
```

Use a virtual environment if you prefer. After installation, confirm the CLI is available:

```sh
node-scraper --help
```

To work from a clone of the repository, see [Build from source](build.md). The [command line](../cli.md) guide shows how to run plugins.
