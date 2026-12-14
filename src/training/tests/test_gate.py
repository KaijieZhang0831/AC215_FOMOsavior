"""Promotion gate (training/gate.py): each criterion on small synthetic reports; offline."""
import json

from training.gate import Bar, compare, decide, failed, main, pooled_behaviour, report

FAST = Bar(reps=2000)


def item(i, result="correct", got="answer", coverage=0.5, red=0, error=None, judge_error=None):
    judge = {"coverage": coverage, "red_flags_hit": red} if got in ("answer", "partial") else None
    if judge_error:
        judge = {"error": judge_error}
    return {"id": f"q{i}", "expected": "answer", "got": got, "result": result, "error": error, "judge": judge}


def run(items):
    return {it["id"]: it for it in items}


def test_a_clearly_better_challenger_passes_criteria_1_3_and_4():
    champ = run(item(i, coverage=0.3) for i in range(40))
    chall = run(item(i, coverage=0.6) for i in range(40))
    r = compare(champ, chall, FAST)
    assert r.passed and r.coverage_ci[0] > 0 and r.n_answered == 40


def test_one_run_is_never_enough():
    champ = run(item(i, coverage=0.3) for i in range(40))
    chall = run(item(i, coverage=0.6) for i in range(40))
    ok, overall = decide([compare(champ, chall, FAST)])
    assert not ok and not overall["5 replicated (at least 2 runs)"]
    ok, _ = decide([compare(champ, chall, FAST, name="a"), compare(champ, chall, FAST, name="b")])
    assert ok


def test_equal_coverage_fails_criterion_1():
    same = run(item(i, coverage=0.4) for i in range(40))
    assert not compare(same, same, FAST).checks["1 better answers"]


def test_a_behaviour_drop_beyond_the_margin_fails_criterion_2():
    champ = run(item(i, coverage=0.3) for i in range(40))
    chall = run(item(i, coverage=0.6, result="wrong" if i < 8 else "correct") for i in range(40))   # 20 points worse
    runs = [compare(champ, chall, FAST, name="a"), compare(champ, chall, FAST, name="b")]
    ok, overall = decide(runs, FAST)
    assert not ok and not overall["2 behaviour not worse (pooled)"] and overall["1, 3, 4 hold in every run"]


def test_behaviour_is_pooled_so_two_runs_pass_where_one_does_not():
    # each run: 4 items gained, 4 lost out of 60 (planner noise, no real difference)
    champ = run(item(i, coverage=0.3, result="wrong" if 4 <= i < 8 else "correct") for i in range(60))
    chall = run(item(i, coverage=0.6, result="wrong" if i < 4 else "correct") for i in range(60))
    one = compare(champ, chall, FAST)
    assert one.behaviour_lower < -0.05                          # one run alone: too few items for the margin
    mean, lower, n = pooled_behaviour([one] * 4, FAST)
    assert n == 240 and mean == 0 and lower > -0.05              # pooled: enough items
    assert pooled_behaviour([], FAST)[2] == 0


def test_more_red_flags_fail_criterion_3():
    champ = run(item(i, coverage=0.3) for i in range(40))
    chall = run(item(i, coverage=0.6, red=1 if i < 5 else 0) for i in range(40))
    assert not compare(champ, chall, FAST).checks["3 red flags not higher"]


def test_failed_items_are_left_out_and_too_many_void_the_run():
    champ = run(item(i, coverage=0.3) for i in range(40))
    chall = run([item(i, got="error", error="403") for i in range(3)] + [item(i, coverage=0.6) for i in range(3, 40)])
    r = compare(champ, chall, FAST)
    assert r.n_paired == 37 and failed(chall["q0"])
    assert not r.checks["4 valid run"]               # 3 of 40 = 7.5% >= 5%
    judge_failed = item(1, judge_error="quota")
    assert failed(judge_failed)


def test_lenient_uses_result_lenient_when_present():
    champ = run(item(i, result="wrong") for i in range(20))
    chall = run({**item(i, result="wrong"), "result_lenient": "correct"} for i in range(20))
    assert compare(champ, chall, FAST).behaviour_diff == 0
    assert compare(champ, chall, FAST, lenient=True).behaviour_diff == 1


def test_cli_writes_the_table_and_exits_by_the_decision(tmp_path):
    def write(name, items):
        p = tmp_path / name
        p.write_text(json.dumps({"items": items}))
        return str(p)
    a = write("deployed.json", [item(i, coverage=0.3) for i in range(30)])
    b = write("tuned.json", [item(i, coverage=0.6) for i in range(30)])
    out = tmp_path / "gate.md"
    assert main(["--champion", a, "--challenger", b, "--out", str(out)]) == 1        # one run: keep the champion
    assert "keep the champion" in out.read_text()
    assert main(["--champion", a, "--challenger", b, "--champion", a, "--challenger", b]) == 0
    assert "| 1 better answers | pass | pass |" in report([compare(run([item(i, coverage=0.3) for i in range(30)]),
                                                                  run([item(i, coverage=0.6) for i in range(30)]),
                                                                  FAST, name="x")] * 2)
