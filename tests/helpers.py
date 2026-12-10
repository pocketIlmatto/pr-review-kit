import json
import os
import stat
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))


def fake_agy(mode: str):
    """(path to an executable 'agy' stand-in, path of the JSON it records)."""
    d = tempfile.mkdtemp(prefix="fakeagy-")
    record = os.path.join(d, "record.json")
    path = os.path.join(d, "agy")
    with open(path, "w") as f:
        f.write(f'#!/bin/sh\nexec "{sys.executable}" "{os.path.join(HERE, "fake_agy.py")}" {mode} "{record}" "$@"\n')
    os.chmod(path, os.stat(path).st_mode | stat.S_IEXEC)
    return path, record


def recorded(record: str) -> dict:
    with open(record) as f:
        return json.load(f)


PATCH = "@@ -1,3 +1,4 @@\n import os\n+x = parse()[0]\n+y = 1\n-old = 2\n z = 3\n"
