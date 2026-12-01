"""End-to-end tests through the Flask test client with a throwaway SQLite DB."""

import os
import sys
import tempfile

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import create_app  # noqa: E402
from app import db  # noqa: E402


@pytest.fixture()
def app():
    tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    tmp.close()
    application = create_app(database_path=tmp.name)
    application.config.update(TESTING=True)
    yield application
    os.unlink(tmp.name)


@pytest.fixture()
def client(app):
    return app.test_client()


def _create_manuscript(client, n_points=4):
    resp = client.post("/manuscripts/new", data={
        "name": "测试讲义", "n_points": str(n_points),
    }, follow_redirects=True)
    assert resp.status_code == 200
    # The new manuscript is the only one, its id is 1.
    return 1


def _add_series(client, ms_id, names):
    for name in names:
        resp = client.post(f"/manuscripts/{ms_id}/series",
                           data={"name": name}, follow_redirects=True)
        assert resp.status_code == 200


def _add_chart(client, ms_id, name):
    resp = client.post(f"/manuscripts/{ms_id}/charts",
                       data={"name": name}, follow_redirects=True)
    assert resp.status_code == 200


def _save_chart(client, chart_id, values_by_sid):
    return client.post(f"/charts/{chart_id}", data=values_by_sid,
                       follow_redirects=True)


def _proof(client, ms_id):
    return client.post(f"/manuscripts/{ms_id}/proof", follow_redirects=True)


def _approve(client, chart_id):
    return client.post(f"/charts/{chart_id}/approve", follow_redirects=True)


def test_full_flow_minimal_extraction_and_svg(app, client):
    ms_id = _create_manuscript(client, n_points=5)
    _add_series(client, ms_id, ["甲", "乙", "丙", "丁"])
    _add_chart(client, ms_id, "图1")
    # Four lines all meeting at one middle point (K4 touch graph).
    _save_chart(client, 1, {
        "y_1": "1 3 2 4 5", "y_2": "5 4 2 3 1",
        "y_3": "2 5 2 1 4", "y_4": "4 2 2 5 3",
    })
    resp = _proof(client, ms_id)
    assert "校样完成" in resp.get_data(as_text=True)
    with db.get_conn(app.db_path()) as conn:
        proof = db.current_proof(conn, ms_id)
        assert len(proof["extracted"]) == 1
        kept = [s for s in (1, 2, 3, 4) if s not in proof["extracted"]]
        styles = {proof["styles"][str(s)] for s in kept}
        assert styles == {"solid", "dashed", "dotted"}
    # Preview contains SVG and a legend.
    body = resp.get_data(as_text=True)
    assert "<svg" in body and "拆出" in body


def test_cross_chart_style_consistency(app, client):
    ms_id = _create_manuscript(client, n_points=2)
    _add_series(client, ms_id, ["A", "B", "C"])
    _add_chart(client, ms_id, "图1")
    _add_chart(client, ms_id, "图2")
    # Chart 1: A-B touch; chart 2: A-C touch.
    _save_chart(client, 1, {"y_1": "0 1", "y_2": "1 0"})
    _save_chart(client, 2, {"y_1": "0 1", "y_3": "1 0"})
    _proof(client, ms_id)
    with db.get_conn(app.db_path()) as conn:
        proof = db.current_proof(conn, ms_id)
        assert proof["extracted"] == []
        s1, s2, s3 = (proof["styles"]["1"], proof["styles"]["2"],
                      proof["styles"]["3"])
        assert s1 != s2 and s1 != s3


def test_approve_freezes_and_signed_chart_cannot_be_edited(app, client):
    ms_id = _create_manuscript(client, n_points=2)
    _add_series(client, ms_id, ["A", "B"])
    _add_chart(client, ms_id, "图1")
    _save_chart(client, 1, {"y_1": "0 1", "y_2": "1 0"})
    _proof(client, ms_id)
    resp = _approve(client, 1)
    assert "已签样" in resp.get_data(as_text=True)
    with db.get_conn(app.db_path()) as conn:
        frozen = db.freeze_map(conn, ms_id)
        assert set(frozen) == {1, 2}
        assert all(f["extracted"] is False for f in frozen.values())
    # Editing an approved chart is refused and data unchanged.
    resp = _save_chart(client, 1, {"y_1": "9 9", "y_2": "9 9"})
    assert "已签样" in resp.get_data(as_text=True)
    with db.get_conn(app.db_path()) as conn:
        assert db.chart_values(conn, 1) == {1: [0, 1], 2: [1, 0]}


def test_replace_unsigned_chart_conflict_keeps_previous_proof(app, client):
    ms_id = _create_manuscript(client, n_points=5)
    _add_series(client, ms_id, ["甲", "乙", "丙", "丁"])
    _add_chart(client, ms_id, "图1")
    _add_chart(client, ms_id, "图2")
    # Chart 1 is a 3-colourable touch graph (triangle among 甲/乙/丙),
    # no extraction needed. 丁 is present but conflict-free.
    _save_chart(client, 1, {
        "y_1": "1 3 2 4 5", "y_2": "5 4 2 3 1", "y_3": "2 5 2 1 4",
        "y_4": "9 8 7 6 5",
    })
    # Chart 2 initially harmless (no conflicts).
    _save_chart(client, 2, {"y_1": "0 0 0 0 0", "y_2": "5 5 5 5 5"})
    _proof(client, ms_id)
    with db.get_conn(app.db_path()) as conn:
        first_proof = db.current_proof(conn, ms_id)
        first_id = first_proof["id"]
        assert first_proof["extracted"] == []
    # Sign chart 1 -> all four series are frozen non-extracted with styles.
    _approve(client, 1)

    # Replace the still-unsigned chart 2 with a K4 touch graph: the four
    # frozen non-extracted series cannot be re-coloured in three styles
    # -> conflict; the old proof must remain current.
    _save_chart(client, 2, {
        "y_1": "1 3 2 4 5", "y_2": "5 4 2 3 1",
        "y_3": "2 5 2 1 4", "y_4": "4 2 2 5 3",
    })
    resp = _proof(client, ms_id)
    body = resp.get_data(as_text=True)
    assert "排不开" in body and "冲突" in body
    with db.get_conn(app.db_path()) as conn:
        current = db.current_proof(conn, ms_id)
        assert current["id"] == first_id  # previous proof retained
        conflict = db.latest_conflict(conn, ms_id)
        assert conflict["conflicts"]
        named = conflict["conflicts"][0]
        # The conflicting edges are aggregated across charts; the report must
        # name the replaced unsigned chart 2 (and may also name signed chart 1).
        assert "图2" in named["chart_names"]
        assert set(named["series_names"]) == {"甲", "乙", "丙", "丁"}
        assert set(named["series"]) == {1, 2, 3, 4}


def test_replace_unsigned_chart_coincident_conflict(app, client):
    ms_id = _create_manuscript(client, n_points=3)
    _add_series(client, ms_id, ["甲", "乙"])
    _add_chart(client, ms_id, "图1")
    _add_chart(client, ms_id, "图2")
    # Chart 1 keeps the two series separate; after sign-off both are frozen
    # non-extracted.
    _save_chart(client, 1, {"y_1": "0 1 2", "y_2": "2 1 0"})
    _save_chart(client, 2, {"y_1": "0 0 0"})
    _proof(client, ms_id)
    with db.get_conn(app.db_path()) as conn:
        first_id = db.current_proof(conn, ms_id)["id"]
    _approve(client, 1)

    # Replace unsigned chart 2 so the two frozen-kept series share a segment.
    _save_chart(client, 2, {"y_1": "1 2 3", "y_2": "1 2 9"})
    resp = _proof(client, ms_id)
    assert "排不开" in resp.get_data(as_text=True)
    with db.get_conn(app.db_path()) as conn:
        assert db.current_proof(conn, ms_id)["id"] == first_id
        conflict = db.latest_conflict(conn, ms_id)
        assert conflict["conflicts"][0]["kind"] == "coincident"
        assert conflict["conflicts"][0]["chart_names"] == ["图2"]


def test_page_renders_for_series_added_after_proof(app, client):
    ms_id = _create_manuscript(client, n_points=2)
    _add_series(client, ms_id, ["A", "B"])
    _add_chart(client, ms_id, "图1")
    _save_chart(client, 1, {"y_1": "0 1", "y_2": "1 0"})
    _proof(client, ms_id)
    # Add a new series and put it on the chart without re-running the proof.
    _add_series(client, ms_id, ["C"])
    _save_chart(client, 1, {"y_1": "0 1", "y_2": "1 0", "y_3": "2 2"})
    resp = client.get(f"/manuscripts/{ms_id}")
    assert resp.status_code == 200
    body = resp.get_data(as_text=True)
    assert "<svg" in body and "重新校样" in body


def test_successful_reproof_clears_stale_conflict(app, client):
    ms_id = _create_manuscript(client, n_points=5)
    _add_series(client, ms_id, ["甲", "乙", "丙", "丁"])
    _add_chart(client, ms_id, "图1")
    _add_chart(client, ms_id, "图2")
    # Triangle + conflict-free fourth line: all kept after proof.
    _save_chart(client, 1, {
        "y_1": "1 3 2 4 5", "y_2": "5 4 2 3 1", "y_3": "2 5 2 1 4",
        "y_4": "9 8 7 6 5",
    })
    _save_chart(client, 2, {"y_1": "0 0 0 0 0"})
    _proof(client, ms_id)
    _approve(client, 1)
    # Replacement makes it unsolvable -> active conflict, old proof kept.
    _save_chart(client, 2, {
        "y_1": "1 3 2 4 5", "y_2": "5 4 2 3 1",
        "y_3": "2 5 2 1 4", "y_4": "4 2 2 5 3",
    })
    resp = _proof(client, ms_id)
    assert "排不开" in resp.get_data(as_text=True)
    with db.get_conn(app.db_path()) as conn:
        assert db.latest_conflict(conn, ms_id) is not None
    # Fix the unsigned chart so reproof succeeds -> conflict must go inactive.
    _save_chart(client, 2, {"y_1": "0 0 0 0 0", "y_2": "9 9 9 9 9"})
    resp = _proof(client, ms_id)
    assert "校样完成" in resp.get_data(as_text=True)
    assert "排不开" not in resp.get_data(as_text=True)
    with db.get_conn(app.db_path()) as conn:
        assert db.latest_conflict(conn, ms_id) is None


def test_reproof_succeeds_after_unsigned_chart_fixed(app, client):
    ms_id = _create_manuscript(client, n_points=2)
    _add_series(client, ms_id, ["A", "B", "C"])
    _add_chart(client, ms_id, "图1")
    _add_chart(client, ms_id, "图2")
    _save_chart(client, 1, {"y_1": "0 1", "y_2": "1 0"})
    _save_chart(client, 2, {"y_1": "0 1"})
    _proof(client, ms_id)
    with db.get_conn(app.db_path()) as conn:
        first_id = db.current_proof(conn, ms_id)["id"]
    # Add a third touching series in chart 2 (still 3-colourable, no freeze).
    _save_chart(client, 2, {"y_1": "0 1", "y_2": "1 0", "y_3": "1 1"})
    resp = _proof(client, ms_id)
    assert "校样完成" in resp.get_data(as_text=True)
    with db.get_conn(app.db_path()) as conn:
        new_proof = db.current_proof(conn, ms_id)
        assert new_proof["id"] != first_id
        assert new_proof["extracted"] == []


def test_input_validation_bad_count_and_non_integer(app, client):
    ms_id = _create_manuscript(client, n_points=3)
    _add_series(client, ms_id, ["A"])
    _add_chart(client, ms_id, "图1")
    resp = _save_chart(client, 1, {"y_1": "1 2"})  # only 2 of 3 values
    assert "需要 3 个整数纵值" in resp.get_data(as_text=True)
    resp = _save_chart(client, 1, {"y_1": "1 2 x"})
    assert "纵值必须是整数" in resp.get_data(as_text=True)


def test_manuscript_limits_enforced(app, client):
    ms_id = _create_manuscript(client)
    for i in range(10):
        _add_series(client, ms_id, f"S{i}")
    resp = client.post(f"/manuscripts/{ms_id}/series",
                       data={"name": "overflow"}, follow_redirects=True)
    assert "最多 10 个系列" in resp.get_data(as_text=True)
    for i in range(4):
        _add_chart(client, ms_id, f"图{i}")
    resp = client.post(f"/manuscripts/{ms_id}/charts",
                       data={"name": "第五图"}, follow_redirects=True)
    assert "最多 4 张图" in resp.get_data(as_text=True)
