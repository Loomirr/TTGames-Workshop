"""Rebuild names.txt and matches.txt from a complete extraction.

python build_lists.py GAME MANIFEST.json

GAME is the .cci or .fib the manifest came from. To work the matches out again instead of
copying the old ones, empty matches.txt before extracting.
"""
import json
from pathlib import Path
import sys

from archive import index
from extract import Source, fingerprint, listed


def build(source, manifest):
    here = Path(__file__).resolve().parent
    rows = json.loads(Path(manifest).read_text(encoding='utf8'))['entries']
    if any(row['status'] != 'decoded' for row in rows):
        raise ValueError('Use a complete extraction')
    with open(source, 'rb') as f:
        entries = index(Source(f))
    names = set(listed().values()) | {row['name'] for row in rows if row['name']}
    numbers = {row['output']: row['index'] for row in rows}
    lines = [fingerprint(entries)]
    for row in rows:
        fits = [str(numbers[x]) for x in row.get('models', [])]
        if row.get('skeleton'):
            fits = [f"s{numbers[row['skeleton']]}"]
        if fits:
            lines.append(' '.join([str(row['index']), *fits]))
    for name, content in (('names.txt', sorted(names)), ('matches.txt', lines)):
        (here/name).write_text('\n'.join(content) + '\n', encoding='ascii', newline='\n')
    print(len(names), 'names,', len(lines) - 1, 'matches')


if __name__ == '__main__':
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    build(*sys.argv[1:])
