"""Local project identity and database path guards for the cooperative CLI."""
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import stat
import uuid


def safe_path(value, *, missing=False, directory=False):
    path = Path(value).absolute()
    if '..' in path.parts:
        raise ValueError('Path traversal is not allowed')
    current = Path(path.anchor)
    for index, name in enumerate(path.parts[1:], 1):
        parent = current
        current = parent / name
        try:
            info = current.lstat()
        except FileNotFoundError:
            if missing:
                return path
            raise ValueError(f'Path does not exist: {current}') from None
        if name not in os.listdir(parent):
            raise ValueError(f'Path spelling does not match directory entry: {current}')
        if index != len(path.parts) - 1 or directory:
            if not stat.S_ISDIR(info.st_mode):
                raise ValueError(f'Expected a real directory: {current}')
        elif not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError(f'Expected a regular file without hardlinks: {current}')
    return path


def database_path(value, *, missing=False):
    path = safe_path(value, missing=missing)
    for suffix in ('-wal', '-shm', '-journal'):
        sidecar = Path(str(path) + suffix)
        if os.path.lexists(sidecar):
            safe_path(sidecar)
            if not path.exists():
                raise ValueError('Orphan database sidecars; inspect before creating a database')
    return path


def metadata_path(root):
    return Path(root) / '.project-memory' / 'project-id.json'


def check_uuid(value):
    try:
        if not isinstance(value, str) or str(uuid.UUID(value)) != value:
            raise ValueError()
    except (ValueError, AttributeError):
        raise ValueError('Invalid project UUID') from None
    return value


def unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate project identity metadata key")
        result[key] = value
    return result


def read_identity(root):
    path = safe_path(metadata_path(root))
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), 'rt') as file:
        info = os.fstat(file.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError('Invalid identity file')
        data = json.load(file, object_pairs_hook=unique_pairs)
    if not isinstance(data, dict) or set(data) != {'format', 'project_id'} or type(data['format']) is not int or data['format'] != 1:
        raise ValueError('Unknown project identity metadata format')
    return check_uuid(data['project_id'])


def create_identity(root, project_id):
    path = safe_path(metadata_path(root), missing=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    safe_path(path.parent, directory=True)
    content = json.dumps({'format': 1, 'project_id': check_uuid(project_id)}, indent=2) + '\n'
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600), 'wt') as file:
        file.write(content)
        file.flush()
        os.fsync(file.fileno())


def read_db_uuid(connection):
    version = connection.execute('PRAGMA user_version').fetchone()[0]
    if version != 4:
        raise ValueError(f'Database is not bound to a project (schema {version})')
    rows = connection.execute('SELECT singleton, project_id FROM project_identity').fetchall()
    if len(rows) != 1 or rows[0][0] != 1:
        raise ValueError('Invalid database project identity')
    return check_uuid(rows[0][1])


def probe_database(path, project_id):
    """Inspect a bound database without creating WAL/SHM on another project."""
    path = database_path(path)
    with closing(sqlite3.connect(path.as_uri() + '?mode=ro&immutable=1', uri=True)) as connection:
        if read_db_uuid(connection) != project_id:
            raise ValueError('Database belongs to another project')
    return path
