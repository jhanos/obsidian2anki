# AGENTS.md - Coding Agent Guidelines

This file provides guidelines for AI coding agents working on the obsidian2anki project.

## Project Overview

obsidian2anki synchronizes flashcards from Obsidian markdown files to a remote Anki server.
It extracts flashcards using specific formats, handles images, and syncs via the Anki sync protocol.

## Tech Stack

- **Language**: Python 3.13+
- **Package Manager**: uv (not pip)
- **Key Dependencies**:
  - `ankiclientsync` - Custom Anki sync protocol client (from GitHub)
  - `python-dotenv` - Environment variable loading
  - `genanki` - Anki deck/note generation

## Build & Run Commands

### Install dependencies
```bash
uv sync
```

### Run the application
```bash
uv run python main.py
```

### Environment Setup
The application requires these environment variables (loaded from `.env` or `.envrc`):
- `ANKI_ENDPOINT` - Anki sync server URL
- `ANKI_USERNAME` - Anki account username
- `ANKI_PASSWORD` - Anki account password

The `.envrc` file uses `pass` (password manager) to populate these securely.

## Linting & Formatting

### Check for lint errors
```bash
uv tool run ruff check .
```

### Auto-fix lint errors
```bash
uv tool run ruff check --fix .
```

### Check formatting
```bash
uv tool run ruff format --check .
```

### Auto-format code
```bash
uv tool run ruff format .
```

## Testing

No test framework is currently configured. To add tests:
1. Add `pytest` to dependencies in `pyproject.toml`
2. Create test files with `test_*.py` naming convention
3. Run with `uv run pytest`

### Manual Testing
Test flashcard extraction without Anki server:
```bash
uv run python -c "
from pathlib import Path
from main import extract_flashcards

test_file = Path('/path/to/test.md')
cards = extract_flashcards(test_file)
for card in cards:
    print(f'Q: {card.question}')
    print(f'A: {card.answer}')
"
```

## Code Style Guidelines

### Imports
- Standard library imports first, then third-party, then local
- Group imports with blank lines between groups
- Use explicit imports (avoid `from module import *`)
- Remove unused imports (ruff will flag these)

```python
# Standard library
import os
import re
import tempfile
from pathlib import Path

# Third-party
from dotenv import load_dotenv

# Local/project
from ankiclientsync import HttpSyncClient, SyncableCollection
```

### Type Hints
- Use type hints for function parameters and return values
- Use modern syntax: `list[str]` not `List[str]`, `dict[str, int]` not `Dict[str, int]`
- Use `Path | None` not `Optional[Path]` for optional types
- Use `tuple[str, bool]` for tuple return types

```python
def find_files(directory: str) -> list[Path]:
    ...

def resolve_path(ref: str, source: Path) -> Path | None:
    ...
```

### Dataclasses
- Use `@dataclass` for data containers
- Use `field(default_factory=list)` for mutable defaults

```python
@dataclass
class Flashcard:
    question: str
    answer: str
    images: list[str] = field(default_factory=list)
```

### Naming Conventions
- Functions/variables: `snake_case`
- Classes: `PascalCase`
- Constants: `UPPER_SNAKE_CASE`
- Private functions: `_leading_underscore`

### Error Handling
- Catch specific exceptions, not bare `except:`
- Use tuple of exceptions when catching multiple types
- Print warnings for non-fatal errors, continue processing

```python
try:
    content = filepath.read_text(encoding="utf-8")
except (IOError, UnicodeDecodeError) as e:
    print(f"Warning: Could not read {filepath}: {e}")
```

### Docstrings
- Use Google-style docstrings with Args/Returns sections
- Document all public functions

```python
def extract_flashcards(filepath: Path) -> list[Flashcard]:
    """
    Extract flashcards from a markdown file.

    Args:
        filepath: Path to the markdown file

    Returns:
        List of Flashcard objects
    """
```

### String Formatting
- Use f-strings for string interpolation
- Use triple quotes for multi-line strings

## Architecture

### Main Components

1. **Flashcard Extraction** (`extract_flashcards`)
   - Parses markdown files for flashcard patterns
   - Supports `::` single-line and `?` multi-line formats

2. **Image Handling** (`convert_images_to_html`, `resolve_image_path`)
   - Detects Obsidian `![[image]]` and Markdown `![](image)` formats
   - Resolves paths and adds media to Anki collection

3. **Anki Sync** (`sync_flashcards_to_anki`)
   - Downloads collection from server
   - Creates/updates decks and notes
   - Handles duplicate detection and updates
   - Uploads collection and media back to server

### Flashcard Formats

**Single-line format:**
```
question :: answer
```

**Multi-line format:**
```
Question line 1
Question line 2
?
Answer line 1
Answer line 2
```

### Deck Naming
Decks are named with `o_` prefix followed by filename: `o_MyNotes`
