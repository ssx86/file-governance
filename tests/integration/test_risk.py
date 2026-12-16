from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from file_governance.services.analysis_service import AnalysisService
from file_governance.version import ALGORITHM_VERSION

MIB = 1024 ** 2


def limits():
    return {
        "notice": {"free_ratio": 0.20, "free_bytes": 50 * MIB, "days": 30},
        "elevated": {"free_ratio": 0.10, "free_bytes": 25 * MIB, "days": 7},
        "critical": {"free_ratio": 0.05, "free_bytes": 10 * MIB, "days": 3},
    }


def snapshot(db, mountpoint: str, used: int, total: int, captured: datetime, complete: bool = True):
    with db.write() as conn:
        conn.execute(
            """INSERT INTO volume_snapshots
               (id,mountpoint,total_bytes,used_bytes,free_bytes,is_complete,captured_at)
               VALUES(?,?,?,?,?,?,?)""",
            (f"snapshot-{mountpoint}-{captured.timestamp()}-{used}", mountpoint, total, used, total - used,
             int(complete), captured.isoformat()),
        )


def test_zero_one_and_two_snapshots_never_predict(db):
    analysis = AnalysisService(db)
    current = {"total_bytes": 1000 * MIB, "used_bytes": 400 * MIB, "free_bytes": 600 * MIB}
    for count in (0, 1, 2):
        with db.write() as conn:
            conn.execute("DELETE FROM volume_snapshots")
        for index in range(count):
            snapshot(db, "TEST", (400 + index * 100) * MIB, current["total_bytes"],
                     datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(days=index))
        trend = analysis.forecast("TEST", current, limits())
        assert trend["status"] == "insufficient_history"
        assert trend["sample_count"] == max(1, count)
        assert trend["days_to_threshold"] is None
        assert trend["slope_bytes_per_day"] is None
        assert trend["confidence"] == "none"


def test_free_space_threshold_boundaries_and_reasons(db):
    analysis = AnalysisService(db)
    custom = {
        "notice": {"free_ratio": 0.20, "free_bytes": 500, "days": 30},
        "elevated": {"free_ratio": 0.10, "free_bytes": 200, "days": 7},
        "critical": {"free_ratio": 0.05, "free_bytes": 100, "days": 3},
    }
    exact = analysis.evaluate_risk("BOUNDARY", {"total_bytes": 2500, "used_bytes": 2000, "free_bytes": 500}, custom)
    assert exact["level"] == "normal"
    assert exact["reasons"] == []
    assert exact["data_quality"] == "insufficient_history"

    elevated = analysis.evaluate_risk("BOUNDARY", {"total_bytes": 1000, "used_bytes": 850, "free_bytes": 150}, custom)
    assert elevated["level"] == "elevated"
    assert [reason["threshold"] for reason in elevated["reasons"]] == [custom["notice"], custom["elevated"]]
    assert all(reason["condition"] == "free_space" for reason in elevated["reasons"])

    critical = analysis.evaluate_risk("BOUNDARY", {"total_bytes": 1000, "used_bytes": 910, "free_bytes": 90}, custom)
    assert critical["level"] == "critical"
    assert len(critical["reasons"]) == 3
    assert critical["algorithm_version"] == ALGORITHM_VERSION
    assert critical["evaluated_at"]


def test_linear_growth_matches_hand_calculation_and_forecast_risk(db):
    analysis = AnalysisService(db)
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    for index, used_mib in enumerate((400, 500, 600)):
        snapshot(db, "LINEAR", used_mib * MIB, 1000 * MIB, start + timedelta(days=index))
    current = {"total_bytes": 1000 * MIB, "used_bytes": 600 * MIB, "free_bytes": 400 * MIB}
    trend = analysis.forecast("LINEAR", current, limits())
    assert trend["status"] == "ok"
    assert trend["sample_count"] == 3
    assert trend["span_seconds"] == pytest.approx(2 * 86400)
    assert trend["slope_bytes_per_day"] == pytest.approx(100 * MIB)
    expected_intercept = 400 * MIB - 100 * MIB * (start.timestamp() / 86400)
    assert trend["intercept"] == pytest.approx(expected_intercept)
    assert trend["r_squared"] == pytest.approx(1.0)
    assert trend["confidence"] == "low"
    # 最近触发线为 200 MiB 剩余空间：(400 - 200) / 100 = 2 天。
    assert trend["days_to_threshold"] == pytest.approx(2.0)

    risk = analysis.evaluate_risk("LINEAR", current, limits())
    assert risk["level"] == "critical"
    assert risk["reasons"][-1] == {"condition": "forecast", "days": 2.0, "level": "critical"}


def test_zero_negative_growth_and_incomplete_samples_do_not_create_dates(db):
    analysis = AnalysisService(db)
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    for mountpoint, values in [("FLAT", (500, 500, 500)), ("SHRINK", (600, 500, 400))]:
        for index, used_mib in enumerate(values):
            snapshot(db, mountpoint, used_mib * MIB, 1000 * MIB, start + timedelta(days=index))
        current = {"total_bytes": 1000 * MIB, "used_bytes": values[-1] * MIB,
                   "free_bytes": (1000 - values[-1]) * MIB}
        trend = analysis.forecast(mountpoint, current, limits())
        assert trend["status"] == "ok"
        assert trend["days_to_threshold"] is None
        assert trend["r_squared"] == pytest.approx(1.0)

    snapshot(db, "COVERAGE", 400 * MIB, 1000 * MIB, start, complete=False)
    snapshot(db, "COVERAGE", 500 * MIB, 1000 * MIB, start + timedelta(days=1), complete=True)
    snapshot(db, "COVERAGE", 600 * MIB, 1000 * MIB, start + timedelta(days=2), complete=True)
    trend = analysis.forecast("COVERAGE", {"total_bytes": 1000 * MIB, "used_bytes": 600 * MIB,
                                             "free_bytes": 400 * MIB}, limits())
    assert trend["sample_count"] == 2
    assert trend["status"] == "insufficient_history"


def test_confidence_levels_and_same_time_samples(db):
    analysis = AnalysisService(db)
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    for count, mountpoint, expected in [(8, "MEDIUM", "medium"), (15, "HIGH", "high")]:
        for index in range(count):
            snapshot(db, mountpoint, (100 + index * 2) * MIB, 1000 * MIB, start + timedelta(days=index))
        trend = analysis.forecast(mountpoint, {"total_bytes": 1000 * MIB, "used_bytes": 200 * MIB,
                                                "free_bytes": 800 * MIB}, limits())
        assert trend["confidence"] == expected
        assert trend["r_squared"] == pytest.approx(1.0)
        assert trend["slope_bytes_per_day"] == pytest.approx(2 * MIB)

    for index in range(3):
        snapshot(db, "SAME_TIME", (100 + index) * MIB, 1000 * MIB, start)
    trend = analysis.forecast("SAME_TIME", {"total_bytes": 1000 * MIB, "used_bytes": 102 * MIB,
                                             "free_bytes": 898 * MIB}, limits())
    assert trend["status"] == "insufficient_history"
    assert trend["days_to_threshold"] is None


def test_risk_settings_persist_merge_reset_and_reject_agent(db):
    from file_governance.errors import AppError

    analysis = AnalysisService(db)
    global_values = limits()
    global_values["notice"]["free_bytes"] = 700 * MIB
    saved = analysis.set_risk_config(global_values, actor="cli_noninteractive", entry_point="cli")
    assert saved["mountpoint"] == "*"
    assert saved["sources"]["notice"] == "global"
    assert saved["saved_override"] is True

    volume_values = limits()
    volume_values["notice"]["free_bytes"] = 100 * MIB
    volume = analysis.set_risk_config(volume_values, "C:\\", actor="local_ui_user", entry_point="local_ui")
    assert volume["thresholds"]["notice"]["free_bytes"] == 100 * MIB
    assert volume["thresholds"]["elevated"] == global_values["elevated"]
    assert volume["sources"] == {"notice": "volume", "elevated": "volume", "critical": "volume"}

    current = {"total_bytes": 1000 * MIB, "used_bytes": 350 * MIB, "free_bytes": 650 * MIB}
    assert analysis.evaluate_risk("C:\\", current)["level"] == "normal"
    assert analysis.evaluate_risk("D:\\", current)["level"] == "notice"
    assert AnalysisService(db).risk_config("C:\\")["thresholds"] == volume["thresholds"]

    with pytest.raises(AppError, match="只有你可以修改"):
        analysis.set_risk_config(limits(), actor="agent", entry_point="mcp")
    invalid = limits()
    invalid["notice"]["free_ratio"] = "many"
    with pytest.raises(AppError, match="有效数字"):
        analysis.set_risk_config(invalid, actor="cli_noninteractive", entry_point="cli")

    reset_volume = analysis.reset_risk_config("C:\\", actor="local_ui_user", entry_point="local_ui")
    assert reset_volume["sources"]["notice"] == "global"
    assert reset_volume["thresholds"]["notice"]["free_bytes"] == 700 * MIB
    reset_global = analysis.reset_risk_config(actor="cli_noninteractive", entry_point="cli")
    assert reset_global["saved_override"] is False
    assert reset_global["sources"] == {level: "default" for level in limits()}
