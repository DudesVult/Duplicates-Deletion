from __future__ import annotations

import hashlib
import os
from pathlib import Path
from typing import Callable, Dict, Iterable, Iterator, List, Optional


CHUNK_SIZE = 64 * 1024


def iter_files(root: Path, recursive: bool = True) -> Iterator[Path]:
    """
    Yield all regular files under root.
    """
    root = root.expanduser().resolve()
    if recursive:
        for dirpath, dirnames, filenames in os.walk(root):
            dir_path = Path(dirpath)
            for name in filenames:
                path = dir_path / name
                if path.is_file():
                    yield path
    else:
        for entry in root.iterdir():
            if entry.is_file():
                yield entry


def get_hasher(algorithm: str) -> "hashlib._Hash":
    """
    Create a hashlib object for the given algorithm name.
    """
    try:
        return hashlib.new(algorithm)
    except ValueError as exc:
        raise ValueError(f"Unsupported hash algorithm: {algorithm}") from exc


def compute_file_hash(
    path: Path,
    algorithm: str,
    include_name: bool = False,
    chunk_size: int = CHUNK_SIZE,
) -> str:
    """
    Compute a hash of the file contents, optionally including the file path.
    """
    hasher = get_hasher(algorithm)

    if include_name:
        # Use POSIX-style path for consistency across platforms
        name_bytes = str(path.as_posix()).encode("utf-8")
        hasher.update(name_bytes)
        hasher.update(b"\0")

    with path.open("rb") as f:
        while True:
            chunk = f.read(chunk_size)
            if not chunk:
                break
            hasher.update(chunk)

    return hasher.hexdigest()


def find_duplicates(
    root: Path,
    recursive: bool,
    algorithm: str,
    include_name: bool = False,
    progress_callback: Optional[Callable[[Path, int], None]] = None,
) -> Dict[str, List[Path]]:
    """
    Scan files under root and return mapping hash -> list of paths.
    Only groups with more than one file are considered duplicates.
    """
    root = root.expanduser().resolve()
    hash_to_paths: Dict[str, List[Path]] = {}
    processed = 0

    for file_path in iter_files(root, recursive=recursive):
        try:
            file_hash = compute_file_hash(
                file_path,
                algorithm=algorithm,
                include_name=include_name,
            )
        except (OSError, PermissionError):
            # Skip files we cannot read
            continue

        processed += 1
        if progress_callback is not None:
            progress_callback(file_path, processed)

        hash_to_paths.setdefault(file_hash, []).append(file_path)

    # Keep only hashes with more than one file
    return {h: paths for h, paths in hash_to_paths.items() if len(paths) > 1}

