"""groundwork demo | serve | worker | migrate | reconcile | chaos | purge"""

import argparse
import logging
import sys
import threading
from pathlib import Path

from . import db
from .config import Settings
from .connectors import connect
from .intake import purge
from .simulator import Simulator
from .triage import Model
from .worker import Worker


def main(argv=None) -> None:
    p = argparse.ArgumentParser(prog="groundwork")
    sub = p.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("demo", help="run everything with sample data and no accounts")
    d.add_argument("--port", type=int, default=8000)
    s = sub.add_parser("serve", help="run the API, dashboard and a worker")
    s.add_argument("--port", type=int, default=8000)
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--no-worker", action="store_true")
    sub.add_parser("worker", help="run a worker on its own")
    sub.add_parser("migrate", help="create or update the tables")
    r = sub.add_parser("reconcile", help="compare the outside systems with our records")
    r.add_argument("--report-only", action="store_true")
    c = sub.add_parser("chaos", help="run the reliability experiment")
    c.add_argument("--seeds", type=int, default=5)
    c.add_argument("--people", type=int, default=100)
    c.add_argument("--save", action="store_true", help="write reports/reliability.json")
    g = sub.add_parser("purge", help="delete the raw contents of old webhooks")
    g.add_argument("--days", type=int, default=90)
    a = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("pixeltable_pgserver").setLevel(logging.WARNING)
    logging.getLogger("httpx").setLevel(logging.WARNING)  # its URLs can carry customer ids

    st = Settings.from_env()
    if a.cmd == "chaos":
        from .chaos import experiment, save
        logging.getLogger("groundwork").setLevel(logging.ERROR)
        result = experiment(st.database_url or db.embedded_url(), a.seeds, a.people)
        if a.save:
            save(result, Path("reports/reliability.json"))
        g = result["ways"][-1]
        sys.exit(1 if g["duplicates"] or g["wrong_status"] or g["left_after_retry"] else 0)

    if a.cmd == "demo":
        import os

        from .demo import seed
        os.environ["SIMULATE"] = "1"
        st = Settings.from_env()
        url = st.database_url or db.embedded_url()
        db.fresh_schema(url, "gw_demo")
        pool = db.open_pool(url, schema="gw_demo")
    else:
        bad = st.problems()
        if bad and a.cmd != "migrate":
            sys.exit("Not starting:\n  " + "\n  ".join(bad))
        pool = db.open_pool(st.database_url or db.embedded_url())
    db.migrate(pool)

    sim = Simulator() if st.simulate else None
    conn = connect(st, sim.transport() if sim else None)
    model = Model(st.llm_base_url, st.llm_model, st.llm_api_key) if st.llm_model else None
    worker = Worker(pool, conn, model)

    if a.cmd in ("serve", "demo"):
        import uvicorn

        from .api import create_app
        if a.cmd == "demo":
            seed(pool, conn, sim)
            print(f"\n  Dashboard: http://127.0.0.1:{a.port}\n  Sign in with: "
                  + ", ".join(st.users) + "\n")
        app = create_app(st, pool, conn, None if getattr(a, "no_worker", False) else worker)
        uvicorn.run(app, host=getattr(a, "host", "127.0.0.1"), port=a.port, log_level="warning")
    elif a.cmd == "worker":
        stop = threading.Event()
        try:
            worker.run_forever(stop)
        except KeyboardInterrupt:
            stop.set()
    elif a.cmd == "reconcile":
        from .reconcile import reconcile
        run = reconcile(pool, conn, repair=not a.report_only)
        print(f"checked {run['checked']}, found {len(run['findings'])}")
        for f in run["findings"]:
            print(f"  {f['problem']:<10} {f['kind']} {f['key']} {', '.join(f['fields'])}")
        sys.exit(1 if run["findings"] else 0)
    elif a.cmd == "purge":
        print(f"deleted the contents of {purge(pool, a.days)} webhooks")


if __name__ == "__main__":
    main()
