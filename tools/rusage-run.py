#!/usr/bin/env python3
"""rusage-run.py LABEL COMMAND...: run a command, then print one line with its wall time
and the CPU time of it and every process it started and waited for."""
import os
import resource
import subprocess
import sys
import time

label, cmd = sys.argv[1], sys.argv[2:]
t0 = time.monotonic()
rc = subprocess.call(cmd)
wall = time.monotonic() - t0
ru = resource.getrusage(resource.RUSAGE_CHILDREN)
print(f"rusage {label}: rc={rc} wall={wall:.1f}s user={ru.ru_utime:.1f}s sys={ru.ru_stime:.1f}s cpu={ru.ru_utime + ru.ru_stime:.1f}s", flush=True)
sys.exit(rc)
