#!/usr/bin/env python3
"""
Search for markdown files containing #flashcards tag, extract flashcards,
and sync them to an Anki server.
"""

import os
import re
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

from ankiclientsync import (
    HttpSyncClient,
    MediaSyncClient,
    SyncActionRequired,
    SyncClient,
    SyncableCollection,
)


# Regex patterns for Obsidian image references
# ![[image.png]] - Obsidian wiki-style
OBSIDIAN_IMAGE_PATTERN = re.compile(r"!\[\[([^\]]+)\]\]")
# ![alt](path/to/image.png) - Standard markdown
MARKDOWN_IMAGE_PATTERN = re.compile(r"!\[([^\]]*)\]\(([^)]+)\)")


@dataclass
class Flashcard:
    """Represents a single flashcard with question and answer."""

    question: str
    answer: str
    source_file: str
    line_number: int
    images: list[str] = field(default_factory=list)  # List of image paths


def has_flashcards_tag(content: str) -> bool:
    """
    Check if content has flashcards tag either as #flashcards or in YAML frontmatter.

    Args:
        content: File content to check

    Returns:
        True if flashcards tag is found
    """
    # Check for inline #flashcards tag
    if "#flashcards" in content:
        return True

    # Check for YAML frontmatter
    if content.startswith("---"):
        # Find the closing ---
        end_idx = content.find("---", 3)
        if end_idx != -1:
            frontmatter = content[3:end_idx]
            # Check for tags in frontmatter
            # Supports formats:
            # tags: [flashcards, other]
            # tags: flashcards
            # tags:
            #   - flashcards
            for line in frontmatter.split("\n"):
                line = line.strip()
                if line.startswith("tags:"):
                    # tags: flashcards or tags: [flashcards, ...]
                    tag_value = line[5:].strip()
                    if "flashcards" in tag_value:
                        return True
                elif line == "- flashcards":
                    # YAML list format under tags:
                    return True

    return False


def find_flashcard_files(directory: str) -> list[Path]:
    """
    Search for markdown files containing flashcards tag in the given directory.

    Checks for:
    - Inline #flashcards tag
    - YAML frontmatter tags containing 'flashcards'

    Args:
        directory: Path to search for markdown files

    Returns:
        List of file paths containing flashcards tag
    """
    flashcard_files = []
    search_path = Path(directory)

    if not search_path.exists():
        print(f"Error: Directory '{directory}' does not exist")
        return flashcard_files

    for md_file in search_path.rglob("*.md"):
        try:
            content = md_file.read_text(encoding="utf-8")
            if has_flashcards_tag(content):
                flashcard_files.append(md_file)
        except (IOError, UnicodeDecodeError) as e:
            print(f"Warning: Could not read {md_file}: {e}")

    return flashcard_files


def find_images_in_text(text: str) -> list[str]:
    """
    Find image references in text (Obsidian and Markdown formats).

    Args:
        text: Text to search for image references

    Returns:
        List of image filenames/paths found
    """
    images = []

    # Find Obsidian wiki-style images: ![[image.png]]
    for match in OBSIDIAN_IMAGE_PATTERN.finditer(text):
        images.append(match.group(1))

    # Find Markdown-style images: ![alt](path/to/image.png)
    for match in MARKDOWN_IMAGE_PATTERN.finditer(text):
        images.append(match.group(2))

    return images


def resolve_image_path(
    image_ref: str, source_file: Path, notes_dir: Path
) -> Path | None:
    """
    Resolve an image reference to an actual file path.

    Args:
        image_ref: Image reference from markdown (filename or relative path)
        source_file: Path to the source markdown file
        notes_dir: Root notes directory

    Returns:
        Resolved Path to the image file, or None if not found
    """
    # Try different locations
    possible_paths = [
        # Same directory as the markdown file
        source_file.parent / image_ref,
        # Relative to notes root
        notes_dir / image_ref,
        # In an "attachments" folder next to the file
        source_file.parent / "attachments" / image_ref,
        # In a global "attachments" folder
        notes_dir / "attachments" / image_ref,
        # In a "_resources" folder
        notes_dir / "_resources" / image_ref,
    ]

    for path in possible_paths:
        if path.exists() and path.is_file():
            return path

    # Try to find the file by name anywhere in the notes directory
    image_name = Path(image_ref).name
    for found_path in notes_dir.rglob(image_name):
        if found_path.is_file():
            return found_path

    return None


def extract_flashcards(filepath: Path) -> list[Flashcard]:
    """
    Extract flashcards from a markdown file.

    Flashcards are detected by:
    - '::' format: question :: answer (same line)
    - '?' format (multi-line):
        Question line(s)
        ?
        Answer line(s)

    Args:
        filepath: Path to the markdown file

    Returns:
        List of Flashcard objects
    """
    flashcards = []

    try:
        content = filepath.read_text(encoding="utf-8")
        lines = content.split("\n")

        i = 0
        while i < len(lines):
            line = lines[i].strip()
            line_num = i + 1

            # Skip empty lines and lines that are just tags/headers
            if not line or line.startswith("#"):
                i += 1
                continue

            # Check for '::' separator (single line format)
            if "::" in line:
                parts = line.split("::", 1)
                if len(parts) == 2:
                    question = parts[0].strip()
                    answer = parts[1].strip()
                    if question and answer:
                        # Find images in the answer
                        images = find_images_in_text(answer)
                        flashcards.append(
                            Flashcard(
                                question=question,
                                answer=answer,
                                source_file=str(filepath),
                                line_number=line_num,
                                images=images,
                            )
                        )
                i += 1

            # Check if this line is '?' (multi-line format separator)
            elif line == "?":
                # Look backwards to collect question lines
                question_lines = []
                j = i - 1
                while j >= 0:
                    prev_line = lines[j].strip()
                    # Stop at empty line, header, or '::' line
                    if not prev_line or prev_line.startswith("#") or "::" in prev_line:
                        break
                    # Stop if we hit a '?' (previous card's separator)
                    if prev_line == "?":
                        break
                    question_lines.insert(0, prev_line)
                    j -= 1

                # Record the line number of the first question line
                first_question_line = (
                    j + 2
                )  # +1 for 0-index, +1 for next line after stop

                i += 1  # Move past '?' line

                # Collect answer lines
                answer_lines = []
                while i < len(lines):
                    next_line = lines[i].strip()

                    # Stop at empty line, header, or '::' line
                    if not next_line or next_line.startswith("#") or "::" in next_line:
                        break

                    # Stop if this line is '?' (new card's separator)
                    if next_line == "?":
                        break

                    answer_lines.append(next_line)
                    i += 1

                if question_lines and answer_lines:
                    question = "\n".join(question_lines)
                    answer = "\n".join(answer_lines)
                    # Find images in the answer
                    images = find_images_in_text(answer)
                    flashcards.append(
                        Flashcard(
                            question=question,
                            answer=answer,
                            source_file=str(filepath),
                            line_number=first_question_line,
                            images=images,
                        )
                    )
            else:
                i += 1

    except (IOError, UnicodeDecodeError) as e:
        print(f"Warning: Could not read {filepath}: {e}")

    return flashcards


def get_deck_name_from_file(filepath: Path) -> str:
    """
    Generate a deck name from the file path.

    Args:
        filepath: Path to the markdown file

    Returns:
        Deck name based on filename (without extension) with o_ prefix
    """
    return f"o_{filepath.stem}"


def convert_images_to_html(
    text: str,
    images: list[str],
    source_file: Path,
    notes_dir: Path,
    col: SyncableCollection,
) -> tuple[str, bool]:
    """
    Convert image references in text to HTML img tags and add media files.

    Args:
        text: Original text with image references
        images: List of image references found in the text
        source_file: Path to the source markdown file
        notes_dir: Root notes directory
        col: Anki collection to add media to

    Returns:
        Tuple of (text with image references converted to HTML img tags, whether any media was added)
    """
    result = text
    any_media_added = False

    for image_ref in images:
        # Resolve the image path
        image_path = resolve_image_path(image_ref, source_file, notes_dir)

        if image_path and image_path.exists():
            try:
                # Add media to collection
                media_filename = col.add_media(image_path)
                html_img = f'<img src="{media_filename}">'

                # Replace both Obsidian and Markdown style references
                result = result.replace(f"![[{image_ref}]]", html_img)
                result = re.sub(
                    rf"!\[[^\]]*\]\({re.escape(image_ref)}\)", html_img, result
                )
                print(f"    Added media: {media_filename}")
                any_media_added = True
            except Exception as e:
                print(f"    Warning: Could not add media {image_ref}: {e}")
        else:
            print(f"    Warning: Image not found: {image_ref}")

    return result, any_media_added


def delete_note_with_graves(col: SyncableCollection, note_id: int) -> None:
    """
    Delete a note and its cards, recording in graves table for incremental sync.

    This properly records the deletion so it syncs to other clients.

    Args:
        col: The Anki collection
        note_id: The note ID to delete
    """
    # Get card IDs for this note
    card_ids = [
        row[0]
        for row in col.db.execute("SELECT id FROM cards WHERE nid = ?", (note_id,))
    ]

    # Record cards in graves (type 0 = card)
    for card_id in card_ids:
        col.db.execute(
            "INSERT OR IGNORE INTO graves (usn, oid, type) VALUES (-1, ?, 0)",
            (card_id,),
        )

    # Record note in graves (type 1 = note)
    col.db.execute(
        "INSERT OR IGNORE INTO graves (usn, oid, type) VALUES (-1, ?, 1)",
        (note_id,),
    )

    # Delete cards and note
    col.db.execute("DELETE FROM cards WHERE nid = ?", (note_id,))
    col.db.execute("DELETE FROM notes WHERE id = ?", (note_id,))


def sync_flashcards_to_anki(
    flashcards: list[Flashcard],
    endpoint: str,
    username: str,
    password: str,
    notes_dir: str = "/mnt/c/Users/a177164/Nextcloud/notes/",
) -> None:
    """
    Sync flashcards to the Anki server, creating one deck per source file.

    Uses incremental sync to preserve sync state for other Anki clients.

    Args:
        flashcards: List of Flashcard objects to sync
        endpoint: Anki sync server endpoint
        username: Anki username
        password: Anki password
    """
    if not flashcards:
        print("No flashcards to sync")
        return

    print(f"\nConnecting to Anki server at {endpoint}...")

    # Login to get auth token
    auth = SyncClient.login(username, password, endpoint)
    print("Login successful!")

    # Create a temporary directory for the collection
    with tempfile.TemporaryDirectory() as temp_dir:
        temp_path = Path(temp_dir)
        col_path = temp_path / "collection.anki2"
        media_path = temp_path / "collection.media"

        http = HttpSyncClient(auth)

        print("Downloading collection from server...")
        col_data = http.download()
        col_path.write_bytes(col_data)
        print(f"Downloaded collection ({len(col_data)} bytes)")

        # Open the collection with explicit media folder
        col = SyncableCollection(col_path, media_folder=media_path)

        # Track if any media was added
        media_added = False

        # Group flashcards by source file
        flashcards_by_file: dict[str, list[Flashcard]] = {}
        for card in flashcards:
            if card.source_file not in flashcards_by_file:
                flashcards_by_file[card.source_file] = []
            flashcards_by_file[card.source_file].append(card)

        # Get existing notes in managed decks (o_* prefix) to check for duplicates and updates
        # Maps (question, deck_id) -> (note_id, current_answer)
        existing_notes: dict[tuple[str, int], tuple[int, str]] = {}

        # Get all managed deck IDs (decks with o_ prefix)
        managed_deck_ids: set[int] = set()
        deck_name_to_id: dict[str, int] = {}
        for row in col.db.execute("SELECT id, name FROM decks"):
            if row[1].startswith("o_"):
                managed_deck_ids.add(row[0])
                deck_name_to_id[row[1]] = row[0]

        # Get notes in managed decks
        for row in col.db.execute(
            """
            SELECT n.id, n.flds, c.did 
            FROM notes n 
            JOIN cards c ON c.nid = n.id
            """
        ):
            # flds format is "front\x1fback"
            fields = row[1].split("\x1f")
            deck_id = row[2]
            if len(fields) >= 2 and deck_id in managed_deck_ids:
                existing_notes[(fields[0].strip(), deck_id)] = (
                    row[0],
                    fields[1].strip(),
                )

        # Track all current (question, deck_id) pairs from markdown files
        all_current_cards: set[tuple[str, int]] = set()

        # Process each file's flashcards into its own deck
        total_added = 0
        total_skipped = 0
        total_updated = 0
        total_deleted = 0

        for source_file, cards in flashcards_by_file.items():
            filepath = Path(source_file)
            deck_name = get_deck_name_from_file(filepath)

            # Create or get the deck
            deck_id = col.get_deck_id(deck_name)
            if deck_id is None:
                print(f"\nCreating deck: {deck_name}")
                deck_id = col.create_deck(deck_name)
            else:
                print(f"\nUsing existing deck: {deck_name}")

            # Add flashcards for this file
            added_count = 0
            skipped_count = 0
            updated_count = 0

            # Track questions we've already processed in this file to detect duplicates
            processed_questions_in_file: set[str] = set()

            for card in cards:
                # Check for duplicate questions within the same file
                if card.question in processed_questions_in_file:
                    print(
                        f"  Warning: Duplicate question in file, skipping: {card.question[:50]}..."
                    )
                    continue
                processed_questions_in_file.add(card.question)

                # Process answer - handle images and convert newlines
                answer_html = card.answer

                # If there are images, process them
                if card.images:
                    answer_html, added = convert_images_to_html(
                        answer_html,
                        card.images,
                        filepath,
                        Path(notes_dir),
                        col,
                    )
                    if added:
                        media_added = True

                # Convert newlines to HTML breaks
                answer_html = answer_html.replace("\n", "<br>")

                # Create key for this card (question + deck)
                card_key = (card.question, deck_id)

                # Track this card for deletion check later
                all_current_cards.add(card_key)

                # Check if card already exists in this deck
                if card_key in existing_notes:
                    note_id, current_answer = existing_notes[card_key]

                    # Check if answer has changed
                    if current_answer != answer_html:
                        try:
                            # Update the note's fields, modification time, and set usn=-1 for sync
                            new_flds = f"{card.question}\x1f{answer_html}"
                            col.db.execute(
                                "UPDATE notes SET flds = ?, mod = ?, usn = -1 WHERE id = ?",
                                (new_flds, int(time.time()), note_id),
                            )
                            updated_count += 1
                            print(f"  Updated: {card.question[:50]}...")
                        except Exception as e:
                            print(
                                f"  Error updating card '{card.question[:30]}...': {e}"
                            )
                    else:
                        print(f"  Skipping unchanged: {card.question[:50]}...")
                        skipped_count += 1
                    continue

                try:
                    col.add_note(
                        front=card.question,
                        back=answer_html,
                        deck=deck_id,
                    )
                    existing_notes[card_key] = (0, answer_html)  # Add to tracking
                    added_count += 1
                    print(f"  Added: {card.question[:50]}...")
                except Exception as e:
                    print(f"  Error adding card '{card.question[:30]}...': {e}")

            print(
                f"  -> {added_count} added, {updated_count} updated, {skipped_count} unchanged"
            )
            total_added += added_count
            total_skipped += skipped_count
            total_updated += updated_count

        # Delete cards that no longer exist in markdown files
        print("\nChecking for removed cards...")
        for card_key, (note_id, _) in existing_notes.items():
            if card_key not in all_current_cards:
                question, _ = card_key
                try:
                    # Use proper deletion with graves table for incremental sync
                    delete_note_with_graves(col, note_id)
                    total_deleted += 1
                    print(f"  Deleted: {question[:50]}...")
                except Exception as e:
                    print(f"  Error deleting card '{question[:30]}...': {e}")

        print(
            f"\nTotal: {total_added} added, {total_updated} updated, {total_deleted} deleted, {total_skipped} unchanged"
        )

        if total_added == 0 and total_updated == 0 and total_deleted == 0:
            print("No changes to upload, skipping sync")
            col.close()
            http.close()
            return

        # Update collection modification time and commit changes
        col.db.execute(
            "UPDATE col SET mod = ? WHERE id = 1", (int(time.time() * 1000),)
        )
        col.db.commit()

        # Use incremental sync instead of full upload to preserve sync state
        print("\nSyncing collection to server (incremental)...")
        sync_client = SyncClient(col, auth)

        try:
            result = sync_client.sync()

            if result.required == SyncActionRequired.NO_CHANGES:
                print("Incremental sync successful!")
            elif result.required == SyncActionRequired.FULL_SYNC:
                # Schema changed, need full sync - ask user or default to upload
                print("Schema changed, performing full upload...")
                col_bytes = col.close_for_full_upload()
                upload_result = http.upload(col_bytes)
                if upload_result == "OK":
                    print("Full upload successful!")
                else:
                    print(f"Full upload failed: {upload_result}")
            else:
                print(f"Sync completed with status: {result.required}")

            if result.server_message:
                print(f"Server message: {result.server_message}")

        except Exception as e:
            print(f"Incremental sync failed: {e}")
            print("Falling back to full upload...")
            # If incremental sync fails, fall back to full upload
            try:
                col_bytes = col.close_for_full_upload()
                upload_result = http.upload(col_bytes)
                if upload_result == "OK":
                    print("Full upload successful!")
                else:
                    print(f"Full upload failed: {upload_result}")
            except Exception as e2:
                print(f"Full upload also failed: {e2}")

        sync_client.close()
        col.close()
        http.close()

        # Sync media if any was added
        if media_added:
            print("\nSyncing media files...")
            media_sync = MediaSyncClient(media_path, auth)
            media_sync.register_local_changes()
            media_sync.sync()
            media_sync.close()
            print("Media sync complete!")


def main():
    # Load environment variables
    load_dotenv()

    endpoint = os.getenv("ANKI_ENDPOINT")
    username = os.getenv("ANKI_USERNAME")
    password = os.getenv("ANKI_PASSWORD")

    if not endpoint or not username or not password:
        print("Error: Missing environment variables. Please set:")
        print("  ANKI_ENDPOINT, ANKI_USERNAME, ANKI_PASSWORD")
        return

    notes_directory = "/mnt/c/Users/a177164/Nextcloud/notes/"

    print(f"Searching for markdown files with #flashcards in: {notes_directory}")
    print("=" * 70)

    files = find_flashcard_files(notes_directory)

    if not files:
        print("\nNo files found containing '#flashcards'")
        return

    print(f"\nFound {len(files)} file(s) containing '#flashcards'\n")

    all_flashcards: list[Flashcard] = []

    for filepath in sorted(files):
        flashcards = extract_flashcards(filepath)
        all_flashcards.extend(flashcards)

        if flashcards:
            print(f"\n{filepath}")
            print("-" * 70)
            for card in flashcards:
                print(f"  Q: {card.question}")
                print(f"  A: {card.answer}")
                print(f"  (line {card.line_number})")
                print()

    print("=" * 70)
    print(f"Total flashcards found: {len(all_flashcards)}")

    # Sync to Anki
    sync_flashcards_to_anki(
        flashcards=all_flashcards,
        endpoint=endpoint,
        username=username,
        password=password,
        notes_dir=notes_directory,
    )


if __name__ == "__main__":
    main()
