"""Validate exact local assets and resolve them by registered relative name."""
import hashlib
import json
import re
import stat
from pathlib import Path, PurePosixPath


PROJECT = Path(__file__).resolve().parents[2]
ROOT = PROJECT / 'experiment/artifacts'
OLD_RESULTS = re.compile(rb"""experiment/results/(?!paper_runs(?:/|["'<>\s]|$))""")
TEXT = {'.json', '.csv', '.yaml', '.yml', '.txt', '.md', '.log', '.sha256',
        '.conf', '.py', '.sh', '.v', '.sv', '.tcl', '.ys', '.h', '.constr', '.abc'}


def read(path):
    return json.loads(path.read_text())


def write(path, value):
    with path.open('x') as stream:
        json.dump(value, stream, indent=2, sort_keys=True)
        stream.write('\n')


def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as source:
        for block in iter(lambda: source.read(4 << 20), b''):
            h.update(block)
    return h.hexdigest()


class Registry:
    def __init__(self, root=ROOT):
        self.root = root.resolve(strict=True)
        if root != self.root or (root / 'registry.json').is_symlink():
            raise ValueError('Registry and asset root must be real paths')
        self.index = read(root / 'registry.json')
        if self.index['version'] != 1:
            raise ValueError('Unknown registry version')

    def asset(self, name):
        parts = PurePosixPath(name)
        if parts.is_absolute() or '..' in parts.parts or str(parts) != name:
            raise ValueError(f'Invalid asset name {name}')
        record = self.index['assets'][name]
        if record['path'] != name:
            raise ValueError(f'Registry mismatch {name}')
        p = self.root / name
        if p.resolve(strict=True) != p:
            raise ValueError(f'Asset traverses a symlink: {name}')
        info = p.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size != record['size_bytes']:
            raise ValueError(f'Asset identity mismatch: {name}')
        return p

    def verify(self, name):
        p = self.asset(name)
        if digest(p) != self.index['assets'][name]['sha256']:
            raise ValueError(f'SHA-256 mismatch: {name}')
        if p.suffix in TEXT and OLD_RESULTS.search(p.read_bytes()):
            raise ValueError(f'Historical pathname in text asset: {name}')
        return p

    def verify_all(self):
        names = set(self.index['assets'])
        actual = set()
        blocks = 0
        for path in self.root.rglob('*'):
            if path.is_symlink():
                raise ValueError(f'Symlink in pool: {path}')
            if path.is_file():
                if path.stat().st_nlink != 1:
                    raise ValueError(f'Hardlink in pool: {path}')
                actual.add(path.relative_to(self.root).as_posix())
            blocks += path.stat().st_blocks * 512
        if actual != names | {'registry.json'}:
            raise ValueError('Registry file list does not match asset pool')
        for name in sorted(names):
            self.verify(name)
        return dict(registered_files=len(names), allocated_bytes=blocks,
                    sha256_matches=len(names), symlinks=0, external_hardlinks=0,
                    registry_sha256=digest(self.root / 'registry.json'))

    def workload(self, shape):
        if shape not in self.index['shapes']:
            raise ValueError(f'Unknown frozen shape {shape}')
        return self.asset(f'workloads/{shape}/manifest.json').parent

    def build_locked(self):
        return self.asset('build_locked/lib/libhybrid.so').parent

    def rtl_locked(self):
        return self.asset('rtl_locked/sta_comparison.csv').parent
