#!/usr/bin/env python3
"""Regression: `m5pro-colour truetone off` must ramp all the way back to the panel's own white (identity matrix).

Found on the J716s 2026-11-24: True Tone settled warm, was switched off, ramped back and stopped at 6380 K, 2.99 mired
from D65, inside the 3-mired deadband, so the neutral matrix was never written. Run: python3 -B tests/test_off_returns_neutral.py
"""
import importlib.machinery, importlib.util, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "..", "home", ".local", "bin", "m5pro-colour")


def load():
    loader = importlib.machinery.SourceFileLoader("m5pro_colour", SRC)
    spec = importlib.util.spec_from_loader("m5pro_colour", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


class Stop(Exception):
    pass


def simulate(mod, room_k, on_ticks, off_ticks):
    """Run the loop with True Tone on for on_ticks polls, then off for off_ticks polls. Returns the writes."""
    writes, tick, clock = [], [0], [0.0]
    state = {"truetone": True, "schedule": False}
    conf = dict(mod.DEFAULTS)

    def sleep(_s):
        tick[0] += 1
        clock[0] += conf["poll_s"]
        if tick[0] == on_ticks:
            state["truetone"] = False
        if tick[0] > on_ticks + off_ticks:
            raise Stop

    mod.load_conf = lambda: conf
    mod.load_state = lambda: dict(state)
    mod.wp_path = lambda: "/fake/white_point_matrix"
    mod.als_dir = lambda: "/fake/als"
    mod.read_float = lambda p: float(room_k) if p.endswith("colortemp_input") else 300.0
    mod.write_wp = lambda path, q, dry: writes.append(q) or True
    mod.log = lambda *a: None
    mod.time.sleep = sleep
    mod.time.monotonic = lambda: clock[0]
    # The loop re-reads state.json only when its mtime changes: bump it when the toggle happens, like the CLI does.
    mod.os.stat = lambda p: type("S", (), {"st_mtime": (2 if tick[0] >= on_ticks else 1) if p == mod.STATE else 1})()
    try:
        mod.run(False)
    except Stop:
        pass
    return writes


def main():
    fails = 0
    # Sweep room temperatures so the ramp back stops at many different distances from D65: whichever lands
    # inside the deadband (< 3 mired from D65) used to stall there.
    rooms = list(range(3000, 6500, 25))
    for room_k in rooms:
        mod = load()
        writes = simulate(mod, room_k, on_ticks=600, off_ticks=600)
        ok = bool(writes) and writes[-1] == mod.IDENTITY_Q16
        if not ok:
            fails += 1
            print(f"room {room_k} K: {len(writes)} writes, last write not identity: {writes[-1][:1] if writes else None}")
    print(f"{len(rooms)} room temperatures checked")
    print("PASS" if not fails else f"FAIL ({fails})")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
