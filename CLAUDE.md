# CLAUDE.md

This file provides guidance for AI assistants working with the Claude Vault codebase.

## Project Overview

Claude Vault is a CLI tool that syncs Claude AI conversations (from Claude Web and Claude Code IDE) into formatted Markdown files for Obsidian and other note-taking apps. It provides a local-first, searchable knowledge base with AI-powered tagging via Ollama.

- **Language:** Python (>=3.9)
- **Version:** 0.4.2
- **License:** Dual (AGPL-3.0-or-later OR Commercial)
- **Entry point:** `claude_vault.cli:app` (Typer CLI)

## Repository Structure

```
claude_vault/          # Main source package
  cli.py               # CLI commands (init, sync, status, verify, search, retag, config)
  models.py            # Pydantic data models (Message, Conversation)
  config.py            # Configuration management (OllamaConfig, global config)
  parser.py            # Claude web export JSON parser
  code_parser.py       # Claude Code IDE JSONL parser
  sync.py              # Sync engine with content hash change detection
  tagging.py           # AI tag/summary generation via Ollama with keyword fallback
  state.py             # SQLite state management for sync tracking
  markdown.py          # Obsidian-compatible Markdown file generation
tests/                 # Test suite (pytest)
  test_cli.py          # CLI command tests using typer.testing.CliRunner
  test_cli_retag.py    # Retag command integration test
  test_tagging.py      # Tag generation tests with mocked Ollama
  test_parser.py       # Web export parser tests
  test_code_parser.py  # JSONL parser tests
.github/workflows/     # CI/CD
  ci.yml               # Lint + type check + test (Python 3.9/3.10/3.11)
  publish.yml          # PyPI publishing on release
  release-please.yml   # Automated release PR creation
```

## Build & Development Commands

```bash
# Install in editable mode with dev dependencies
pip install -e ".[dev]"

# Run tests
pytest

# Lint
ruff check .

# Auto-fix lint issues
ruff check --fix .

# Format code
ruff format .

# Check formatting without modifying
ruff format --check .

# Type check
mypy .

# Install pre-commit hooks
pre-commit install
```

## CI Pipeline

CI runs on push to `main` and on PRs targeting `main`. It runs across Python 3.9, 3.10, and 3.11. All three checks must pass:

1. `ruff check .` and `ruff format --check .`
2. `mypy .`
3. `pytest`

## Code Style & Conventions

### Formatting & Linting (Ruff)

- Line length: 88
- Quote style: double quotes
- Import sorting: isort-compatible, `claude_vault` as known first-party
- Enabled rule sets: E, W, F, I, B, C4, UP, N
- E501 (line-too-long) is ignored (handled by the formatter)

### Type Checking (Mypy)

- Target: Python 3.9
- `warn_return_any = true`
- `ignore_missing_imports = true`
- `disallow_untyped_defs = false` (not strict)
- Pytest internals are excluded via overrides

### Naming

- Modules: `snake_case` (e.g., `code_parser.py`)
- Classes: `PascalCase` (e.g., `OfflineTagGenerator`, `StateManager`)
- Functions/methods: `snake_case`, private prefixed with `_` (e.g., `_extract_tags`)
- Constants: `UPPER_SNAKE_CASE` (e.g., `APP_NAME`, `CONFIG_DIR`)

### Commit Messages

Follow Conventional Commits for release-please compatibility:

```
<type>(<optional scope>): <description>
```

Types: `feat`, `fix`, `docs`, `chore`, `test`, `ci`

Examples:
- `feat: add AI summarization to conversations`
- `fix: skip following imports for pytest in mypy config`
- `docs: fix markdown formatting in README`

## Architecture & Key Patterns

### Graceful Degradation

Every feature that depends on Ollama has a keyword-based fallback. If Ollama is unavailable or returns errors, the system continues with basic keyword extraction rather than failing. This pattern is critical to preserve.

### Content Hash Change Detection

`Conversation.content_hash()` produces a SHA-256 hash of `title + message_contents`. The sync engine compares this hash against the SQLite state database to detect changes and avoid unnecessary file writes.

### UUID Tracking

Conversations are tracked by UUID in both YAML frontmatter and the state database. This allows files to be renamed or moved within the vault without breaking sync state.

### Parser Modularity

Two separate parsers handle different source formats:
- `parser.py` - Claude web export (JSON with nested content arrays)
- `code_parser.py` - Claude Code IDE history (JSONL with session grouping)

Both produce the same `Conversation` model output.

### Markdown Output

Generated files use YAML frontmatter with: title, date, updated, tags, uuid, message_count, summary, and related conversation wikilinks. Messages are formatted with role indicators and timestamps.

## Testing Conventions

- Framework: pytest with verbose colored output
- CLI tests use `typer.testing.CliRunner`
- External dependencies (Ollama, filesystem) are mocked with `unittest.mock`
- Fixtures provide reusable test objects (`mock_conversation`, `tag_generator`)
- Tests use `tmp_path` for isolated filesystem operations
- Test files follow `test_*.py` naming, functions follow `test_*` naming

## Key Dependencies

| Package | Purpose |
|---------|---------|
| `typer[all]` | CLI framework with rich help and shell completion |
| `pydantic` | Data models with runtime validation |
| `python-frontmatter` | YAML frontmatter parsing/writing for Markdown |
| `rich` | Terminal output (colors, tables, spinners) |
| `requests` | HTTP client for Ollama REST API |

## Configuration Files

- **Global config:** `~/.claude-vault/config.json` (Ollama model, URL, timeout, temperature)
- **Local vault config:** `.claude-vault/config.json` (per-vault settings)
- **State database:** `.claude-vault/state.db` (SQLite, tracks sync state by UUID)

## Common Pitfalls

- The Ruff target version in pyproject.toml is `py38` but `requires-python` is `>=3.9`. Use Python 3.9+ features only.
- Pre-commit hooks run Ruff automatically on commit. Run `ruff check --fix . && ruff format .` before committing to avoid hook failures.
- Mypy is configured to skip pytest internals via an override block. Do not remove this.
- The `conversations.json` and `code-history.jsonl` files in the repo root are sample/test data files.
