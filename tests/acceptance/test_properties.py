"""Свойства расчёта на случайных данных (Hypothesis): ловят то, чего нет в mini.json."""

from hypothesis import given
from hypothesis import strategies as st

from core.metrics import compute_share
from core.models import NormalizedFileChange, NormalizedMR
from core.trace import explain

lines = st.integers(min_value=0, max_value=10**9)
specs = st.lists(st.tuples(
    st.sampled_from(["ai_agent", "human", "unknown", None, "bot"]),
    st.sampled_from(["opened", "closed", "merged"]),
    st.lists(st.tuples(lines, lines), max_size=4),
), max_size=25)


def build(items):
    mrs, changes = [], []
    for iid, (actor, state, files) in enumerate(items, 1):
        mrs.append(NormalizedMR(1, iid, state, sum(a for a, _ in files),
                                sum(r for _, r in files), actor_type=actor))
        changes += [NormalizedFileChange(1, iid, f"f{n}.py", a, r)
                    for n, (a, r) in enumerate(files)]
    return mrs, changes


@given(specs)
def test_totals_match_naive_sum_and_shares_are_valid(items):
    mrs, _ = build(items)
    totals = compute_share(mrs)["totals"]
    merged = [i for i in items if i[1] == "merged"]
    whole = sum(a + r for _, _, files in merged for a, r in files)
    assert totals["churn_lines"] == whole
    assert sum(c["churn_lines"] for c in totals["categories"].values()) == whole
    values = [c["share"] for c in totals["categories"].values()]
    if whole:
        assert all(0 <= v <= 100 for v in values)
        assert abs(sum(values) - 100) < 1e-9
    else:
        assert values == [None] * 3


@given(specs, st.sampled_from(["M1", "M2", "M3"]))
def test_trace_numerators_add_up_to_denominator(items, metric):
    mrs, changes = build(items)
    traces = [explain(mrs, file_changes=changes, metric=metric, actor_type=c)
              for c in ("ai_agent", "human", "unknown")]
    assert sum(t["numerator"] for t in traces) == traces[0]["denominator"]
