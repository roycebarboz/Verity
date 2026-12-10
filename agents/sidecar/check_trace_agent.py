"""Logs once whether the in-container trace-agent accepts spans, so a broken sidecar is visible
in the runtime logs instead of failing silently. Run once by supervisord at start-up.

When it is not ready, prints its log files and listening ports and sends it SIGQUIT: a stuck
Go process then prints every goroutine's stack, and supervisord restarts it.
"""

import glob
import os
import signal
import time
import urllib.request

for _ in range(30):
    try:
        urllib.request.urlopen("http://localhost:8126/info", timeout=1).close()
        print("trace-agent ready", flush=True)
        break
    except Exception:
        time.sleep(1)
else:
    print("trace-agent NOT ready after 30s: spans will be dropped", flush=True)
    for path in glob.glob("/var/log/datadog/*.log"):
        with open(path) as f:
            print(f"--- {path}\n{f.read()[-4000:]}", flush=True)
    with open("/proc/net/tcp") as f:
        rows = [line.split() for line in f.readlines()[1:]]
    ports = {int(row[1].split(":")[1], 16) for row in rows if row[3] == "0A"}  # LISTEN
    print(f"listening ports: {sorted(ports)}", flush=True)
    for cmdline in glob.glob("/proc/[0-9]*/cmdline"):
        with open(cmdline, "rb") as f:
            if b"trace-agent\0-c" in f.read():
                os.kill(int(cmdline.split("/")[2]), signal.SIGQUIT)
