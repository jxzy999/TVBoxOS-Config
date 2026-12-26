"""Run an isolated JVM with no network, no home or project mount, and a private PID namespace."""

import ctypes
import os
import shutil
import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path


def budget():
    # RLIMIT_NPROC counts all threads under this UID, including unrelated services.
    return sum(len(list(p.glob("task/[0-9]*"))) for p in Path("/proc").glob("[0-9]*") if p.exists()) + 160


@contextmanager
def reap_children():
    # This CLI is a standalone parent. Some container init processes do not reap
    # the extra monitor created by bwrap with nested namespaces.
    if ctypes.CDLL(None).prctl(36, 1, 0, 0, 0) != 0:
        raise OSError("Cannot supervise the isolated process")
    try:
        yield
    finally:
        # All subprocesses owned by the worker threads have finished at this point.
        while True:
            try:
                if os.waitpid(-1, os.WNOHANG)[0] == 0:
                    break
            except ChildProcessError:
                break


def isolated(jdk, mounts, cmd, data=b"", timeout=10, capacity=65536):
    # No command shell or network, writable tmpfs is discarded on exit.
    if not shutil.which("bwrap") or not shutil.which("prlimit"):
        raise RuntimeError("Linux bubblewrap and prlimit are required")
    args = [
        "prlimit",
        "--as=3221225472",
        f"--nproc={budget()}",
        "--nofile=128",
        f"--fsize={max(1048576, capacity)}",
        "--core=0",
        f"--cpu={timeout}",
        "--",
        "bwrap",
        "--unshare-all",
        "--unshare-user",
        "--disable-userns",
        "--die-with-parent",
        "--new-session",
        "--clearenv",
        "--cap-drop",
        "ALL",
        "--ro-bind",
        "/usr/lib",
        "/usr/lib",
        "--symlink",
        "usr/lib",
        "/lib",
        "--ro-bind",
        "/lib64",
        "/lib64",
        "--ro-bind",
        str(jdk),
        "/jdk",
        "--proc",
        "/proc",
        "--dev",
        "/dev",
        "--size",
        str(96 * 1024 * 1024),
        "--tmpfs",
        "/tmp",
        "--chdir",
        "/tmp",
    ]
    for path, target in mounts:
        args.extend(["--ro-bind", str(path), target])
    args += [
        "--",
        "/jdk/bin/java",
        "-XX:ActiveProcessorCount=1",
        "-XX:+UseSerialGC",
        "-XX:-UsePerfData",
        "-Xmx384m",
        "-Xss512k",
        "-XX:ReservedCodeCacheSize=64m",
        "-XX:MaxMetaspaceSize=128m",
        "-Dfile.encoding=UTF-8",
        *cmd,
    ]
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        job = subprocess.run(args, stdout=out, stderr=err, timeout=timeout, input=data)
        out.seek(0)
        err.seek(0)
        value = out.read(capacity + 1)
        if len(value) > capacity:
            raise ValueError("Output over limit")
        return job.returncode, value, err.read(1024)
