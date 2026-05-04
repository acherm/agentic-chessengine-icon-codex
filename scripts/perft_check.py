#!/usr/bin/env python3
from __future__ import annotations

import argparse
import re
import subprocess
from pathlib import Path

PERFT_TOTAL_RE = re.compile(r"info string perft total\s+(\d+)")


def cases(full: bool) -> list[tuple[str, str, int, int]]:
    quick = [
        ("startpos d1", "position startpos", 1, 20),
        ("startpos d2", "position startpos", 2, 400),
        ("startpos d3", "position startpos", 3, 8902),
        (
            "kiwipete d1",
            "position fen r3k2r/p1ppqpb1/bn2pnp1/3PN3/1p2P3/2N2Q1p/PPPBBPPP/R3K2R w KQkq - 0 1",
            1,
            48,
        ),
        (
            "kiwipete d2",
            "position fen r3k2r/p1ppqpb1/bn2pnp1/3PN3/1p2P3/2N2Q1p/PPPBBPPP/R3K2R w KQkq - 0 1",
            2,
            2039,
        ),
        (
            "pos3 d1",
            "position fen 8/2p5/3p4/KP5r/1R3p1k/8/4P1P1/8 w - - 0 1",
            1,
            14,
        ),
        (
            "pos3 d2",
            "position fen 8/2p5/3p4/KP5r/1R3p1k/8/4P1P1/8 w - - 0 1",
            2,
            191,
        ),
    ]

    if not full:
        return quick

    return quick + [
        ("startpos d4", "position startpos", 4, 197281),
        (
            "kiwipete d3",
            "position fen r3k2r/p1ppqpb1/bn2pnp1/3PN3/1p2P3/2N2Q1p/PPPBBPPP/R3K2R w KQkq - 0 1",
            3,
            97862,
        ),
        (
            "pos3 d3",
            "position fen 8/2p5/3p4/KP5r/1R3p1k/8/4P1P1/8 w - - 0 1",
            3,
            2812,
        ),
        (
            "pos4 d1",
            "position fen r3k2r/Pppp1ppp/1b3nbN/nP6/BBP1P3/q4N2/Pp1P2PP/R2Q1RK1 w kq - 0 1",
            1,
            6,
        ),
        (
            "pos4 d2",
            "position fen r3k2r/Pppp1ppp/1b3nbN/nP6/BBP1P3/q4N2/Pp1P2PP/R2Q1RK1 w kq - 0 1",
            2,
            264,
        ),
    ]


def run_perft(engine_path: str, engine_args: list[str], position_cmd: str, depth: int, timeout: float) -> int:
    script = "\n".join(
        [
            "uci",
            "isready",
            position_cmd,
            f"perft {depth}",
            "quit",
            "",
        ]
    )

    proc = subprocess.run(
        [engine_path, *engine_args],
        input=script,
        text=True,
        capture_output=True,
        timeout=timeout,
        check=False,
    )

    output = f"{proc.stdout}\n{proc.stderr}"
    match = PERFT_TOTAL_RE.search(output)
    if not match:
        raise RuntimeError(f"Could not parse perft total from engine output:\n{output}")
    return int(match.group(1))


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run perft validation against known reference counts")
    parser.add_argument("--engine-path", default=str(Path("build/icon_chess")))
    parser.add_argument("--engine-arg", action="append", default=[])
    parser.add_argument("--timeout", type=float, default=30.0)
    parser.add_argument("--full", action="store_true", help="Include slower/deeper checks")
    return parser.parse_args()


def main() -> None:
    args = parse_args()

    failures = 0
    for name, position_cmd, depth, expected in cases(args.full):
        try:
            nodes = run_perft(args.engine_path, args.engine_arg, position_cmd, depth, args.timeout)
        except Exception as exc:  # noqa: BLE001
            failures += 1
            print(f"FAIL {name}: {exc}")
            continue

        ok = nodes == expected
        print(f"{'PASS' if ok else 'FAIL'} {name}: nodes={nodes} expected={expected}")
        if not ok:
            failures += 1

    if failures:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
