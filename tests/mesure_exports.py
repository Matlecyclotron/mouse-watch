# SPDX-License-Identifier: GPL-3.0-or-later
"""Mesure reproductible hors réseau sur deux caméras et 90 jours."""
import argparse
import resource
import time

import export
from test_activity import ActivityFixture


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("format", choices=["ods", "zip"])
    parser.add_argument("--jours", type=int, default=90)
    args = parser.parse_args()
    if args.jours < 1:
        parser.error("La durée doit être positive.")
    case = ActivityFixture()
    try:
        case.setUp()
        if case.t + args.jours * 86400 > time.time():
            parser.error("La période simulée depuis le 2 janvier 2026 dépasse la date actuelle.")
        filters = case.populate(args.jours)
        generate = export.ods_bytes if args.format == "ods" else export.csv_zip
        start = time.perf_counter()
        data = generate(case.stats, **filters)
        elapsed = time.perf_counter() - start
        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
        print(f"{args.format} · {args.jours} jours · {elapsed:.3f} s · "
              f"{len(data)} octets · pic du processus {peak:.1f} Mio")
    finally:
        case.doCleanups()
