#!/usr/bin/env python3
"""Perception Cockpit collector + API.

python3 run.py           serve on http://127.0.0.1:8787 with background polling
python3 run.py --once    one Perception poll + one incident poll, print a summary, exit
"""
import logging
import sys
import threading
import time

from cockpit import config
from cockpit.collector import Collector
from cockpit.server import serve, state
from cockpit.store import Store
from cockpit.watchdog import Watchdog
from cockpit.actions import Actions
from cockpit.scheduler import Scheduler

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
log = logging.getLogger("cockpit")


def loop(name, fn, every, status):
    while True:
        try:
            fn()
            status["last_error"] = None
        except Exception as e:  # keep polling; surface the error in /api/health
            status["last_error"] = f"{type(e).__name__}: {e}"[:300]
            log.warning("%s: %s", name, status["last_error"])
        time.sleep(every)


def main():
    store = Store()
    col, wd = Collector(store), Watchdog(store)
    if "--once" in sys.argv:
        col.poll()
        wd.poll()
        s = state(store, col, wd)
        print("counters", s["counters"])
        for a in s["agents"]:
            print(f"  {a['key']:14} {a['state']:8} runs={a['runs_total']} step={a.get('step')!r}")
        return
    from cockpit import bootstrap, cf_access, updates
    first_run = bootstrap.needed()      # no app registration yet: only the first-run page is served (server.py)
    if config.BIND not in ("127.0.0.1", "localhost", "::1") and not (config.TRUST_EASYAUTH or cf_access.ENABLED or first_run):
        sys.exit("Refusing to listen on %s without sign-in in front (set COCKPIT_TRUST_EASYAUTH=1 behind Azure Container Apps authentication)." % config.BIND)
    import atexit, signal
    if config.BACKUP_DIR:
        threading.Thread(target=loop, args=("backup", store.backup, config.BACKUP_EVERY_S, {}), daemon=True).start()
        atexit.register(store.backup)
        signal.signal(signal.SIGTERM, lambda *a: (store.backup(), sys.exit(0)))
    if first_run:                       # nothing to poll without an identity; the app restarts once it has one
        srv = serve(store, col, wd)
        log.info("Perception Cockpit first run on http://%s:%s: waiting for its app registration", config.BIND, config.PORT)
        return srv.serve_forever()
    acts = Actions(store, col.mcp)
    wd.actions = acts
    sch = Scheduler(store, acts)
    threading.Thread(target=loop, args=("perception", col.poll, config.SESSION_POLL_S, col.status), daemon=True).start()
    threading.Thread(target=loop, args=("scheduler", updates.unless_updating(sch.tick), 60, sch.status), daemon=True).start()
    threading.Thread(target=loop, args=("incidents", updates.unless_updating(wd.poll), config.INCIDENT_POLL_S, wd.status), daemon=True).start()
    threading.Thread(target=loop, args=("updates", updates.check, 3600, {}), daemon=True).start()     # looks every six hours
    srv = serve(store, col, wd, actions=acts)
    log.info("Perception Cockpit on http://%s:%s (auth mode %s)", config.BIND, config.PORT, config.AUTH_MODE)
    srv.serve_forever()


if __name__ == "__main__":
    main()
