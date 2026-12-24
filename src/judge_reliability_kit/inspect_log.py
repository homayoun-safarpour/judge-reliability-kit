"""Read repeated judge scores from an Inspect eval log.

Inspect (https://inspect.aisi.org.uk) stores one score per scorer, per sample
and per epoch. Two things in a log look like repetition, and only one of them is:

* A **scorer listed more than once** grades the *same answer* again. That is a
  judge replicate, and it is what ``decompose`` needs.
* An **epoch** asks the model under test again, so each epoch holds a *different
  answer*. Reading epochs as replicates would blame the judge for the model's
  own variation. Here every (sample, epoch) pair is an item of its own.

The input is the JSON form of a log: a ``.json`` log, or the output of
``inspect log dump log.eval``. Inspect itself is not needed and is not imported.
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

__all__ = ["InspectRatings", "ratings_from_inspect"]

_HOW_TO = (
    "list each judge at least twice in the task, for example scorer=["
    'model_graded_qa(model="a"), model_graded_qa(model="a"), '
    'model_graded_qa(model="b"), model_graded_qa(model="b")], '
    "or name the scores of each judge with --judge NAME=score,score"
)


@dataclass
class InspectRatings:
    """Ratings for ``decompose``, and everything that was not used."""

    ratings: dict[str, dict[str, list]]
    judges: dict[str, list[str]]
    left_out: dict[str, str] = field(default_factory=dict)
    unused_scores: list[str] = field(default_factory=list)
    log_status: str = "success"


def _score_names(scorers: Sequence[Mapping]) -> list[str]:
    """The score name of each scorer, resolved as Inspect does it.

    Recorded names are reserved first. The others become ``name``, ``name1``,
    ``name2`` in the order of the scorers.
    """
    reserved = [s["score_name"] for s in scorers if s.get("score_name")]
    names: list[str] = []
    for scorer in scorers:
        base = scorer["name"].rsplit("/", 1)[-1]
        name, count = scorer.get("score_name") or base, 1
        while not scorer.get("score_name") and name in (*reserved, *names):
            name, count = f"{base}{count}", count + 1
        names.append(name)
    if len(set(names)) != len(names):
        raise ValueError("the log lists the same score name for two scorers")
    return names


def _group_judges(log: Mapping, known: Sequence[str]) -> dict[str, list[str]]:
    """Scores from one scorer function with equal arguments are one judge.

    ``eval.scorers`` keeps the function name and the arguments that were written.
    """
    groups: dict[tuple[str, str], list[str]] = {}
    scorers = log["eval"].get("scorers") or []
    for number, scorer in enumerate(scorers, start=1):
        if not isinstance(scorer, Mapping) or not isinstance(scorer.get("name"), str):
            raise TypeError(f"scorer {number} in the log has no name")
    for scorer, name in zip(scorers, _score_names(scorers), strict=True):
        options = json.dumps(scorer.get("options") or {}, sort_keys=True, default=str)
        groups.setdefault((scorer["name"], options), []).append(name)

    judges: dict[str, list[str]] = {}
    for (scorer_name, options), names in groups.items():
        if len(names) < 2:
            continue
        missing = [n for n in names if n not in known]
        if missing:
            raise ValueError(
                f"the log lists a scorer for {missing[0]!r}, but no sample has that score "
                f"(scores: {', '.join(known) or 'none'}); use --judge NAME=score,score"
            )
        model = json.loads(options).get("model")
        if isinstance(model, Mapping):  # get_model(...) is stored with its settings.
            model = model.get("model")
        label = model if isinstance(model, str) and model else scorer_name
        if label in judges:  # Same model, other scorer or arguments: another judge.
            label = f"{label} ({names[0]})"
        judges[label] = names
    return judges


def _label(score: object) -> tuple[str | float | None, str | None]:
    """Return (label, None), or (None, reason) when the score holds no label."""
    if not isinstance(score, Mapping) or "value" not in score:
        return None, "missing"
    value = score["value"]
    if value is None or (isinstance(value, float) and not math.isfinite(value)):
        return None, "unscored"
    if not isinstance(value, (str, int, float)):
        raise TypeError(
            "a score holds several values; only scorers with one value per sample can be read"
        )
    return value, None


def ratings_from_inspect(
    log: object, judges: Mapping[str, Sequence[str]] | None = None
) -> InspectRatings:
    """Turn an Inspect log (parsed JSON) into ``ratings[item][judge] -> labels``.

    ``judges`` maps a judge to the names of its scores. Without it, scores from
    the same scorer with equal arguments are taken as one judge. A sample without
    a label for every score of every judge is left out and listed in ``left_out``.
    """
    if not isinstance(log, Mapping) or not isinstance(log.get("eval"), Mapping) or "samples" not in log:
        raise ValueError(
            "not an Inspect log with samples: expected the JSON form "
            "(inspect log dump log.eval), not a log header"
        )
    samples = log["samples"] or []
    for number, sample in enumerate(samples, start=1):
        if not isinstance(sample, Mapping) or "id" not in sample:
            raise ValueError(f"sample {number} in the log has no id")
        if not isinstance(sample.get("scores") or {}, Mapping):
            raise TypeError(f"sample {number} in the log has no readable scores")
    known = list(dict.fromkeys(name for s in samples for name in (s.get("scores") or {})))

    if judges is None:
        chosen = _group_judges(log, known)
        if len(chosen) < 2:
            raise ValueError(
                f"found {len(chosen)} judge(s) with repeated scores in this log "
                f"(scores: {', '.join(known) or 'none'}); {_HOW_TO}"
            )
    else:
        chosen = {judge: list(names) for judge, names in judges.items()}
        flat = [n for names in chosen.values() for n in names]
        unknown = [n for n in flat if n not in known]
        if unknown:
            raise ValueError(f"no score named {unknown[0]!r} (scores: {', '.join(known) or 'none'})")
        if len(set(flat)) != len(flat):
            raise ValueError("a score can belong to one judge only, and only once")
        if len(chosen) < 2 or min(map(len, chosen.values())) < 2:
            raise ValueError("name at least two judges, each with at least two scores")

    many_epochs = len({s.get("epoch", 1) for s in samples}) > 1
    ratings: dict[str, dict[str, list]] = {}
    left_out: dict[str, str] = {}
    for sample in samples:
        item = str(sample["id"])
        if many_epochs:
            item += f" (epoch {sample.get('epoch', 1)})"
        if item in ratings or item in left_out:
            raise ValueError(f"sample {item!r} appears twice in the log")
        if sample.get("invalidation"):
            left_out[item] = "sample marked invalid"
            continue
        scores = sample.get("scores") or {}
        row: dict[str, list] = {}
        for judge, names in chosen.items():
            row[judge] = []
            for name in names:
                label, problem = _label(scores.get(name))
                if problem:
                    left_out.setdefault(item, f"{name}: {problem}")
                row[judge].append(label)
        if item not in left_out:
            ratings[item] = row
    if not ratings:
        raise ValueError(f"no sample has a label from every judge ({len(left_out)} left out)")

    used = {n for names in chosen.values() for n in names}
    return InspectRatings(
        ratings=ratings,
        judges=chosen,
        left_out=left_out,
        unused_scores=[n for n in known if n not in used],
        log_status=str(log.get("status", "unknown")),
    )
