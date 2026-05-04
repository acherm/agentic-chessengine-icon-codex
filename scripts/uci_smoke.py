#!/usr/bin/env python3
from __future__ import annotations

import argparse
import queue
import re
import subprocess
import sys
import threading
import time

BESTMOVE_RE = re.compile(r"^bestmove\s+([a-h][1-8][a-h][1-8][qrbn]?|0000)\b")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Basic UCI smoke test")
    parser.add_argument("--engine-path", required=True)
    parser.add_argument("--engine-arg", action="append", default=[])
    parser.add_argument("--timeout", type=float, default=5.0)
    parser.add_argument("--movetime-ms", type=int, default=100)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    cmd = [args.engine_path, *args.engine_arg]
    print("[cmd]", " ".join(cmd))

    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
    )

    if proc.stdin is None or proc.stdout is None:
        raise SystemExit("Failed to open engine stdio")

    out_q: queue.Queue[str] = queue.Queue()

    def _reader() -> None:
        for line in proc.stdout:
            out_q.put(line.rstrip("\n"))

    thread = threading.Thread(target=_reader, daemon=True)
    thread.start()

    transcript: list[str] = []

    def send(line: str) -> None:
        transcript.append(f">>> {line}")
        proc.stdin.write(line + "\n")
        proc.stdin.flush()

    def wait_for(pattern: str, timeout: float) -> str:
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                line = out_q.get(timeout=0.05)
            except queue.Empty:
                continue
            transcript.append(f"<<< {line}")
            if pattern in line:
                return line
        raise TimeoutError(f"Timeout waiting for: {pattern}")

    try:
        send("uci")
        wait_for("uciok", args.timeout)

        send("isready")
        wait_for("readyok", args.timeout)

        send("ucinewgame")
        send("position startpos")
        send(f"go movetime {args.movetime_ms}")

        deadline = time.time() + args.timeout
        bestmove_line = None
        while time.time() < deadline:
            try:
                line = out_q.get(timeout=0.05)
            except queue.Empty:
                continue
            transcript.append(f"<<< {line}")
            if BESTMOVE_RE.match(line):
                bestmove_line = line
                break

        if bestmove_line is None:
            raise TimeoutError("Timeout waiting for valid bestmove")

        print("PASS")
        print(bestmove_line)

    except Exception as exc:  # noqa: BLE001
        print("FAIL")
        print(str(exc))
        print("\n--- Transcript ---")
        for line in transcript:
            print(line)
        raise SystemExit(1)
    finally:
        try:
            send("quit")
        except Exception:  # noqa: BLE001
            pass
        try:
            proc.terminate()
            proc.wait(timeout=1.0)
        except Exception:  # noqa: BLE001
            proc.kill()


if __name__ == "__main__":
    main()
