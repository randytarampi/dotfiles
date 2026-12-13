"""Owner-private JSON cache storage: paths, locks and atomic writes.

This module owns storage mechanics only. It carries no model, route or
qualification semantics; callers keep their own schema, paths and policy. The
cache paths, formats, permissions and lock names stay unchanged from the
modules this replaces.
"""

import contextlib
import os
import stat
import tempfile

try:  # pragma: no cover - platform branch.
    import fcntl as _fcntl
except ImportError:  # pragma: no cover - Windows.
    _fcntl = None
    try:
        import msvcrt as _msvcrt
    except ImportError:  # pragma: no cover - no portable lock backend.
        _msvcrt = None


def parent_is_private(parent):
    """Return True when the directory is a real, owner-only private directory."""
    try:
        info = parent.lstat()
    except OSError:
        return False
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
        return False
    if os.name != "nt":
        if info.st_uid != os.getuid():
            return False
        if stat.S_IMODE(info.st_mode) & 0o077:
            return False
    return True


def _reject_symlink_ancestors(parent):
    for ancestor in reversed(parent.parents):
        try:
            info = ancestor.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(info.st_mode):
            raise ValueError(f"cache path ancestor is a symlink: {ancestor}")
        if not stat.S_ISDIR(info.st_mode):
            raise ValueError(f"cache path ancestor is not a directory: {ancestor}")


def validate_symlink_ancestors(path):
    """Reject a symlinked path or any existing symlinked ancestor."""
    for candidate in (path, *path.parents):
        try:
            info = candidate.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(info.st_mode):
            raise ValueError(f"path is a symlink: {candidate}")
        if not stat.S_ISDIR(info.st_mode):
            raise ValueError(f"path is not a directory: {candidate}")


def private_parent(path):
    """Create or validate the owner-private parent directory of a cache file."""
    parent = path.parent
    validate_symlink_ancestors(parent)
    if parent.is_symlink():
        raise ValueError(f"cache parent is a symlink: {parent}")
    if not parent.exists():
        parent.mkdir(parents=True, mode=0o700)
    info = parent.lstat()
    if stat.S_ISLNK(info.st_mode):
        raise ValueError(f"cache parent is a symlink: {parent}")
    if not stat.S_ISDIR(info.st_mode):
        raise ValueError(f"cache parent is not a directory: {parent}")
    if os.name != "nt":
        if info.st_uid != os.getuid():
            raise ValueError(f"cache parent is not owned by the current user: {parent}")
        if stat.S_IMODE(info.st_mode) & 0o077:
            raise ValueError(f"cache parent is not private (expected 0700): {parent}")
    return parent


def file_is_trusted(path):
    """Return True when the cache file is a real, owner-only regular file."""
    try:
        info = path.lstat()
    except OSError:
        return False
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
        return False
    if os.name != "nt":
        if info.st_uid != os.getuid():
            return False
        mode = stat.S_IMODE(info.st_mode)
        if mode & 0o077:
            return False
        if not mode & 0o400:
            return False
    return True


def path_is_trusted(path, strict):
    """Validate a cache path, its parent and every ancestor; refuse or report."""
    try:
        _reject_symlink_ancestors(path.parent)
    except ValueError:
        if strict:
            raise
        return False
    if not file_is_trusted(path) or not parent_is_private(path.parent):
        if strict:
            raise ValueError(f"cache path is not owner-private: {path}")
        return False
    return True


@contextlib.contextmanager
def cache_lock(path):
    """Hold the per-cache-file lock that serialises read-modify-write cycles."""
    lock_path = path.with_name(path.name + ".lock")
    flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(lock_path, flags, 0o600)
    try:
        if _fcntl is not None:
            _fcntl.flock(descriptor, _fcntl.LOCK_EX)
        elif _msvcrt is not None:
            _msvcrt.locking(descriptor, _msvcrt.LK_LOCK, 1)
        yield
    finally:
        try:
            if _fcntl is not None:
                _fcntl.flock(descriptor, _fcntl.LOCK_UN)
            elif _msvcrt is not None:
                _msvcrt.locking(descriptor, _msvcrt.LK_UNLCK, 1)
        finally:
            os.close(descriptor)


def validate_write_target(path):
    """Refuse a cache destination that cannot be replaced safely.

    Callers hold the per-file lock, so this check and the subsequent atomic
    rename cannot race a cooperating writer. The check is repeated inside
    ``atomic_write`` as defence in depth.
    """
    private_parent(path)
    try:
        info = path.lstat()
    except FileNotFoundError:
        return path
    except OSError as error:
        raise ValueError(f"cache path cannot be inspected: {path}") from error
    if stat.S_ISLNK(info.st_mode):
        raise ValueError(f"cache path is a symlink: {path}")
    if not stat.S_ISREG(info.st_mode):
        raise ValueError(f"cache path is not a regular file: {path}")
    if os.name != "nt":
        if info.st_uid != os.getuid():
            raise ValueError(f"cache path is not owned by the current user: {path}")
        if stat.S_IMODE(info.st_mode) & 0o077:
            raise ValueError(f"cache path is not private (expected 0600): {path}")
    return path


def atomic_write(path, payload, *, prefix=".cache-", encoding="utf-8"):
    """Replace a cache file with owner-only permissions and an atomic rename."""
    validate_write_target(path)
    descriptor, temporary = tempfile.mkstemp(
        dir=path.parent, prefix=prefix, suffix=".json"
    )
    try:
        os.fchmod(descriptor, 0o600)
        with os.fdopen(descriptor, "w", encoding=encoding) as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    except Exception:
        with contextlib.suppress(OSError):
            os.unlink(temporary)
        raise
    return path
