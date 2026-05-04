from __future__ import annotations

from dataclasses import asdict, dataclass
import math
from typing import Iterable

_EPS = 1e-6
_Z95 = 1.96


@dataclass(frozen=True)
class MatchScore:
    opponent_elo: int
    wins: int
    losses: int
    draws: int

    @property
    def games(self) -> int:
        return self.wins + self.losses + self.draws

    @property
    def score(self) -> float:
        if self.games == 0:
            return 0.5
        return (self.wins + 0.5 * self.draws) / self.games

    def as_dict(self) -> dict:
        payload = asdict(self)
        payload["games"] = self.games
        payload["score"] = self.score
        return payload


def _clip_probability(p: float) -> float:
    return min(1.0 - _EPS, max(_EPS, p))


def score_to_elo_diff(score: float) -> float:
    p = _clip_probability(score)
    return 400.0 * math.log10(p / (1.0 - p))


def elo_diff_confidence_interval(score: float, games: int) -> tuple[float, float]:
    if games <= 0:
        return (-math.inf, math.inf)

    p = _clip_probability(score)
    se = math.sqrt(p * (1.0 - p) / games)
    lo_score = _clip_probability(p - _Z95 * se)
    hi_score = _clip_probability(p + _Z95 * se)
    return score_to_elo_diff(lo_score), score_to_elo_diff(hi_score)


def _smoothed_score(match: MatchScore) -> float:
    # Small-sample smoothing keeps Elo finite for extreme scores.
    return (match.wins + 0.5 * match.draws + 0.5) / (match.games + 1.0)


def _diff_variance(match: MatchScore) -> float:
    p = _clip_probability(_smoothed_score(match))
    n = max(1, match.games)
    grad = 400.0 / (math.log(10.0) * p * (1.0 - p))
    var_p = p * (1.0 - p) / n
    return max(1e-9, grad * grad * var_p)


def estimate_engine_elo(matches: Iterable[MatchScore]) -> dict:
    per_match: list[dict] = []
    weighted_sum = 0.0
    weight_total = 0.0
    total_games = 0
    total_points = 0.0

    for m in matches:
        if m.games <= 0:
            continue

        total_games += m.games
        total_points += m.wins + 0.5 * m.draws

        raw_diff = score_to_elo_diff(m.score)
        elo_estimate = m.opponent_elo + raw_diff
        lo_diff, hi_diff = elo_diff_confidence_interval(m.score, m.games)

        var_diff = _diff_variance(m)
        weight = 1.0 / var_diff
        weighted_sum += weight * elo_estimate
        weight_total += weight

        per_match.append(
            {
                **m.as_dict(),
                "elo_diff": raw_diff,
                "elo_estimate": elo_estimate,
                "elo_estimate_ci95": [m.opponent_elo + lo_diff, m.opponent_elo + hi_diff],
                "weight": weight,
            }
        )

    if total_games == 0:
        return {
            "games": 0,
            "score": 0.5,
            "elo_estimate": None,
            "elo_estimate_ci95": [None, None],
            "per_match": per_match,
        }

    if weight_total <= 0.0:
        aggregate_elo = None
        aggregate_ci = [None, None]
    else:
        aggregate_elo = weighted_sum / weight_total
        aggregate_se = math.sqrt(1.0 / weight_total)
        aggregate_ci = [aggregate_elo - _Z95 * aggregate_se, aggregate_elo + _Z95 * aggregate_se]

    return {
        "games": total_games,
        "score": total_points / total_games,
        "elo_estimate": aggregate_elo,
        "elo_estimate_ci95": aggregate_ci,
        "per_match": per_match,
    }
