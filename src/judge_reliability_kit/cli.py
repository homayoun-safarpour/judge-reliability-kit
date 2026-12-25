"""Command line entry point: judge-reliability-kit report ratings.json -o report.md"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .decompose import decompose
from .inspect_log import ratings_from_inspect
from .report import markdown_report


def _load(path: Path) -> tuple[dict, dict]:
    """Return the ratings, and the items that ``from-inspect`` left out."""
    with path.open(encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, dict):
        raise TypeError("input must be a JSON object: {item: {judge: [labels...]}}")
    # A panel may sit under a top-level "ratings" key beside text fields, as in
    # examples/ambiguous_item_fixture.json.
    nested = data.get("ratings")
    if isinstance(nested, dict) and nested and all(isinstance(v, dict) for v in nested.values()):
        left_out = data.get("left_out")
        return nested, left_out if isinstance(left_out, dict) else {}
    return data, {}


def _report(args: argparse.Namespace) -> int:
    ratings, left_out = _load(args.ratings)
    result = decompose(
        ratings,
        self_consistency_threshold=args.self_consistency_threshold,
        consensus_threshold=args.consensus_threshold,
    )
    first_pass = {labels[0] for per_item in ratings.values() for labels in per_item.values()}
    if len(first_pass) < 2:
        raise ValueError("only one label observed in the first pass; kappa undefined")
    md = markdown_report(result, title=args.title)
    if left_out:
        md += (
            f"\n## Left out\n\n{len(left_out)} of {len(left_out) + len(ratings)} items had no label "
            "from every judge and are not in the numbers above. If graders fail on hard "
            "items, the panel looks better than it is.\n"
        )
    if args.out:
        args.out.write_text(md, encoding="utf-8")
        print(f"wrote {args.out}")
    else:
        print(md)
    # Non-zero exit when the panel is not trustworthy, so CI can gate on it.
    return 0 if result.inter_judge_kappa >= 0.6 else 1


def _judge(text: str) -> tuple[str, list[str]]:
    judge, _, names = text.partition("=")
    scores = [name.strip() for name in names.split(",") if name.strip()]
    if not judge.strip() or not scores:
        raise argparse.ArgumentTypeError(f"expected NAME=score,score, got {text!r}")
    return judge.strip(), scores


def _from_inspect(args: argparse.Namespace) -> int:
    judges = None
    if args.judge:
        judges = dict(args.judge)
        if len(judges) != len(args.judge):
            raise ValueError("each judge can be named once")
    if args.out.exists() and args.out.samefile(args.log):
        raise ValueError("the output file is the log itself; choose another name")
    # json.loads finds the encoding itself: PowerShell writes UTF-16 with ">".
    found = ratings_from_inspect(json.loads(args.log.read_bytes()), judges)
    payload = {
        "ratings": found.ratings,
        "judges": found.judges,
        "left_out": found.left_out,
        "log_status": found.log_status,
    }
    args.out.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    for judge, names in found.judges.items():
        print(f"judge {judge}: {', '.join(names)}")
    print(f"{len(found.ratings)} items written to {args.out}, {len(found.left_out)} left out")
    if found.unused_scores:
        print(f"scores not used: {', '.join(found.unused_scores)}")
    if found.log_status != "success":
        print(f"warning: the log status is {found.log_status!r}, so samples may be missing")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="judge-reliability-kit",
        description=(
            "Decide whether an LLM judge panel can be trusted, and if not, "
            "whether to fix the rubric or the task."
        ),
    )
    sub = parser.add_subparsers(dest="command", required=True)

    rep = sub.add_parser("report", help="produce a reliability report")
    rep.add_argument("ratings", type=Path, help="JSON: {item_id: {judge_id: [label, label, ...]}}")
    rep.add_argument("-o", "--out", type=Path, default=None, help="write markdown here")
    rep.add_argument("--self-consistency-threshold", type=float, default=0.8)
    rep.add_argument("--consensus-threshold", type=float, default=0.6)
    rep.add_argument("--title", default="Judge panel reliability report")

    ins = sub.add_parser("from-inspect", help="write a ratings file from an Inspect eval log")
    ins.add_argument("log", type=Path, help="JSON log, or the output of: inspect log dump log.eval")
    ins.add_argument("-o", "--out", type=Path, required=True, help="write the ratings here")
    ins.add_argument(
        "--judge",
        action="append",
        type=_judge,
        metavar="NAME=score,score",
        help="the scores of one judge; repeat for each judge (default: found from the log)",
    )

    args = parser.parse_args(argv)

    run = {"report": _report, "from-inspect": _from_inspect}.get(args.command)
    if run is not None:
        try:
            return run(args)
        except (ValueError, TypeError, OSError) as exc:
            # json.JSONDecodeError and UnicodeDecodeError are ValueErrors.
            message = " ".join(str(exc).split())
            print(f"error: {message}", file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
