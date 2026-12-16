"""用 100 万条真实 SQLite 记录测量分页、内存和首屏传输量。"""
from __future__ import annotations

import argparse
import gzip
import json
import shutil
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import psutil
from fastapi.testclient import TestClient

from file_governance.adapters.local_server import create_app
from file_governance.app import create_context
from file_governance.models.common import utc_now

ROOT = Path(__file__).resolve().parents[1]
MIB = 1024 ** 2


def size_of(value) -> int:
    return len(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--keep", action="store_true", help="保留测试数据库供排查")
    args = parser.parse_args()
    base = ROOT / ".validation" / "million-record-benchmark"
    shutil.rmtree(base, ignore_errors=True)
    fixture = base / "fixture"
    fixture.mkdir(parents=True)
    process = psutil.Process()
    started = time.perf_counter()
    ctx = create_context(base / "data")
    root = ctx.scans.add_root(str(fixture), "百万记录性能测试")
    scan_id = "perf-million-scan"
    now = utc_now()
    with ctx.db.write() as conn:
        conn.execute(
            """INSERT INTO scan_runs(id,root_id,status,algorithm_version,config_hash,started_at,completed_at,
               file_count,directory_count,logical_bytes,coverage_ratio)
               VALUES(?,?,'completed','performance-fixture','performance',?,?,1000000,1000,0,1)""",
            (scan_id, root["id"], now, now),
        )
        conn.execute(
            """WITH RECURSIVE n(x) AS (
                 SELECT 1 UNION ALL SELECT x+1 FROM n WHERE x<1000000
               )
               INSERT INTO file_entries(scan_id,root_id,relative_path,parent_path,name,extension,kind,
                 size_bytes,allocated_bytes,mtime_ns,ctime_ns,file_identity,hardlink_count,depth)
               SELECT ?,?,printf('dir%04d/file%07d.%s',x%1000,x,CASE x%4 WHEN 0 THEN 'bin' WHEN 1 THEN 'dat'
                      WHEN 2 THEN 'log' ELSE 'tmp' END),printf('dir%04d',x%1000),printf('file%07d',x),
                      CASE x%4 WHEN 0 THEN '.bin' WHEN 1 THEN '.dat' WHEN 2 THEN '.log' ELSE '.tmp' END,
                      'file',((x%100000)+1)*1024,((x%100000)+1)*1024,1700000000000000000,
                      1700000000000000000,printf('perf-identity-%07d',x),1,2 FROM n""",
            (scan_id, root["id"]),
        )
        conn.execute(
            """INSERT INTO directory_stats(scan_id,root_id,relative_path,parent_path,direct_bytes,total_bytes,
                 direct_file_count,file_count,directory_count,coverage_ratio,type_distribution_json,depth)
               SELECT ?,?,printf('dir%04d',x%1000),'.',SUM(((x%100000)+1)*1024),SUM(((x%100000)+1)*1024),
                      COUNT(*),COUNT(*),0,1,'{}',1 FROM (WITH RECURSIVE n(x) AS (
                      SELECT 1 UNION ALL SELECT x+1 FROM n WHERE x<1000000) SELECT x FROM n)
               GROUP BY x%1000""",
            (scan_id, root["id"]),
        )
        conn.execute(
            """INSERT INTO directory_stats(scan_id,root_id,relative_path,parent_path,direct_bytes,total_bytes,
                 direct_file_count,file_count,directory_count,coverage_ratio,type_distribution_json,depth)
               SELECT ?,?,'.',NULL,0,SUM(total_bytes),0,SUM(file_count),COUNT(*),1,'{}',0
               FROM directory_stats WHERE scan_id=?""",
            (scan_id, root["id"], scan_id),
        )
        conn.execute("UPDATE scan_runs SET logical_bytes=(SELECT SUM(size_bytes) FROM file_entries WHERE scan_id=?) "
                     "WHERE id=?", (scan_id, scan_id))
    generation_seconds = time.perf_counter() - started
    row_count = ctx.db.connect().execute("SELECT COUNT(*) FROM file_entries WHERE scan_id=?", (scan_id,)).fetchone()[0]
    database_size = ctx.config.database_path.stat().st_size

    token = "million-record-local-validation"
    client = TestClient(create_app(ctx, access_token=token), base_url="http://127.0.0.1")
    headers = {"Authorization": f"Bearer {token}"}
    query_started = time.perf_counter()
    first_response = client.get(f"/api/v1/files?root_id={root['id']}&scan_id={scan_id}&limit=200", headers=headers)
    first_ms = (time.perf_counter() - query_started) * 1000
    assert first_response.status_code == 200, first_response.text
    first = first_response.json()
    cursor = first["meta"]["page"]["next_cursor"]
    query_started = time.perf_counter()
    second_response = client.get(
        f"/api/v1/files?root_id={root['id']}&scan_id={scan_id}&limit=200&cursor={cursor}", headers=headers
    )
    second_ms = (time.perf_counter() - query_started) * 1000
    assert second_response.status_code == 200, second_response.text
    second = second_response.json()
    query_started = time.perf_counter()
    directory_response = client.get(
        f"/api/v1/directories?root_id={root['id']}&scan_id={scan_id}&limit=200", headers=headers
    )
    directories_ms = (time.perf_counter() - query_started) * 1000
    assert directory_response.status_code == 200, directory_response.text
    overview_response = client.get("/api/v1/overview", headers=headers)
    assert overview_response.status_code == 200, overview_response.text

    index_response = client.get("/")
    assert index_response.status_code == 200
    index_bytes = len(index_response.content)
    asset_bytes = 0
    gzip_asset_bytes = 0
    asset_names = []
    html = index_response.text
    import re
    for name in re.findall(r'(?:src|href)="\./(assets/[^"]+)"', html):
        response = client.get(f"/{name}")
        assert response.status_code == 200, name
        asset_names.append(name)
        asset_bytes += len(response.content)
        gzip_asset_bytes += len(gzip.compress(response.content, compresslevel=9))
    overview_bytes = len(overview_response.content)
    first_screen_raw = index_bytes + asset_bytes + overview_bytes
    first_screen_gzip = (len(gzip.compress(index_response.content, compresslevel=9)) + gzip_asset_bytes
                         + len(gzip.compress(overview_response.content, compresslevel=9)))
    first_paths = {row["relative_path"] for row in first["data"]}
    second_paths = {row["relative_path"] for row in second["data"]}
    plan = ctx.db.connect().execute(
        "EXPLAIN QUERY PLAN SELECT * FROM file_entries WHERE scan_id=? AND root_id=? AND size_bytes>=? "
        "ORDER BY size_bytes DESC,relative_path LIMIT 201", (scan_id, root["id"], 0)
    ).fetchall()
    memory = process.memory_info()
    peak_rss = getattr(memory, "peak_wset", memory.rss)
    report = {
        "schema_version": "1.0",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "platform": sys.platform,
        "record_count": row_count,
        "database_size_bytes": database_size,
        "generation_seconds": round(generation_seconds, 3),
        "peak_rss_bytes": peak_rss,
        "peak_rss_mib": round(peak_rss / MIB, 2),
        "files_first_page": {"items": len(first["data"]), "bytes": len(first_response.content),
                             "milliseconds": round(first_ms, 2)},
        "files_second_page": {"items": len(second["data"]), "bytes": len(second_response.content),
                              "milliseconds": round(second_ms, 2), "overlapping_items": len(first_paths & second_paths)},
        "directories_page": {"items": len(directory_response.json()["data"]),
                             "bytes": len(directory_response.content), "milliseconds": round(directories_ms, 2)},
        "first_screen": {"assets": asset_names, "raw_bytes": first_screen_raw,
                         "gzip_bytes_estimate": first_screen_gzip, "overview_bytes": overview_bytes},
        "query_plan": [tuple(row) for row in plan],
        "targets": {"peak_rss_mib": 512, "page_items_max": 200, "page_bytes_max": 256 * 1024,
                    "first_screen_bytes_max": 1024 * 1024},
    }
    report["checks"] = {
        "million_records": row_count == 1_000_000,
        "peak_rss_within_target": peak_rss <= 512 * MIB,
        "page_limit_enforced": len(first["data"]) <= 200 and len(second["data"]) <= 200,
        "file_pages_within_256_kib": (len(first_response.content) <= 256 * 1024
                                       and len(second_response.content) <= 256 * 1024),
        "directory_page_within_256_kib": len(directory_response.content) <= 256 * 1024,
        "cursor_pages_do_not_overlap": not first_paths & second_paths,
        "first_screen_raw_within_1_mib": first_screen_raw <= 1024 * 1024,
    }
    report["passed"] = all(report["checks"].values())
    output = ROOT / "docs" / "evidence" / "performance-million.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    client.close()
    if not args.keep:
        shutil.rmtree(base, ignore_errors=True)
    raise SystemExit(0 if report["passed"] else 2)


if __name__ == "__main__":
    main()
