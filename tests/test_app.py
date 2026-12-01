"""End-to-end tests through the Flask test client with a throwaway SQLite DB."""

import json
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


# ---------------------------------------------------------------------
# Regression tests for the manuscript-page fixes:
#   * preview renders the LAST SUCCESSFUL proof's snapshot, never new entries;
#   * sign-off requires entry values to match that snapshot;
#   * signing a chart freezes only the series appearing in that chart;
#   * failed re-proofs keep the old preview but other unchanged charts still
#     sign; legacy DB mis-locks are repaired on startup;
#   * proofs without a stored y-value snapshot demand re-proofing.
# ---------------------------------------------------------------------

def _chart_value_map(conn, chart_id):
    return db.chart_values(conn, chart_id)


def test_approve_rejects_chart_whose_entered_values_drifted(app, client):
    """Old bug: after swapping a chart the old proof's numbering previewed the
    NEW y-values and the TA could still sign the chart off."""
    ms_id = _create_manuscript(client, n_points=2)
    _add_series(client, ms_id, ["A", "B", "C"])
    _add_chart(client, ms_id, "图1")
    _save_chart(client, 1, {"y_1": "0 1", "y_2": "1 0"})
    _proof(client, ms_id)
    # Replace the chart data but do NOT re-proof.
    _save_chart(client, 1, {"y_1": "0 1", "y_2": "2 1", "y_3": "1 0"})
    resp = _approve(client, 1)
    body = resp.get_data(as_text=True)
    assert "不一致" in body
    with db.get_conn(app.db_path()) as conn:
        assert not db.is_chart_approved(conn, 1)
        # The entry area keeps the newly typed values (editing can resume).
        assert _chart_value_map(conn, 1) == {1: [0, 1], 2: [2, 1], 3: [1, 0]}
        proof = db.current_proof(conn, ms_id)
        # The preview snapshot still holds the values as they were at proof time.
        assert proof["chart_values"]["1"] == {
            "1": [0, 1], "2": [1, 0],
        }
    # The page explains the mismatch and offers no active sign-off button.
    page = client.get(f"/manuscripts/{ms_id}").get_data(as_text=True)
    assert "录入纵值与当前校样预览不一致" in page
    assert "disabled" in page
    # Once a successful re-proof covers the new data, signing works again.
    _proof(client, ms_id)
    resp = _approve(client, 1)
    assert "已签样" in resp.get_data(as_text=True)
    with db.get_conn(app.db_path()) as conn:
        assert db.is_chart_approved(conn, 1)


def test_failed_reproof_keeps_preview_but_unchanged_chart_still_signs(app, client):
    """A changed chart that cannot be re-arranged must not block sign-off of
    other, unchanged charts; the preview keeps the last successful proof."""
    ms_id = _create_manuscript(client, n_points=5)
    _add_series(client, ms_id, ["甲", "乙", "丙", "丁"])
    _add_chart(client, ms_id, "图1")
    _add_chart(client, ms_id, "图2")
    # Chart 1: triangle among 甲/乙/丙, 丁 conflict-free; no extraction needed.
    _save_chart(client, 1, {
        "y_1": "1 3 2 4 5", "y_2": "5 4 2 3 1", "y_3": "2 5 2 1 4",
        "y_4": "9 8 7 6 5",
    })
    # Chart 2 is harmless and only carries 丁 initially.
    _save_chart(client, 2, {"y_4": "1 2 3 4 5"})
    _proof(client, ms_id)
    with db.get_conn(app.db_path()) as conn:
        first_id = db.current_proof(conn, ms_id)["id"]
    # Sign chart 1: only the series drawn in it (all four) are frozen, and
    # freeze rows for chart 1 must not leak into any other chart.
    resp = _approve(client, 1)
    assert "已签样" in resp.get_data(as_text=True)
    with db.get_conn(app.db_path()) as conn:
        assert set(db.freeze_map(conn, ms_id)) == {1, 2, 3, 4}
        chart1_frozen = [
            r["series_id"] for r in conn.execute(
                "SELECT series_id FROM chart_freeze WHERE chart_id = 1 ORDER BY series_id"
            )
        ]
        assert chart1_frozen == [1, 2, 3, 4]
        assert conn.execute(
            "SELECT 1 FROM chart_freeze WHERE chart_id = 2 LIMIT 1"
        ).fetchone() is None

    # Replace the still-unsigned chart 2 with a K4 over all four frozen-kept
    # series: re-proof fails and the previous proof remains the preview.
    _save_chart(client, 2, {
        "y_1": "1 3 2 4 5", "y_2": "5 4 2 3 1",
        "y_3": "2 5 2 1 4", "y_4": "4 2 2 5 3",
    })
    resp = _proof(client, ms_id)
    body = resp.get_data(as_text=True)
    assert "排不开" in body
    with db.get_conn(app.db_path()) as conn:
        assert db.current_proof(conn, ms_id)["id"] == first_id
        conflict = db.latest_conflict(conn, ms_id)
        assert conflict["conflicts"]
        # The new-draft conflict names the replaced unsigned chart 2.
        assert "图2" in conflict["conflicts"][0]["chart_names"]

    # The changed chart 2 cannot be signed: entry no longer matches the
    # retained proof snapshot. The POST is refused and no freeze is written.
    resp = _approve(client, 2)
    assert "不一致" in resp.get_data(as_text=True)
    with db.get_conn(app.db_path()) as conn:
        assert not db.is_chart_approved(conn, 2)
        # Newly typed values remain in the entry area for continued editing.
        assert db.chart_values(conn, 2) == {
            1: [1, 3, 2, 4, 5], 2: [5, 4, 2, 3, 1],
            3: [2, 5, 2, 1, 4], 4: [4, 2, 2, 5, 3],
        }

    # Restore chart 2 to its proof-time values (still no successful re-proof
    # in between, so the retained proof stays current). It now matches the
    # preview snapshot again and signs even though the earlier re-proof failed.
    _save_chart(client, 2, {"y_4": "1 2 3 4 5"})
    resp = _approve(client, 2)
    assert "已签样" in resp.get_data(as_text=True)
    with db.get_conn(app.db_path()) as conn:
        assert db.is_chart_approved(conn, 2)
        # Signing chart 2 freezes only 丁 -- no phantom locks on 甲/乙/丙.
        chart2_frozen = [
            r["series_id"] for r in conn.execute(
                "SELECT series_id FROM chart_freeze WHERE chart_id = 2 ORDER BY series_id"
            )
        ]
        assert chart2_frozen == [4]

    page = client.get(f"/manuscripts/{ms_id}").get_data(as_text=True)
    assert f"校样 #{first_id}" in page  # retained preview still rendered


def test_signing_chart_freezes_only_series_present_in_that_chart(app, client):
    """Old bug: approving one chart locked manuscript-wide series that were
    never drawn in it, which could make later re-proofs falsely unsolvable."""
    ms_id = _create_manuscript(client, n_points=2)
    _add_series(client, ms_id, ["A", "B", "C", "D"])
    _add_chart(client, ms_id, "图1")
    _add_chart(client, ms_id, "图2")
    _save_chart(client, 1, {"y_1": "0 1", "y_2": "1 0"})
    _save_chart(client, 2, {"y_3": "0 1", "y_4": "1 0"})
    _proof(client, ms_id)
    _approve(client, 1)
    with db.get_conn(app.db_path()) as conn:
        assert set(db.freeze_map(conn, ms_id)) == {1, 2}
        rows = conn.execute(
            "SELECT series_id FROM chart_freeze WHERE chart_id = 1 ORDER BY series_id"
        ).fetchall()
        assert [r["series_id"] for r in rows] == [1, 2]

    # The unsigned series stay free: adding a K4 over 丙/丁 plus two fresh
    # touching lines must remain solvable (extract one), instead of failing
    # because of phantom locks.
    _save_chart(client, 2, {
        "y_1": "1 3", "y_2": "5 4", "y_3": "2 5", "y_4": "4 2",
    })
    resp = _proof(client, ms_id)
    assert "校样完成" in resp.get_data(as_text=True)
    with db.get_conn(app.db_path()) as conn:
        proof = db.current_proof(conn, ms_id)
        # Frozen 甲/乙 remain non-extracted; extraction happens among free ids.
        assert not ({1, 2} & set(proof["extracted"]))


def test_startup_migration_repairs_legacy_over_broad_freezes(app, client):
    """Old DB volumes may contain freeze rows for series absent from the
    signed chart; re-opening the app must remove exactly those mis-locks."""
    ms_id = _create_manuscript(client, n_points=2)
    _add_series(client, ms_id, ["A", "B", "C"])
    _add_chart(client, ms_id, "图1")
    # Chart 1 contains only series 1 and 2.
    _save_chart(client, 1, {"y_1": "0 1", "y_2": "1 0"})
    _proof(client, ms_id)
    path = app.db_path()
    with db.get_conn(path) as conn:
        proof_id = db.current_proof(conn, ms_id)["id"]
        # Simulate the legacy bug: freeze all three series on signing chart 1.
        for sid, style in ((1, "solid"), (2, "dashed"), (3, "dotted")):
            conn.execute(
                "INSERT INTO chart_freeze"
                " (chart_id, series_id, proof_id, extracted, style)"
                " VALUES (1, ?, ?, 0, ?)", (sid, proof_id, style))
        # Pretend the volume predates the migration so it re-runs on re-open.
        conn.execute("PRAGMA user_version = 0")
        assert set(db.freeze_map(conn, ms_id)) == {1, 2, 3}
    # Re-open the same SQLite volume: migration must drop only the phantom row.
    create_app(database_path=path)
    with db.get_conn(path) as conn:
        frozen = db.freeze_map(conn, ms_id)
        assert set(frozen) == {1, 2}
        assert db.is_chart_approved(conn, 1)  # legitimate sign-off still queryable
    # Migration is idempotent.
    create_app(database_path=path)
    with db.get_conn(path) as conn:
        assert set(db.freeze_map(conn, ms_id)) == {1, 2}


def test_legacy_proof_without_snapshot_requires_reproof(app, client):
    """Proofs written before snapshots existed must not be signable: prompt a
    fresh proof, and only then preview / sign-off."""
    ms_id = _create_manuscript(client, n_points=2)
    _add_series(client, ms_id, ["A", "B"])
    _add_chart(client, ms_id, "图1")
    _save_chart(client, 1, {"y_1": "0 1", "y_2": "1 0"})
    _proof(client, ms_id)
    path = app.db_path()
    with db.get_conn(path) as conn:
        row = conn.execute(
            "SELECT id, payload FROM proof WHERE manuscript_id = ?",
            (ms_id,),
        ).fetchone()
        payload = json.loads(row["payload"])
        del payload["chart_values"]  # emulate a legacy proof
        conn.execute("UPDATE proof SET payload = ? WHERE id = ?",
                     (json.dumps(payload, ensure_ascii=False), row["id"]))
    page = client.get(f"/manuscripts/{ms_id}").get_data(as_text=True)
    assert "旧校样没有保存纵值快照" in page
    assert "请先重新校样" in page
    # Direct POST is refused as well, even though entry values match.
    resp = _approve(client, 1)
    assert "未保存纵值快照" in resp.get_data(as_text=True)
    with db.get_conn(path) as conn:
        assert not db.is_chart_approved(conn, 1)
    # Re-proof stores a snapshot and sign-off works.
    _proof(client, ms_id)
    page = client.get(f"/manuscripts/{ms_id}").get_data(as_text=True)
    assert "旧校样没有保存纵值快照" not in page
    assert "<svg" in page
    resp = _approve(client, 1)
    assert "已签样" in resp.get_data(as_text=True)


def test_entered_values_and_retained_preview_survive_restart(app, client):
    """New y-values stay in the entry area and the old preview stays usable
    after the process re-opens the same SQLite volume."""
    ms_id = _create_manuscript(client, n_points=2)
    _add_series(client, ms_id, ["A", "B"])
    _add_chart(client, ms_id, "图1")
    _save_chart(client, 1, {"y_1": "0 1", "y_2": "1 0"})
    _proof(client, ms_id)
    with db.get_conn(app.db_path()) as conn:
        first_id = db.current_proof(conn, ms_id)["id"]
    # Edit the entry area without re-proofing (values remain editable).
    _save_chart(client, 1, {"y_1": "9 8", "y_2": "7 6"})
    path = app.db_path()
    # Restart the application against the same volume.
    create_app(database_path=path)
    page = client.get(f"/manuscripts/{ms_id}").get_data(as_text=True)
    # Entry area still shows the newly typed values.
    assert 'name="y_1"' in page and "9 8" in page
    # The preview still renders the last successful proof's old y-values.
    assert f"校样 #{first_id}" in page
    with db.get_conn(path) as conn:
        assert db.current_proof(conn, ms_id)["id"] == first_id
        assert _chart_value_map(conn, 1) == {1: [9, 8], 2: [7, 6]}
