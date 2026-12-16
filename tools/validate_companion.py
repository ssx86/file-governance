"""启动隔离的伴侣页面验收环境；只操作系统工作区内的合成文件。"""
from pathlib import Path
import shutil
import sys

import uvicorn

from file_governance.adapters.local_server import create_app
from file_governance.app import create_context

base = Path(__file__).resolve().parents[1] / ".validation" / "companion"
fixture = base / "fixture"
data = base / "data"
if base.exists():
    shutil.rmtree(base)
project = fixture / "演示项目" / "node_modules"
project.mkdir(parents=True)
(fixture / "演示项目" / "package.json").write_text('{"name":"companion-demo","private":true}', encoding="utf-8")
(project / "dependency.bin").write_bytes(b"dependency" * 10000)
ctx = create_context(data)
root = ctx.scans.add_root(str(fixture))
ctx.scans.start_scan(root["id"])
(project / "new-dependency.bin").write_bytes(b"new-data" * 30000)
ctx.scans.start_scan(root["id"])
ctx.workspace.save_note(
    note_type="hypothesis", title="依赖目录可能推动增长",
    body="已在合成项目中看到依赖目录增长，需要用户确认项目状态。",
    evidence={"path": "演示项目/node_modules"}, root_id=root["id"], relative_path="演示项目",
    confidence=0.75,
)
port = int(sys.argv[1]) if len(sys.argv) > 1 else 8876
app = create_app(ctx, access_token="companion-validation-token")
uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning", access_log=False)
