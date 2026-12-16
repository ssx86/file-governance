from __future__ import annotations

import itertools
import json
import math
import statistics
from datetime import datetime, timezone
from typing import Any

from file_governance.core.paths import decode_cursor, encode_cursor
from file_governance.core.volumes import list_volumes
from file_governance.data.db import Database
from file_governance.errors import AppError, ErrorCode
from file_governance.models.common import Page, new_id, utc_now
from file_governance.version import ALGORITHM_VERSION


DEFAULT_THRESHOLDS = {
    "notice": {"free_ratio": 0.20, "free_bytes": 50 * 1024**3, "days": 30},
    "elevated": {"free_ratio": 0.10, "free_bytes": 20 * 1024**3, "days": 7},
    "critical": {"free_ratio": 0.05, "free_bytes": 10 * 1024**3, "days": 3},
}


class AnalysisService:
    def __init__(self, db: Database):
        self.db = db

    def risk_config(self, mountpoint: str | None = None) -> dict:
        selected = mountpoint or "*"
        with self.db.read() as conn:
            rows = conn.execute(
                "SELECT * FROM risk_settings WHERE mountpoint IN ('*',?)", (selected,)
            ).fetchall()
        saved = {row["mountpoint"]: row for row in rows}
        effective = {level: dict(config) for level, config in DEFAULT_THRESHOLDS.items()}
        sources = {level: "default" for level in DEFAULT_THRESHOLDS}
        for scope in ("*", selected):
            row = saved.get(scope)
            if not row:
                continue
            values = self._validate_thresholds(json.loads(row["thresholds_json"]))
            source = "global" if scope == "*" else "volume"
            for level, config in values.items():
                effective[level] = config
                sources[level] = source
        return {
            "mountpoint": selected,
            "thresholds": effective,
            "sources": sources,
            "saved_override": bool(saved.get(selected)),
            "updated_at": saved[selected]["updated_at"] if saved.get(selected) else None,
        }

    def set_risk_config(self, thresholds: dict, mountpoint: str | None = None, *,
                        actor: str, entry_point: str) -> dict:
        if actor not in ("local_ui_user", "cli_noninteractive"):
            raise AppError(ErrorCode.PERMISSION_DENIED, "只有你可以修改风险提醒设置。", exit_code=4)
        selected = mountpoint or "*"
        values = self._validate_thresholds(thresholds)
        now = utc_now()
        with self.db.write() as conn:
            conn.execute(
                """INSERT INTO risk_settings(mountpoint,thresholds_json,updated_at) VALUES(?,?,?)
                   ON CONFLICT(mountpoint) DO UPDATE SET thresholds_json=excluded.thresholds_json,
                   updated_at=excluded.updated_at""",
                (selected, json.dumps(values, ensure_ascii=False, sort_keys=True), now),
            )
            self.db.audit(conn, actor=actor, entry_point=entry_point, object_type="risk_config",
                          object_id=selected, action="set", result="success")
        return self.risk_config(selected)

    def reset_risk_config(self, mountpoint: str | None = None, *, actor: str, entry_point: str) -> dict:
        if actor not in ("local_ui_user", "cli_noninteractive"):
            raise AppError(ErrorCode.PERMISSION_DENIED, "只有你可以修改风险提醒设置。", exit_code=4)
        selected = mountpoint or "*"
        with self.db.write() as conn:
            conn.execute("DELETE FROM risk_settings WHERE mountpoint=?", (selected,))
            self.db.audit(conn, actor=actor, entry_point=entry_point, object_type="risk_config",
                          object_id=selected, action="reset", result="success")
        return self.risk_config(selected)

    @staticmethod
    def _validate_thresholds(thresholds: dict) -> dict:
        if not isinstance(thresholds, dict) or set(thresholds) != set(DEFAULT_THRESHOLDS):
            raise AppError(ErrorCode.INVALID_ARGUMENT, "风险设置必须包含提醒、较高和紧急三个级别。", exit_code=2)
        result = {}
        for level in ("notice", "elevated", "critical"):
            config = thresholds[level]
            if not isinstance(config, dict) or set(config) != {"free_ratio", "free_bytes", "days"}:
                raise AppError(ErrorCode.INVALID_ARGUMENT, "每个风险级别都需要剩余比例、剩余空间和预计天数。", exit_code=2)
            ratio, free_bytes, days = config["free_ratio"], config["free_bytes"], config["days"]
            if any(isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value)
                   for value in (ratio, free_bytes, days)):
                raise AppError(ErrorCode.INVALID_ARGUMENT, "风险设置必须使用有效数字。", exit_code=2)
            if not 0 < ratio <= 1 or free_bytes < 0 or days < 0:
                raise AppError(ErrorCode.INVALID_ARGUMENT,
                               "剩余比例应大于 0 且不超过 1，剩余空间和预计天数不能为负数。", exit_code=2)
            result[level] = {"free_ratio": float(ratio), "free_bytes": int(free_bytes), "days": float(days)}
        return result

    def overview(self) -> dict:
        volumes = list_volumes()
        with self.db.read() as conn:
            roots = conn.execute("SELECT * FROM scan_roots WHERE removed_at IS NULL ORDER BY logical_name").fetchall()
            root_data = []
            for root in roots:
                scan = conn.execute(
                    """SELECT * FROM scan_runs WHERE root_id=? AND status IN ('completed','completed_with_errors')
                       ORDER BY completed_at DESC LIMIT 1""", (root["id"],)
                ).fetchone()
                active_scan = conn.execute(
                    """SELECT * FROM scan_runs WHERE root_id=? AND status IN ('queued','running')
                       ORDER BY started_at DESC LIMIT 1""", (root["id"],)
                ).fetchone()
                top_directories = []
                if scan:
                    top_directories = [dict(item) for item in conn.execute(
                        """SELECT relative_path,total_bytes,file_count FROM directory_stats
                           WHERE scan_id=? AND relative_path!='.' ORDER BY total_bytes DESC LIMIT 3""",
                        (scan["id"],),
                    ).fetchall()]
                root_data.append({
                    "id": root["id"], "path": root["path"], "logical_name": root["logical_name"],
                    "enabled": bool(root["enabled"]),
                    "latest_scan": dict(scan) if scan else None,
                    "active_scan": dict(active_scan) if active_scan else None,
                    "top_directories": top_directories,
                })
            active_jobs = conn.execute(
                "SELECT COUNT(*) FROM jobs WHERE status IN ('queued','running')"
            ).fetchone()[0]
            pending_questions = conn.execute(
                "SELECT COUNT(*) FROM questions WHERE status='pending'"
            ).fetchone()[0]
            recommendation_count = conn.execute(
                "SELECT COUNT(*) FROM recommendations WHERE status='active'"
            ).fetchone()[0]
            top_recommendations = [dict(item) for item in conn.execute(
                """SELECT id,root_id,relative_path,title,explanation,estimated_bytes,risk,
                          recoverability,source,status,generated_at
                   FROM recommendations WHERE status='active'
                   ORDER BY estimated_bytes DESC,generated_at DESC LIMIT 3"""
            ).fetchall()]
        return {
            "volumes": [self.with_risk(volume) for volume in volumes],
            "roots": root_data,
            "active_jobs": active_jobs,
            "pending_questions": pending_questions,
            "active_recommendations": recommendation_count,
            "top_recommendations": top_recommendations,
            "generated_at": utc_now(),
            "data_quality": "baseline" if root_data else "not_configured",
        }

    def with_risk(self, volume: dict, thresholds: dict | None = None) -> dict:
        if volume.get("total_bytes") is None:
            return {**volume, "risk": {"level": "unknown", "reasons": ["无法读取磁盘容量"]}}
        return {**volume, "risk": self.evaluate_risk(volume["mountpoint"], volume, thresholds)}

    def evaluate_risk(self, mountpoint: str, current: dict, thresholds: dict | None = None) -> dict:
        limits = thresholds or self.risk_config(mountpoint)["thresholds"]
        total = int(current["total_bytes"])
        free = int(current["free_bytes"])
        ratio = free / total if total else 0
        level = "normal"
        reasons = []
        for candidate in ("notice", "elevated", "critical"):
            config = limits[candidate]
            if ratio < config["free_ratio"] or free < config["free_bytes"]:
                level = candidate
                reasons.append({
                    "condition": "free_space",
                    "actual_free_bytes": free,
                    "actual_free_ratio": ratio,
                    "threshold": config,
                })
        trend = self.forecast(mountpoint, current, limits)
        if trend.get("days_to_threshold") is not None:
            days = trend["days_to_threshold"]
            for candidate in ("notice", "elevated", "critical"):
                if days <= limits[candidate]["days"]:
                    level = candidate
                    reasons.append({"condition": "forecast", "days": days, "level": candidate})
        return {
            "level": level,
            "reasons": reasons,
            "trend": trend,
            "algorithm_version": ALGORITHM_VERSION,
            "evaluated_at": utc_now(),
            "data_quality": trend["status"],
        }

    def forecast(self, mountpoint: str, current: dict, thresholds: dict | None = None) -> dict:
        limits = thresholds or self.risk_config(mountpoint)["thresholds"]
        with self.db.read() as conn:
            rows = conn.execute(
                """SELECT total_bytes,used_bytes,free_bytes,captured_at FROM volume_snapshots
                   WHERE mountpoint=? AND is_complete=1 ORDER BY captured_at""", (mountpoint,)
            ).fetchall()
        points = [(datetime.fromisoformat(r["captured_at"]).timestamp(), float(r["used_bytes"])) for r in rows]
        if not points:
            points = [(datetime.now(timezone.utc).timestamp(), float(current["used_bytes"]))]
        base = {
            "algorithm": "theil_sen_v1",
            "sample_count": len(points),
            "span_seconds": points[-1][0] - points[0][0],
            "slope_bytes_per_day": None,
            "r_squared": None,
            "confidence": "none",
            "days_to_threshold": None,
        }
        if len(points) < 3 or points[-1][0] - points[0][0] < 48 * 3600:
            return {**base, "status": "insufficient_history", "message": "数据还不足，暂时无法预测"}
        slopes = []
        for (x1, y1), (x2, y2) in itertools.combinations(points, 2):
            if x2 > x1:
                slopes.append((y2 - y1) / (x2 - x1) * 86400)
        if not slopes:
            return {**base, "status": "insufficient_history", "message": "快照时间过于接近，暂时无法预测"}
        slope = statistics.median(slopes)
        intercept = statistics.median(y - slope * (x / 86400) for x, y in points)
        predictions = [slope * (x / 86400) + intercept for x, _ in points]
        actual = [y for _, y in points]
        mean_y = statistics.mean(actual)
        ss_tot = sum((y - mean_y) ** 2 for y in actual)
        ss_res = sum((y - p) ** 2 for y, p in zip(actual, predictions))
        r_squared = 1 - ss_res / ss_tot if ss_tot > 0 else (1.0 if ss_res == 0 else 0.0)
        span_days = base["span_seconds"] / 86400
        if len(points) >= 14 and span_days >= 14 and r_squared >= 0.8:
            confidence = "high"
        elif len(points) >= 7 and span_days >= 7 and r_squared >= 0.5:
            confidence = "medium"
        else:
            confidence = "low"
        days = None
        if slope > 1024**2:
            candidates = []
            for level, config in limits.items():
                threshold_free = max(config["free_bytes"], config["free_ratio"] * current["total_bytes"])
                if current["free_bytes"] > threshold_free:
                    candidates.append((current["free_bytes"] - threshold_free) / slope)
            days = max(0.0, min(candidates)) if candidates else 0.0
        return {
            **base,
            "status": "ok",
            "slope_bytes_per_day": slope,
            "intercept": intercept,
            "r_squared": r_squared,
            "confidence": confidence,
            "days_to_threshold": days,
            "thresholds": limits,
        }

    def directories(self, root_id: str, scan_id: str | None = None, *, parent: str | None = None,
                    min_bytes: int = 0, limit: int = 100, cursor: str | None = None) -> tuple[list[dict], Page]:
        scan = self._resolve_scan(root_id, scan_id)
        limit = max(1, min(limit, 200))
        position = decode_cursor(cursor)
        where = ["scan_id=?", "root_id=?", "total_bytes>=?"]
        params: list[Any] = [scan["id"], root_id, min_bytes]
        if parent is not None:
            where.append("parent_path=?")
            params.append(parent)
        if position:
            where.append("(total_bytes<? OR (total_bytes=? AND relative_path>?))")
            params.extend([position["bytes"], position["bytes"], position["path"]])
        query = f"SELECT * FROM directory_stats WHERE {' AND '.join(where)}"
        query += " ORDER BY total_bytes DESC,relative_path LIMIT ?"
        params.append(limit + 1)
        with self.db.read() as conn:
            rows = conn.execute(query, params).fetchall()
            total_where = ["scan_id=?", "root_id=?", "total_bytes>=?"]
            total_params: list[Any] = [scan["id"], root_id, min_bytes]
            if parent is not None:
                total_where.append("parent_path=?")
                total_params.append(parent)
            total = conn.execute(
                f"SELECT COUNT(*) FROM directory_stats WHERE {' AND '.join(total_where)}", total_params
            ).fetchone()[0]
        has_more = len(rows) > limit
        selected = rows[:limit]
        next_cursor = None
        if has_more and selected:
            last = selected[-1]
            next_cursor = encode_cursor({"bytes": last["total_bytes"], "path": last["relative_path"]})
        page = Page(cursor=cursor, next_cursor=next_cursor, limit=limit, total=total)
        return [self._directory_dict(row) for row in selected], page

    def files(self, root_id: str, scan_id: str | None = None, *, directory: str | None = None,
              extension: str | None = None, min_bytes: int = 0, older_than_days: int | None = None,
              limit: int = 100, cursor: str | None = None) -> tuple[list[dict], Page]:
        scan = self._resolve_scan(root_id, scan_id)
        limit = max(1, min(limit, 200))
        position = decode_cursor(cursor)
        where = ["scan_id=?", "root_id=?", "size_bytes>=?"]
        params: list[Any] = [scan["id"], root_id, min_bytes]
        if directory and directory != ".":
            where.append("(relative_path=? OR relative_path LIKE ?)")
            params.extend([directory, directory.rstrip("/") + "/%"])
        if extension:
            where.append("extension=?")
            params.append(extension.lower())
        if older_than_days is not None:
            cutoff = int(datetime.now(timezone.utc).timestamp() - older_than_days * 86400) * 1_000_000_000
            where.append("mtime_ns<?")
            params.append(cutoff)
        if position:
            where.append("(size_bytes<? OR (size_bytes=? AND relative_path>?))")
            params.extend([position["bytes"], position["bytes"], position["path"]])
        query = f"SELECT * FROM file_entries WHERE {' AND '.join(where)}"
        query += " ORDER BY size_bytes DESC,relative_path LIMIT ?"
        params.append(limit + 1)
        with self.db.read() as conn:
            rows = conn.execute(query, params).fetchall()
        has_more = len(rows) > limit
        selected = rows[:limit]
        next_cursor = None
        if has_more and selected:
            last = selected[-1]
            next_cursor = encode_cursor({"bytes": last["size_bytes"], "path": last["relative_path"]})
        return [dict(row) for row in selected], Page(cursor=cursor, next_cursor=next_cursor, limit=limit)

    def growth(self, root_id: str, before_scan_id: str | None = None,
               after_scan_id: str | None = None) -> dict:
        with self.db.read() as conn:
            scans = conn.execute(
                """SELECT id,started_at,completed_at FROM scan_runs
                   WHERE root_id=? AND status IN ('completed','completed_with_errors')
                   ORDER BY completed_at DESC LIMIT 2""", (root_id,)
            ).fetchall()
            if after_scan_id:
                after = conn.execute("SELECT * FROM scan_runs WHERE id=? AND root_id=?", (after_scan_id, root_id)).fetchone()
            else:
                after = scans[0] if scans else None
            if before_scan_id:
                before = conn.execute("SELECT * FROM scan_runs WHERE id=? AND root_id=?", (before_scan_id, root_id)).fetchone()
            else:
                before = scans[1] if len(scans) > 1 else None
            if not after or not before:
                raise AppError(ErrorCode.INSUFFICIENT_HISTORY, "至少需要两次完成的扫描才能比较变化。", exit_code=7)
            rows = conn.execute(
                """WITH a AS (SELECT relative_path,total_bytes,file_count FROM directory_stats WHERE scan_id=?),
                          b AS (SELECT relative_path,total_bytes,file_count FROM directory_stats WHERE scan_id=?)
                   SELECT COALESCE(a.relative_path,b.relative_path) AS path,
                          a.total_bytes AS before_bytes,b.total_bytes AS after_bytes,
                          a.file_count AS before_files,b.file_count AS after_files,
                          b.total_bytes-a.total_bytes AS byte_change,
                          b.file_count-a.file_count AS file_change
                   FROM a FULL OUTER JOIN b ON a.relative_path=b.relative_path
                   WHERE COALESCE(a.total_bytes,0)!=COALESCE(b.total_bytes,0)
                      OR COALESCE(a.file_count,0)!=COALESCE(b.file_count,0)
                   ORDER BY ABS(b.total_bytes-a.total_bytes) DESC LIMIT 200""",
                (before["id"], after["id"]),
            ).fetchall()
            config_same = conn.execute(
                "SELECT config_hash FROM scan_runs WHERE id=?", (before["id"],)
            ).fetchone()[0] == conn.execute(
                "SELECT config_hash FROM scan_runs WHERE id=?", (after["id"],)
            ).fetchone()[0]
        return {
            "before_scan_id": before["id"], "after_scan_id": after["id"],
            "comparable": config_same,
            "warning": None if config_same else "扫描位置或排除规则不同，结果仅供参考",
            "changes": [dict(row) for row in rows],
        }

    def duplicate_candidates(self, root_id: str, scan_id: str | None = None, *, limit: int = 100) -> list[dict]:
        scan = self._resolve_scan(root_id, scan_id)
        with self.db.read() as conn:
            rows = conn.execute(
                """SELECT size_bytes,COUNT(*) AS path_count,COUNT(DISTINCT file_identity) AS identities,
                          GROUP_CONCAT(relative_path,char(10)) AS paths
                   FROM file_entries WHERE scan_id=? AND root_id=? AND kind='file' AND size_bytes>0
                     AND file_identity IS NOT NULL
                   GROUP BY size_bytes HAVING COUNT(*)>1 AND COUNT(DISTINCT file_identity)>1
                   ORDER BY size_bytes*COUNT(*) DESC LIMIT ?""",
                (scan["id"], root_id, min(limit, 200)),
            ).fetchall()
        return [{
            "size_bytes": row["size_bytes"], "path_count": row["path_count"],
            "distinct_file_identities": row["identities"], "paths": row["paths"].split("\n"),
            "status": "needs_hash", "message": "大小相同，需要计算内容指纹后才能确认重复",
        } for row in rows]

    def folder_context(self, root_id: str, relative_path: str = ".", *, sample_limit: int = 20) -> dict:
        scan = self._resolve_scan(root_id, None)
        sample_limit = max(1, min(sample_limit, 50))
        prefix = relative_path.rstrip("/")
        like = "%" if prefix == "." else prefix + "/%"
        with self.db.read() as conn:
            stats = conn.execute(
                "SELECT * FROM directory_stats WHERE scan_id=? AND relative_path=?", (scan["id"], relative_path)
            ).fetchone()
            types = conn.execute(
                """SELECT COALESCE(extension,'（无扩展名）') AS extension,COUNT(*) AS files,SUM(size_bytes) AS bytes,
                          MIN(mtime_ns) AS oldest,MAX(mtime_ns) AS newest
                   FROM file_entries WHERE scan_id=? AND (?='.' OR relative_path LIKE ?)
                   GROUP BY extension ORDER BY bytes DESC LIMIT 30""", (scan["id"], prefix, like)
            ).fetchall()
            samples = conn.execute(
                """SELECT name,extension,size_bytes,mtime_ns FROM file_entries
                   WHERE scan_id=? AND parent_path=? ORDER BY size_bytes DESC,name LIMIT ?""",
                (scan["id"], relative_path, sample_limit),
            ).fetchall()
            profile = conn.execute(
                "SELECT * FROM folder_profiles WHERE root_id=? AND relative_path=?", (root_id, relative_path)
            ).fetchone()
        if not stats:
            raise AppError(ErrorCode.NOT_FOUND, "没有找到这个文件夹的扫描信息。", exit_code=3)
        return {
            "root_id": root_id, "relative_path": relative_path,
            "statistics": self._directory_dict(stats),
            "type_distribution": [dict(row) for row in types],
            "file_name_samples": [dict(row) for row in samples],
            "existing_profile": dict(profile) if profile else None,
            "scan_id": scan["id"], "generated_at": utc_now(),
        }

    def generate_recommendations(self, root_id: str, scan_id: str | None = None) -> list[dict]:
        scan = self._resolve_scan(root_id, scan_id)
        files, _ = self.files(root_id, scan["id"], min_bytes=100 * 1024**2, limit=20)
        created = []
        for file in files:
            path = file["relative_path"]
            recommendation_id = new_id("rec")
            title = "检查占用较大的文件"
            explanation = "这个文件占用空间较大。请先确认用途，再决定保留、移动或清理；不能仅凭名称判断它是否可删除。"
            with self.db.write() as conn:
                existing = conn.execute(
                    """SELECT id FROM recommendations WHERE root_id=? AND relative_path=?
                       AND recommendation_type=? AND source='tool' AND status='active'""",
                    (root_id, path, "large_file_review"),
                ).fetchone()
                if existing:
                    continue
                conn.execute(
                    """INSERT INTO recommendations
                       (id,root_id,relative_path,recommendation_type,title,explanation,evidence_json,
                        estimated_bytes,risk,recoverability,source,generated_at,status)
                       VALUES(?,?,?,?,?,?,?,?,?,?,?,?,'active')""",
                    (
                        recommendation_id, root_id, path, "large_file_review",
                        title, explanation, json.dumps({"scan_id": scan["id"], "file": file}, ensure_ascii=False),
                        file["size_bytes"], "review",
                        "depends_on_action", "tool", utc_now(),
                    ),
                )
                created.append(recommendation_id)
        return self.list_recommendations(root_id=root_id)

    def list_recommendations(self, *, root_id: str | None = None, status: str = "active") -> list[dict]:
        where = ["status=?"]
        params: list[Any] = [status]
        if root_id:
            where.append("root_id=?")
            params.append(root_id)
        with self.db.read() as conn:
            rows = conn.execute(
                f"SELECT * FROM recommendations WHERE {' AND '.join(where)} ORDER BY estimated_bytes DESC,generated_at DESC LIMIT 200",
                params,
            ).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item["evidence"] = json.loads(item.pop("evidence_json"))
            result.append(item)
        return result

    def _resolve_scan(self, root_id: str, scan_id: str | None) -> dict:
        with self.db.read() as conn:
            if scan_id:
                row = conn.execute(
                    "SELECT * FROM scan_runs WHERE id=? AND root_id=? AND status IN ('completed','completed_with_errors')",
                    (scan_id, root_id),
                ).fetchone()
            else:
                row = conn.execute(
                    """SELECT * FROM scan_runs WHERE root_id=? AND status IN ('completed','completed_with_errors')
                       ORDER BY completed_at DESC LIMIT 1""", (root_id,)
                ).fetchone()
        if not row:
            raise AppError(ErrorCode.NOT_FOUND, "没有找到可用于分析的扫描结果。", exit_code=3)
        return dict(row)

    @staticmethod
    def _directory_dict(row) -> dict:
        item = dict(row)
        item["type_distribution"] = json.loads(item.pop("type_distribution_json"))
        return item
