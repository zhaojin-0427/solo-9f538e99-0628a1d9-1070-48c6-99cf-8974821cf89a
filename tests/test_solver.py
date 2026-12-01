"""Unit tests for the geometric conflict detection and solver."""

import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.solver import (
    COINCIDENT, LINE_STYLES, TOUCH, build_edges, pair_relation, solve,
)


def test_pair_relation_none():
    assert pair_relation([0, 1, 2], [3, 4, 5]) is None


def test_pair_relation_cross_inside_interval():
    # signs flip across an interval but no shared point
    assert pair_relation([0, 2], [2, 0]) == TOUCH


def test_pair_relation_touch_at_point():
    assert pair_relation([1, 2, 3], [0, 2, 4]) == TOUCH


def test_pair_relation_coincident_segment():
    assert pair_relation([1, 2, 3], [1, 2, 9]) == COINCIDENT


def test_pair_relation_single_point_touch():
    assert pair_relation([5], [5]) == TOUCH


def test_three_series_touch_needs_three_styles_no_extraction():
    charts = {1: {1: [1, 2, 3], 2: [3, 2, 1], 3: [2, 2, 2]}}
    result = solve(charts, [1, 2, 3])
    assert result["ok"]
    assert result["extracted"] == []
    styles = set(result["styles"].values())
    assert len(styles) == 3


def test_four_mutually_touching_requires_one_extraction():
    # Four lines all meeting at one middle point -> K4 touch graph,
    # with no coincident segments (all other abscissae differ per series).
    charts = {1: {
        1: [1, 3, 2, 4, 5],
        2: [5, 4, 2, 3, 1],
        3: [2, 5, 2, 1, 4],
        4: [4, 2, 2, 5, 3],
    }}
    result = solve(charts, [1, 2, 3, 4])
    assert result["ok"]
    assert len(result["extracted"]) == 1
    remaining = [s for s in (1, 2, 3, 4) if s not in result["extracted"]]
    styles = [result["styles"][s] for s in remaining]
    assert len(set(styles)) == 3  # all distinct among the kept three


def test_coincident_segment_forces_extraction():
    charts = {1: {1: [1, 2, 3, 4], 2: [1, 2, 3, 0]}}
    result = solve(charts, [1, 2])
    assert result["ok"]
    assert len(result["extracted"]) == 1
    assert set(result["extracted"]) <= {1, 2}


def test_global_style_consistency_across_charts():
    # Series 1 and 2 touch in chart A; 1 and 3 touch in chart B.
    # A single global style assignment must satisfy both edges.
    charts = {
        1: {1: [0, 1], 2: [1, 0]},
        2: {1: [0, 1], 3: [1, 0], 2: [5, 5]},
    }
    result = solve(charts, [1, 2, 3])
    assert result["ok"]
    assert result["extracted"] == []
    st = result["styles"]
    assert st[1] != st[2]
    assert st[1] != st[3]


def test_frozen_style_respected():
    charts = {1: {1: [0, 1], 2: [1, 0]}}
    frozen = {1: {"extracted": False, "style": "dotted"}}
    result = solve(charts, [1, 2], frozen)
    assert result["ok"]
    assert result["styles"][1] == "dotted"
    assert result["styles"][2] != "dotted"


def test_frozen_extraction_kept():
    charts = {1: {1: [1, 2], 2: [1, 2]}}
    frozen = {2: {"extracted": True, "style": "solid"}}
    result = solve(charts, [1, 2], frozen)
    assert result["ok"]
    assert result["extracted"] == [2]


def test_conflict_when_frozen_kept_series_form_k4():
    charts = {1: {
        1: [1, 3, 2, 4, 5], 2: [5, 4, 2, 3, 1],
        3: [2, 5, 2, 1, 4], 4: [4, 2, 2, 5, 3],
    }}
    frozen = {
        sid: {"extracted": False, "style": None}
        for sid in (1, 2, 3, 4)
    }
    result = solve(charts, [1, 2, 3, 4], frozen)
    assert not result["ok"]
    assert result["conflicts"]
    assert result["conflicts"][0]["kind"] == TOUCH
    assert set(result["conflicts"][0]["series"]) == {1, 2, 3, 4}
    assert result["conflicts"][0]["chart_ids"] == [1]


def test_conflict_coincident_both_frozen_kept():
    charts = {1: {1: [1, 2, 3], 2: [1, 2, 3]}}
    frozen = {
        1: {"extracted": False, "style": "solid"},
        2: {"extracted": False, "style": "dashed"},
    }
    result = solve(charts, [1, 2], frozen)
    assert not result["ok"]
    assert result["conflicts"][0]["kind"] == COINCIDENT


def test_build_edges_records_chart_ids():
    charts = {
        7: {1: [0, 1], 2: [1, 0]},
        8: {1: [0, 1], 2: [1, 0]},
    }
    edges = build_edges(charts)
    assert edges[TOUCH][frozenset((1, 2))] == {7, 8}


def test_only_three_line_styles():
    assert LINE_STYLES == ("solid", "dashed", "dotted")
