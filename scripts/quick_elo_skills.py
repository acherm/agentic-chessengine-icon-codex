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

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from elo_math import MatchScore, elo_diff_confidence_interval, estimate_engine_elo, score_to_elo_diff

SCORE_RE = re.compile(r"Score of .*?:\s+(\d+)\s+-\s+(\d+)\s+-\s+(\d+)")


def _resolve_stockfish_default() -> str:
    binary = shutil.which("stockfish")
    if binary is None:
        raise SystemExit("stockfish not found on PATH; pass --stockfish-path explicitly")
    return binary


def _normalize_option(opt: str) -> str:
    if opt.startswith("option."):
        return opt
    return f"option.{opt}"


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
            "Check per-match logs for engine initialization failures."
        )
    wins, losses, draws = matches[-1]
    return int(wins), int(losses), int(draws)


def _parse_skill_elo_pairs(pairs: list[str]) -> dict[int, float]:
    mapping: dict[int, float] = {}
    for item in pairs:
        if "=" not in item:
            raise SystemExit(f"Invalid --skill-elo '{item}', expected SKILL=ELO")
        skill_s, elo_s = item.split("=", 1)
        try:
            skill = int(skill_s.strip())
            elo = float(elo_s.strip())
        except ValueError as exc:
            raise SystemExit(f"Invalid --skill-elo '{item}' ({exc})") from exc
        if skill < 0 or skill > 20:
            raise SystemExit(f"Invalid skill in --skill-elo '{item}' (expected 0..20)")
        mapping[skill] = elo
    return mapping


def _build_cutechess_cmd(
    *,
    engine_path: str,
    engine_args: list[str],
    engine_name: str,
    engine_dir: str,
    stockfish_path: str,
    skill: int,
    stockfish_options: list[str],
    games: int,
    tc: str,
    concurrency: int,
    maxmoves: int,
    repeat: bool,
    pgn_path: Path,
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
        f"name=Stockfish_skill_{skill}",
        f"cmd={stockfish_path}",
        "proto=uci",
        "option.UCI_LimitStrength=false",
        f"option.Skill Level={skill}",
    ]

    cmd.extend(_normalize_option(opt) for opt in stockfish_options)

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


def _format_text_summary(rows: list[dict], anchored_summary: dict | None) -> str:
    lines: list[str] = []
    lines.append("Per skill")
    lines.append("  skill  W-L-D     score   elo_diff   ci95")
    for row in rows:
        ci_lo, ci_hi = row["elo_diff_ci95"]
        lines.append(
            f"  {row['skill']:>5}  "
            f"{row['wins']}-{row['losses']}-{row['draws']:<7}"
            f"{row['score']:.3f}   "
            f"{row['elo_diff']:+7.1f}   "
            f"[{ci_lo:+.1f}, {ci_hi:+.1f}]"
        )

    if anchored_summary is not None:
        elo = anchored_summary["elo_estimate"]
        lo, hi = anchored_summary["elo_estimate_ci95"]
        lines.append("")
        lines.append("Anchored aggregate Elo")
        lines.append(f"  games: {anchored_summary['games']}")
        lines.append(f"  score: {anchored_summary['score']:.3f}")
        lines.append(f"  elo: {elo:.1f}  ci95=[{lo:.1f}, {hi:.1f}]")

    return "\n".join(lines)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Quick Elo-style assessment against multiple Stockfish Skill Levels"
    )
    parser.add_argument("--engine-path", required=True, help="Path to your UCI engine executable")
    parser.add_argument(
        "--engine-arg",
        action="append",
        default=[],
        help="Argument passed to engine command (repeat for multiple args)",
    )
    parser.add_argument("--engine-name", default="IconKnight")
    parser.add_argument("--engine-dir", default=str(Path.cwd()))

    parser.add_argument("--stockfish-path", default=_resolve_stockfish_default())
    parser.add_argument(
        "--skill",
        nargs="+",
        type=int,
        default=[0, 4, 8, 12, 16, 20],
        help="Stockfish Skill Level values (0..20)",
    )
    parser.add_argument(
        "--stockfish-option",
        action="append",
        default=["Threads=1", "Hash=16"],
        help="Extra option for Stockfish (KEY=VALUE or option.KEY=VALUE)",
    )

    parser.add_argument("--games", type=int, default=20, help="Games per skill level")
    parser.add_argument("--tc", default="3+0.05", help="cutechess time control")
    parser.add_argument("--concurrency", type=int, default=1)
    parser.add_argument("--maxmoves", type=int, default=300)
    parser.add_argument("--repeat", action=argparse.BooleanOptionalAction, default=True)

    parser.add_argument(
        "--skill-elo",
        action="append",
        default=[],
        help="Optional anchor mapping SKILL=ELO to estimate absolute Elo",
    )
    parser.add_argument("--output-dir", default="results")
    return parser.parse_args()


def main() -> None:
    args = parse_args()

    if shutil.which("cutechess-cli") is None:
        raise SystemExit("cutechess-cli not found on PATH")

    if not Path(args.engine_path).exists():
        raise SystemExit(f"Engine binary not found: {args.engine_path}")

    skills = sorted(set(args.skill))
    bad = [s for s in skills if s < 0 or s > 20]
    if bad:
        raise SystemExit(f"Invalid --skill values {bad} (expected 0..20)")

    games = _validate_even_games(args.games, args.repeat)
    skill_elo_map = _parse_skill_elo_pairs(args.skill_elo)

    run_id = datetime.now().strftime("%Y%m%d_%H%M%S")
    run_dir = Path(args.output_dir).resolve() / f"skill_ladder_{run_id}"
    run_dir.mkdir(parents=True, exist_ok=False)

    rows: list[dict] = []
    anchored_matches: list[MatchScore] = []

    for skill in skills:
        pgn_path = run_dir / f"games_vs_sf_skill_{skill}.pgn"
        log_path = run_dir / f"cutechess_vs_sf_skill_{skill}.log"

        cmd = _build_cutechess_cmd(
            engine_path=args.engine_path,
            engine_args=args.engine_arg,
            engine_name=args.engine_name,
            engine_dir=args.engine_dir,
            stockfish_path=args.stockfish_path,
            skill=skill,
            stockfish_options=args.stockfish_option,
            games=games,
            tc=args.tc,
            concurrency=args.concurrency,
            maxmoves=args.maxmoves,
            repeat=args.repeat,
            pgn_path=pgn_path,
        )

        output = _run_and_capture(cmd, log_path)
        wins, losses, draws = _parse_final_score(output)
        score = (wins + 0.5 * draws) / games
        elo_diff = score_to_elo_diff(score)
        ci_lo, ci_hi = elo_diff_confidence_interval(score, games)

        row = {
            "skill": skill,
            "wins": wins,
            "losses": losses,
            "draws": draws,
            "games": games,
            "score": score,
            "elo_diff": elo_diff,
            "elo_diff_ci95": [ci_lo, ci_hi],
        }

        if skill in skill_elo_map:
            ref_elo = skill_elo_map[skill]
            row["reference_elo"] = ref_elo
            row["estimated_elo"] = ref_elo + elo_diff
            row["estimated_elo_ci95"] = [ref_elo + ci_lo, ref_elo + ci_hi]
            anchored_matches.append(
                MatchScore(
                    opponent_elo=int(round(ref_elo)),
                    wins=wins,
                    losses=losses,
                    draws=draws,
                )
            )

        rows.append(row)

    anchored_summary = None
    if anchored_matches:
        anchored_summary = estimate_engine_elo(anchored_matches)

    payload = {
        "run_id": run_id,
        "engine": {
            "path": args.engine_path,
            "args": args.engine_arg,
            "name": args.engine_name,
            "dir": args.engine_dir,
        },
        "stockfish": {
            "path": args.stockfish_path,
            "skills": skills,
            "options": args.stockfish_option,
            "skill_elo": skill_elo_map,
        },
        "match_config": {
            "games_per_skill": games,
            "tc": args.tc,
            "concurrency": args.concurrency,
            "maxmoves": args.maxmoves,
            "repeat": args.repeat,
        },
        "rows": rows,
        "anchored_summary": anchored_summary,
    }

    json_path = run_dir / "summary.json"
    txt_path = run_dir / "summary.txt"
    json_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    txt_path.write_text(_format_text_summary(rows, anchored_summary) + "\n", encoding="utf-8")

    print("\n=== Quick Skill Ladder Summary ===")
    print(_format_text_summary(rows, anchored_summary))
    print(f"\nSaved results to: {run_dir}")


if __name__ == "__main__":
    main()
