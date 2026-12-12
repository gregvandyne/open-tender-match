# Contributing

Thanks for helping. Issues and pull requests are welcome.

## Setup

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e ".[ai,mcp,dev]"
pytest
```

## Good first contributions

- **Requirement rules** (`src/tendermatch/requirements.py`): add a `Rule` with
  patterns in the languages buyers use, and a test in `tests/test_core.py`.
- **Sources** (`src/tendermatch/sources/`): a module that yields `Notice`
  objects. Use the portal's official API or open data where it exists,
  respect its terms and rate limits, and add a fixture-based test. Tests must
  not call the network.
- **Profiles** (`src/tendermatch/profiles/`): example profiles for other
  health tech segments.

## Guidelines

- Keep the core dependency-light. Optional features go behind an extra in
  `pyproject.toml`.
- Matching must stay explainable: every score component should show up in
  `Match.reasons`.
- Don't commit credentials, real customer data or copied tender documents.
  Use synthetic fixtures.
- By contributing you agree your contribution is licensed under Apache-2.0.
