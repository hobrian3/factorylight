"""Bounded provider process groups. Keep legacy Pi failure labels for callers."""

import os
import selectors
import signal
import subprocess
import time
from tempfile import TemporaryFile

from .. import manager_control


def _terminate(signum, frame):
    # Unwind the managed worker so it reaps the separate provider group.
    raise SystemExit(128 + signum)


def execute(argv, env, root, prompt, timeout):
    previous = None
    if manager_control.managed():
        previous = signal.signal(signal.SIGTERM, _terminate)
    try:
        return _execute(argv, env, root, prompt, timeout)
    finally:
        if previous is not None:
            signal.signal(signal.SIGTERM, previous)


def _execute(argv, env, root, prompt, timeout):
    deadline = time.monotonic() + timeout
    data = bytearray()
    with TemporaryFile() as stream, selectors.DefaultSelector() as selector:
        stream.write(prompt)
        stream.seek(0)
        with subprocess.Popen(
            argv,
            cwd=root,
            env=env,
            stdin=stream,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        ) as proc:
            try:
                selector.register(proc.stdout, selectors.EVENT_READ)
                while selector.select(max(0, deadline - time.monotonic())):
                    chunk = os.read(proc.stdout.fileno(), 65536)
                    if not chunk:
                        if proc.wait(timeout=max(0, deadline - time.monotonic())):
                            raise RuntimeError("Pi process failed")
                        return bytes(data)
                    data.extend(chunk)
                    if len(data) > 4_000_000:
                        raise ValueError("Pi output limit")
                    if time.monotonic() >= deadline:
                        break
                raise subprocess.TimeoutExpired("pi", timeout)
            finally:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
