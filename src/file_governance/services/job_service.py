from __future__ import annotations

import csv
import json
from pathlib import Path

from file_governance.data.db import Database
from file_governance.errors import AppError, ErrorCode
from file_governance.models.common import utc_now


class JobService:
    def __init__(self, db: Database):
        self.db = db

    def list(self, *, status: str | None = None, limit: int = 100) -> list[dict]:
        where = []
        params: list = []
        if status:
            where.append("status=?")
            params.append(status)
        query = "SELECT * FROM jobs"
        if where:
            query += " WHERE " + " AND ".join(where)
        query += " ORDER BY created_at DESC LIMIT ?"
        params.append(min(max(limit, 1), 200))
        with self.db.read() as conn:
            rows = conn.execute(query, params).fetchall()
        return [self._job(row) for row in rows]

    def get(self, job_id: str) -> dict:
        with self.db.read() as conn:
            row = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        if not row:
            raise AppError(ErrorCode.NOT_FOUND, "没有找到这个任务。", exit_code=3)
        return self._job(row)

    def events(self, job_id: str, after_id: int = 0) -> list[dict]:
        self.get(job_id)
        with self.db.read() as conn:
            rows = conn.execute(
                "SELECT * FROM job_events WHERE job_id=? AND id>? ORDER BY id LIMIT 500", (job_id, after_id)
            ).fetchall()
        return [{**dict(row), "details": json.loads(row["details_json"])} for row in rows]

    def cancel(self, job_id: str) -> dict:
        job = self.get(job_id)
        if job["status"] not in ("queued", "running"):
            raise AppError(ErrorCode.CONFLICT, "这个任务已经结束。", exit_code=5)
        with self.db.write() as conn:
            conn.execute("UPDATE jobs SET cancel_requested=1 WHERE id=?", (job_id,))
            if job["job_type"] == "scan":
                scan_id = job["result"].get("scan_id")
                if scan_id:
                    conn.execute("UPDATE scan_runs SET cancel_requested=1 WHERE id=?", (scan_id,))
            conn.execute(
                "INSERT INTO job_events(job_id,event_type,message,created_at) VALUES(?,?,?,?)",
                (job_id, "cancelling", "已请求停止，将在安全位置暂停", utc_now()),
            )
        return self.get(job_id)

    def export(self, target: Path, output_format: str = "json") -> dict:
        jobs = self.list(limit=200)
        target = target.expanduser().resolve()
        target.parent.mkdir(parents=True, exist_ok=True)
        if output_format == "json":
            payload = {"schema_version": "1.0", "exported_at": utc_now(), "jobs": jobs}
            target.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        elif output_format == "csv":
            fields = ["id", "job_type", "status", "progress", "processed_items", "total_items",
                      "created_at", "started_at", "completed_at", "error_summary"]
            with target.open("w", encoding="utf-8-sig", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
                writer.writeheader()
                writer.writerows(jobs)
        else:
            raise AppError(ErrorCode.INVALID_ARGUMENT, "导出格式只支持 JSON 或 CSV。", exit_code=2)
        return {"path": str(target), "count": len(jobs), "format": output_format}

    @staticmethod
    def _job(row) -> dict:
        item = dict(row)
        item["result"] = json.loads(item.pop("result_json"))
        item["cancel_requested"] = bool(item["cancel_requested"])
        return item
