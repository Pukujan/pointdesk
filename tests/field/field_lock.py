"""Test-only write queue. Never hold or modify PointDesk's own input.lock.

One queue entry covers validation, all related inputs and the app receipt.
The OS releases this independent lock if a test driver unexpectedly exits.
"""
from contextlib import contextmanager
from pathlib import Path
import fcntl
import os
import stat
import sys
import time


@contextmanager
def writing():
    path = Path(__file__).resolve().parents[2] / '.build/matrix/field-writes.lock'
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'rb+') as lock:
        st = os.fstat(fd)
        if st.st_uid != os.getuid() or not stat.S_ISREG(st.st_mode) or st.st_mode & 0o077:
            raise RuntimeError('Unsafe test queue')
        t = time.monotonic()
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield round((time.monotonic() - t)*1000)


if __name__ == '__main__':
    for command in sys.stdin:
        if command != 'begin\n':
            raise ValueError('Unexpected queue message')
        with writing() as elapsed:
            print(elapsed, flush=True)
            if sys.stdin.readline() != 'end\n':
                break
