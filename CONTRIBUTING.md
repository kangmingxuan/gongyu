# Contributing to Gongyu

## Set Up Your Checkout

Install [uv](https://docs.astral.sh/uv/) and use Python 3.11 or later. From the repository root, create a virtual environment and install Gongyu in editable mode.

```sh
uv venv
uv pip install -e .
```

Activate the environment before running the required checks. See [AGENTS.md](AGENTS.md) for the checks and repository rules.

## Submit a Change

1. Create a focused branch named `<type>/<short-topic>`, such as `docs/update-walkthrough`.
2. Use [Conventional Commits](https://www.conventionalcommits.org/) for commit subjects. Keep each subject short and describe the change in the imperative mood.
3. Use **Summary**, **Validation**, and **Notes** in the pull request body. Describe what changed in **Summary**. Record checks and their results in **Validation**. Put compatibility, migration, and follow-up details in **Notes** when they apply.

## File an Issue

Use [GitHub Issues](https://github.com/kangmingxuan/gongyu/issues) for bug reports and feature requests. For a bug, include your Gongyu version, operating system, and steps to reproduce it. Remove private data from any output you share.
