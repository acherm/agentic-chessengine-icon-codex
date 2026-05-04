#!/usr/bin/env python3
from __future__ import annotations

import argparse
from datetime import datetime
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Optional

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from elo_math import MatchScore, estimate_engine_elo

SCORE_RE = re.compile(r"Score of .*?:\s+(\d+)\s+-\s+(\d+)\s+-\s+(\d+)")
UCI_ELO_RE = re.compile(r"option name UCI_Elo type spin default \d+ min (\d+) max (\d+)")


def _resolve_stockfish_default() -> str:
    binary = shutil.which("stockfish")
    if binary is None:
        raise SystemExit("stockfish not found on PATH; pass --opponent-path explicitly")
    return binary


def _detect_uci_elo_bounds(opponent_path: str) -> Optional[tuple[int, int]]:
    try:
        proc = subprocess.run(
            [opponent_path],
            input="uci\nquit\n",
            text=True,
            capture_output=True,
            check=False,
        )
    except OSError:
        return None

    combined = f"{proc.stdout}\n{proc.stderr}"
    match = UCI_ELO_RE.search(combined)
    if not match:
        return None
    return int(match.group(1)), int(match.group(2))


def _validate_elo_anchors(opponent_elos: list[int], bounds: Optional[tuple[int, int]]) -> None:
    if not opponent_elos:
        raise SystemExit("Provide at least one --opponent-elo value")

    if bounds is None:
        return

    min_elo, max_elo = bounds
    bad = [elo for elo in opponent_elos if elo < min_elo or elo > max_elo]
    if bad:
        raise SystemExit(
            "Invalid --opponent-elo values "
            f"{bad}; this opponent supports UCI_Elo in [{min_elo}, {max_elo}]"
        )


def _validate_even_games(games: int, repeat: bool) -> int:
    if games <= 0:
        raise SystemExit("--games must be > 0")
    if repeat and games % 2 != 0:
        adjusted = games + 1
        print(f"[info] --games={games} adjusted to {adjusted} for color balance with -repeat")
        return adjusted
    return games


def _parse_final_score(output: str) -> tuple[int, int, int]:
    matches = SCORE_RE.findall(output)
    if not matches:
        raise RuntimeError(
            "Could not parse score from cutechess output. "
            "Check the per-match cutechess log for engine init failures."
        )
    wins, losses, draws = matches[-1]
    return int(wins), int(losses), int(draws)


def _normalize_option(opt: str) -> str:
    if opt.startswith("option."):
        return opt
    return f"option.{opt}"


def _build_cutechess_cmd(
    *,
    engine_path: str,
    engine_args: list[str],
    engine_name: str,
    engine_dir: str,
    opponent_path: str,
    opponent_elo: int,
    opponent_limit_strength: bool,
    opponent_options: list[str],
    games: int,
    tc: str,
    concurrency: int,
    pgn_path: Path,
    repeat: bool,
    maxmoves: int,
) -> list[str]:
    cmd: list[str] = [
        "cutechess-cli",
        "-engine",
        f"name={engine_name}",
        f"cmd={engine_path}",
        f"dir={engine_dir}",
        "proto=uci",
    ]

    for arg in engine_args:
        cmd.append(f"arg={arg}")

    cmd += [
        "-engine",
        f"name=SF_{opponent_elo}",
        f"cmd={opponent_path}",
        "proto=uci",
    ]

    if opponent_limit_strength:
        cmd += ["option.UCI_LimitStrength=true", f"option.UCI_Elo={opponent_elo}"]
    else:
        cmd += ["option.UCI_LimitStrength=false"]

    cmd.extend(_normalize_option(opt) for opt in opponent_options)

    cmd += [
        "-games",
        str(games),
        "-rounds",
        "1",
        "-concurrency",
        str(concurrency),
        "-each",
        f"tc={tc}",
        "-maxmoves",
        str(maxmoves),
        "-draw",
        "movenumber=50",
        "movecount=8",
        "score=5",
        "-resign",
        "movecount=4",
        "score=900",
        "-recover",
        "-pgnout",
        str(pgn_path),
        "fi",
    ]

    if repeat:
        cmd.append("-repeat")

    return cmd


def _run_and_capture(cmd: list[str], log_path: Path) -> str:
    print("[cmd]", " ".join(cmd))
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
    )

    if proc.stdout is None:
        raise RuntimeError("Failed to capture cutechess output")

    lines: list[str] = []
    with log_path.open("w", encoding="utf-8") as log_file:
        for line in proc.stdout:
            sys.stdout.write(line)
            sys.stdout.flush()
            log_file.write(line)
            lines.append(line)

    returncode = proc.wait()
    output = "".join(lines)
    if returncode != 0:
        raise RuntimeError(f"cutechess exited with code {returncode}")
    return output


def _format_summary(summary: dict) -> str:
    lines: list[str] = []
    lines.append("Aggregate")
    lines.append(f"  Games: {summary['games']}")
    lines.append(f"  Score: {summary['score']:.3f}")

    elo = summary["elo_estimate"]
    ci_lo, ci_hi = summary["elo_estimate_ci95"]
    if elo is None:
        lines.append("  Elo estimate: n/a")
    else:
        lines.append(f"  Elo estimate: {elo:.1f}")
        lines.append(f"  95% CI: [{ci_lo:.1f}, {ci_hi:.1f}]")

    lines.append("")
    lines.append("Per match")
    for item in summary["per_match"]:
        lo, hi = item["elo_estimate_ci95"]
        lines.append(
            "  "
            f"vs SF({item['opponent_elo']}): "
            f"W-L-D {item['wins']}-{item['losses']}-{item['draws']} "
            f"score={item['score']:.3f} "
            f"elo={item['elo_estimate']:.1f} "
            f"ci95=[{lo:.1f}, {hi:.1f}]"
        )
    return "\n".join(lines)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run cutechess matches and estimate engine Elo")
    parser.add_argument("--engine-path", required=True, help="Engine executable")
    parser.add_argument(
        "--engine-arg",
        action="append",
        default=[],
        help="Argument passed to engine command (repeat for multiple args)",
    )
    parser.add_argument("--engine-name", default="IconKnight")
    parser.add_argument(
        "--engine-dir",
        default=str(Path.cwd()),
        help="Working directory used by cutechess when launching your engine",
    )

    parser.add_argument("--opponent-path", default=_resolve_stockfish_default())
    parser.add_argument(
        "--opponent-elo",
        nargs="+",
        type=int,
        default=[1320, 1450, 1600],
        help="Stockfish UCI_Elo anchors",
    )
    parser.add_argument(
        "--opponent-limit-strength",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Use Stockfish UCI_LimitStrength/UCI_Elo anchors",
    )
    parser.add_argument(
        "--opponent-option",
        action="append",
        default=["Threads=1", "Hash=16"],
        help="Extra option for opponent (KEY=VALUE or option.KEY=VALUE)",
    )

    parser.add_argument("--games", type=int, default=40, help="Games per Elo anchor")
    parser.add_argument("--tc", default="10+0.1", help="cutechess time control")
    parser.add_argument("--concurrency", type=int, default=1)
    parser.add_argument("--maxmoves", type=int, default=300)
    parser.add_argument("--repeat", action=argparse.BooleanOptionalAction, default=True)
    parser.add_argument("--output-dir", default="results")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    if shutil.which("cutechess-cli") is None:
        raise SystemExit("cutechess-cli not found on PATH")

    if args.opponent_limit_strength:
        elo_bounds = _detect_uci_elo_bounds(args.opponent_path)
        _validate_elo_anchors(args.opponent_elo, elo_bounds)

    run_id = datetime.now().strftime("%Y%m%d_%H%M%S")
    run_dir = Path(args.output_dir).resolve() / run_id
    run_dir.mkdir(parents=True, exist_ok=False)

    games = _validate_even_games(args.games, args.repeat)

    match_scores: list[MatchScore] = []
    for elo in args.opponent_elo:
        pgn_path = run_dir / f"games_vs_sf_{elo}.pgn"
        log_path = run_dir / f"cutechess_vs_sf_{elo}.log"

        cmd = _build_cutechess_cmd(
            engine_path=args.engine_path,
            engine_args=args.engine_arg,
            engine_name=args.engine_name,
            engine_dir=args.engine_dir,
            opponent_path=args.opponent_path,
            opponent_elo=elo,
            opponent_limit_strength=args.opponent_limit_strength,
            opponent_options=args.opponent_option,
            games=games,
            tc=args.tc,
            concurrency=args.concurrency,
            pgn_path=pgn_path,
            repeat=args.repeat,
            maxmoves=args.maxmoves,
        )

        output = _run_and_capture(cmd, log_path)
        wins, losses, draws = _parse_final_score(output)
        match_scores.append(MatchScore(opponent_elo=elo, wins=wins, losses=losses, draws=draws))

    summary = estimate_engine_elo(match_scores)

    payload = {
        "run_id": run_id,
        "engine": {
            "path": args.engine_path,
            "args": args.engine_arg,
            "name": args.engine_name,
            "dir": args.engine_dir,
        },
        "opponent": {
            "path": args.opponent_path,
            "elos": args.opponent_elo,
            "limit_strength": args.opponent_limit_strength,
            "options": args.opponent_option,
        },
        "match_config": {
            "games_per_anchor": games,
            "tc": args.tc,
            "concurrency": args.concurrency,
            "maxmoves": args.maxmoves,
            "repeat": args.repeat,
        },
        "summary": summary,
    }

    json_path = run_dir / "summary.json"
    txt_path = run_dir / "summary.txt"

    json_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    txt_path.write_text(_format_summary(summary) + "\n", encoding="utf-8")

    print("\n=== Elo Summary ===")
    print(_format_summary(summary))
    print(f"\nSaved results to: {run_dir}")


if __name__ == "__main__":
    main()
