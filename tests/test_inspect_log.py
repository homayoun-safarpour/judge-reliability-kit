"""The reader for Inspect eval logs.

Most logs here are built by hand. ``data/inspect_0_3_298.json`` was written by Inspect
0.3.298 with offline graders that sign each grade, then cut down to the fields we read.
"""

import json
import math
from pathlib import Path

import pytest

from judge_reliability_kit import decompose, ratings_from_inspect
from judge_reliability_kit.cli import main

QA = "model_graded_qa"


def _scorer(model=None, name=QA, score_name=None, **options):
    if model:
        options["model"] = model
    entry = {"name": name, "options": options, "metrics": [], "metadata": {}}
    return entry | ({"score_name": score_name} if score_name else {})


def _log(rows, scorers=None, status="success"):
    """rows: (id, epoch, {score name: value})."""
    if scorers is None:
        scorers = [_scorer("a"), _scorer("a"), _scorer("b"), _scorer("b")]
    samples = [
        {"id": i, "epoch": e, "scores": {n: {"value": v} for n, v in s.items()}} for i, e, s in rows
    ]
    return {"version": 2, "status": status, "eval": {"scorers": scorers}, "samples": samples}


def _row(a0, a1, b0, b1):
    return {QA: a0, f"{QA}1": a1, f"{QA}2": b0, f"{QA}3": b1}


def test_repeated_scorers_become_judges_with_replicates():
    found = ratings_from_inspect(_log([(1, 1, _row(*"CCII")), (2, 1, _row(*"CICC"))]))
    assert found.judges == {"a": [QA, f"{QA}1"], "b": [f"{QA}2", f"{QA}3"]}
    assert found.ratings == {
        "1": {"a": ["C", "C"], "b": ["I", "I"]},
        "2": {"a": ["C", "I"], "b": ["C", "C"]},
    }


def test_epochs_are_items_and_never_replicates():
    # The model answers differently in each epoch. Both judges are perfectly stable.
    log = _log([(1, 1, _row(*"CCCC")), (1, 2, _row(*"IIII")), (2, 1, _row(*"CCCC")), (2, 2, _row(*"IIII"))])
    found = ratings_from_inspect(log)
    assert list(found.ratings) == ["1 (epoch 1)", "1 (epoch 2)", "2 (epoch 1)", "2 (epoch 2)"]
    assert decompose(found.ratings).mean_self_consistency == 1.0


def test_two_judges_once_each_over_epochs_is_refused():
    log = _log(
        [(1, e, {QA: "C", f"{QA}1": "I"}) for e in (1, 2, 3)], scorers=[_scorer("a"), _scorer("b")]
    )
    with pytest.raises(ValueError, match=r"found 0 judge\(s\) with repeated scores"):
        ratings_from_inspect(log)


def test_task_that_names_its_scores():
    scorers = [
        _scorer("a", score_name="x1"),
        _scorer("a", score_name="x2"),
        _scorer("b", score_name="y1"),
        _scorer("b", score_name="y2"),
    ]
    log = _log([(1, 1, {"x1": "C", "x2": "C", "y1": "I", "y2": "I"})], scorers)
    assert ratings_from_inspect(log).judges == {"a": ["x1", "x2"], "b": ["y1", "y2"]}


def test_same_model_with_another_template_is_another_judge():
    scorers = [_scorer("a"), _scorer("a"), _scorer("a", template="t"), _scorer("a", template="t")]
    found = ratings_from_inspect(_log([(1, 1, _row(*"CCII"))], scorers))
    assert found.judges == {"a": [QA, f"{QA}1"], f"a ({QA}2)": [f"{QA}2", f"{QA}3"]}


def test_scorer_that_is_not_repeated_is_named_as_unused():
    scorers = [_scorer(name="match"), *(_scorer(m) for m in "aabb")]
    found = ratings_from_inspect(_log([(1, 1, {"match": "C", **_row(*"CCII")})], scorers))
    assert found.unused_scores == ["match"]
    assert set(found.judges) == {"a", "b"}


@pytest.mark.parametrize("value", [math.nan, None])
def test_unscored_sample_is_left_out_and_listed(value):
    found = ratings_from_inspect(_log([(1, 1, _row(*"CCII")), (2, 1, _row("C", value, "I", "I"))]))
    assert list(found.ratings) == ["1"]
    assert found.left_out == {"2": f"{QA}1: unscored"}


def test_missing_score_and_invalid_sample_are_left_out():
    log = _log([(1, 1, _row(*"CCII")), (2, 1, {QA: "C"}), (3, 1, _row(*"CCII"))])
    log["samples"][2]["invalidation"] = {"reason": "sandbox failed"}
    found = ratings_from_inspect(log)
    assert list(found.ratings) == ["1"]
    assert found.left_out == {"2": f"{QA}1: missing", "3": "sample marked invalid"}


def test_nothing_usable_is_refused():
    with pytest.raises(ValueError, match="no sample has a label from every judge"):
        ratings_from_inspect(_log([(1, 1, _row("C", None, "I", "I"))]))


def test_same_sample_twice_is_refused():
    with pytest.raises(ValueError, match="appears twice"):
        ratings_from_inspect(_log([(1, 1, _row(*"CCII")), ("1", 1, _row(*"CCII"))]))


def test_score_with_several_values_is_refused():
    with pytest.raises(TypeError, match="several values"):
        ratings_from_inspect(_log([(1, 1, _row({"x": 1}, "C", "I", "I"))]))


def test_scorer_list_that_does_not_match_the_scores_is_refused():
    with pytest.raises(ValueError, match="no sample has that score"):
        ratings_from_inspect(_log([(1, 1, {"other": "C"})]))


@pytest.mark.parametrize(
    ("judges", "message"),
    [
        ({"a": [QA, "nope"], "b": [f"{QA}2", f"{QA}3"]}, "no score named 'nope'"),
        ({"a": [QA, f"{QA}1"], "b": [f"{QA}1", f"{QA}2"]}, "one judge only"),
        ({"a": [QA], "b": [f"{QA}2", f"{QA}3"]}, "at least two scores"),
        ({"a": [QA, f"{QA}1"]}, "at least two judges"),
    ],
)
def test_wrong_judge_lists_are_refused(judges, message):
    with pytest.raises(ValueError, match=message):
        ratings_from_inspect(_log([(1, 1, _row(*"CCII"))]), judges)


@pytest.mark.parametrize("log", [[], {}, {"eval": {}}, {"samples": []}, {"eval": None, "samples": []}])
def test_other_json_is_refused(log):
    with pytest.raises(ValueError, match="not an Inspect log with samples"):
        ratings_from_inspect(log)


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "utf-16"])
def test_command_writes_a_file_that_report_accepts(tmp_path, capsys, encoding):
    log = tmp_path / "log.json"
    rows = [(i, 1, _row(*("CCII" if i % 2 else "IICC"))) for i in range(1, 7)]
    log.write_text(json.dumps(_log([*rows, (7, 1, _row("C", math.nan, "I", "I"))])), encoding=encoding)
    out = tmp_path / "ratings.json"
    assert main(["from-inspect", str(log), "-o", str(out)]) == 0
    printed = capsys.readouterr().out
    assert "6 items written" in printed
    assert "1 left out" in printed
    assert json.loads(out.read_text(encoding="utf-8"))["left_out"] == {"7": f"{QA}1: unscored"}
    assert main(["report", str(out)]) == 1
    assert "**Dominant cause of disagreement:** `rubric_underspecified`" in capsys.readouterr().out


def test_command_warns_about_a_log_that_did_not_finish(tmp_path, capsys):
    log = tmp_path / "log.json"
    log.write_text(json.dumps(_log([(1, 1, _row(*"CCII"))], status="cancelled")), encoding="utf-8")
    judges = ["--judge", f"x={QA},{QA}1", "--judge", f"y={QA}2,{QA}3"]
    assert main(["from-inspect", str(log), "-o", str(tmp_path / "r.json"), *judges]) == 0
    assert "'cancelled'" in capsys.readouterr().out


def test_command_error_is_one_line_and_writes_nothing(tmp_path, capsys):
    log = tmp_path / "log.json"
    log.write_text("{}", encoding="utf-8")
    out = tmp_path / "r.json"
    assert main(["from-inspect", str(log), "-o", str(out)]) == 1
    err = capsys.readouterr().err
    assert err.startswith("error: ")
    assert err.count("\n") == 1
    assert not out.exists()


def test_recorded_names_are_reserved_before_names_are_generated():
    # Inspect gives judge a "grade1" and "grade2" here, because "grade" is recorded for judge b.
    scorers = [
        _scorer("a", name="grade"),
        _scorer("a", name="grade"),
        _scorer("b", name="grade", score_name="grade"),
        _scorer("b", name="grade", score_name="b2"),
    ]
    log = _log([(1, 1, {"grade1": "C", "grade2": "C", "grade": "I", "b2": "I"})], scorers)
    assert ratings_from_inspect(log).ratings == {"1": {"a": ["C", "C"], "b": ["I", "I"]}}


def test_scorers_from_two_packages_are_two_judges():
    scorers = [_scorer(name=n) for n in ("accuracy/grade", "accuracy/grade", "safety/grade", "safety/grade")]
    names = ["grade", "grade1", "grade2", "grade3"]
    found = ratings_from_inspect(_log([(1, 1, dict(zip(names, "CCII", strict=True)))], scorers))
    assert found.judges == {"accuracy/grade": names[:2], "safety/grade": names[2:]}


def test_same_recorded_name_twice_is_refused():
    scorers = [_scorer("a", score_name="x"), _scorer("b", score_name="x")]
    with pytest.raises(ValueError, match="same score name"):
        ratings_from_inspect(_log([(1, 1, {"x": "C"})], scorers))


@pytest.mark.parametrize(
    ("broken", "message"),
    [
        ({"eval": {}, "samples": [None]}, "sample 1 in the log has no id"),
        ({"eval": {}, "samples": [{"id": 1, "scores": [1]}]}, "no readable scores"),
        ({"eval": {"scorers": [{}]}, "samples": []}, "scorer 1 in the log has no name"),
    ],
)
def test_broken_log_gives_one_error_line(tmp_path, capsys, broken, message):
    log = tmp_path / "log.json"
    log.write_text(json.dumps(broken), encoding="utf-8")
    assert main(["from-inspect", str(log), "-o", str(tmp_path / "r.json")]) == 1
    assert message in capsys.readouterr().err


def test_command_does_not_overwrite_the_log(tmp_path, capsys):
    log = tmp_path / "log.json"
    text = json.dumps(_log([(1, 1, _row(*"CCII"))]))
    log.write_text(text, encoding="utf-8")
    assert main(["from-inspect", str(log), "-o", str(log)]) == 1
    assert "log itself" in capsys.readouterr().err
    assert log.read_text(encoding="utf-8") == text


def test_report_says_that_items_were_left_out(tmp_path, capsys):
    log = tmp_path / "log.json"
    rows = [(1, 1, _row(*"CCCC")), (2, 1, _row(*"IIII")), (3, 1, _row("C", None, "I", "I"))]
    log.write_text(json.dumps(_log(rows)), encoding="utf-8")
    out = tmp_path / "r.json"
    assert main(["from-inspect", str(log), "-o", str(out)]) == 0
    capsys.readouterr()
    assert main(["report", str(out)]) == 0
    assert "1 of 3 items had no label" in capsys.readouterr().out


def test_model_given_as_an_object_is_named_by_its_model():
    settings = {"config": {}, "base_url": None, "model_args": {}}
    scorers = [_scorer({"model": m, **settings}) for m in ("p/a", "p/a", "p/b", "p/b")]
    assert set(ratings_from_inspect(_log([(1, 1, _row(*"CCII"))], scorers)).judges) == {"p/a", "p/b"}


def test_log_written_by_inspect_gives_every_grade_to_the_judge_that_signed_it():
    path = Path(__file__).parent / "data" / "inspect_0_3_298.json"
    log = json.loads(path.read_text(encoding="utf-8"))
    found = ratings_from_inspect(log)
    assert set(found.judges) == {"fake/coin", "fake/odd_c", "fake/always_c"}
    assert len(found.ratings) == 12  # 6 samples, 2 epochs
    assert found.unused_scores == ["match"]
    for sample in log["samples"]:
        for judge, names in found.judges.items():
            for name in names:
                assert f"signed {judge}." in sample["scores"][name]["explanation"]
    result = decompose(found.ratings)
    assert result.intra_judge_agreement["fake/coin"] == 0.0
    assert result.intra_judge_agreement["fake/odd_c"] == 1.0
