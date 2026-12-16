from __future__ import annotations

import platform

import psutil

from file_governance.data.db import Database
from file_governance.models.common import new_id, utc_now


def list_volumes() -> list[dict]:
    result = []
    for partition in psutil.disk_partitions(all=False):
        item = {
            "mountpoint": partition.mountpoint,
            "device": partition.device,
            "filesystem": partition.fstype,
            "total_bytes": None,
            "used_bytes": None,
            "free_bytes": None,
            "used_ratio": None,
            "error": None,
        }
        try:
            usage = psutil.disk_usage(partition.mountpoint)
            item.update({
                "total_bytes": usage.total,
                "used_bytes": usage.used,
                "free_bytes": usage.free,
                "used_ratio": usage.percent / 100,
            })
        except OSError as exc:
            item["error"] = str(exc)
        result.append(item)
    return result


def capture_volumes(db: Database) -> list[dict]:
    volumes = list_volumes()
    captured_at = utc_now()
    with db.write() as conn:
        for volume in volumes:
            if volume["total_bytes"] is None:
                continue
            conn.execute(
                """INSERT INTO volume_snapshots
                   (id,mountpoint,volume_identity,filesystem,total_bytes,used_bytes,free_bytes,captured_at,is_complete)
                   VALUES(?,?,?,?,?,?,?,?,1)""",
                (
                    new_id("vol"), volume["mountpoint"], volume["device"], volume["filesystem"],
                    volume["total_bytes"], volume["used_bytes"], volume["free_bytes"], captured_at,
                ),
            )
    return volumes


def platform_name() -> str:
    return platform.system().lower()
