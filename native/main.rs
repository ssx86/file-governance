use governance::{VERSION, engine::Result, ipc};
use serde_json::{Value, json};
use std::{
    env,
    io::{self, BufRead, Write},
};
const SKILL: &str = include_str!("../skill/file-governance/SKILL.md");
const TOOLS: &[(&str, &str, &str)] = &[
    (
        "cleanup_plan_create",
        "仅创建一个普通文件原位改名隔离的计划，不释放容量。",
        "!root_id !relative_path",
    ),
    ("cleanup_plan_get", "查看固定计划和状态。", "!plan_id"),
    ("cleanup_plan_dry_run", "核验身份、位置与冲突。", "!plan_id"),
    (
        "authorization_request_create",
        "请求用户在本机核对，无法批准或执行。",
        "!plan_id",
    ),
    ("authorization_request_get", "查看许可状态。", "!plan_id"),
    (
        "recovery_list",
        "列出已隔离及中断时需要手动核对的文件。",
        "",
    ),
    (
        "recovery_create_plan",
        "从隔离记录创建恢复原名计划，仍须预演并申请。",
        "!plan_id",
    ),
    (
        "workspace_brief",
        "读取磁盘余量、独立容量窗口净变化和持续扫描质量。",
        "",
    ),
    ("capabilities", "本机版本与安全能力。", ""),
    (
        "collection_status",
        "查看每个盘的任务编号、进度和缺口。",
        "",
    ),
    (
        "collection_start",
        "异步继续正在运行的检查，已完成的卷开始新一轮。",
        "root_id",
    ),
    (
        "growth_drivers",
        "比较两次目录检查，可传相对路径下钻。",
        "root_id relative_path limit",
    ),
    (
        "diagnosis_evidence",
        "位置的占用、变化、来源线索和不确定项。",
        "!root_id relative_path limit",
    ),
    (
        "recent_changes",
        "最近活动，每个路径仅返回最近一次。",
        "!root_id relative_path limit",
    ),
    (
        "directories_query",
        "列出下一层目录的已统计占用。",
        "!root_id parent limit",
    ),
    (
        "files_query",
        "按已分配空间列出目录文件，仅读元数据。",
        "!root_id directory limit",
    ),
    (
        "folder_context",
        "查看目录证据与近期活动。",
        "!root_id relative_path limit",
    ),
    (
        "project_analysis_start",
        "只读枚举项目标志文件，不解析内容。",
        "!root_id relative_path",
    ),
    (
        "project_analysis_latest",
        "取得项目目录最新元数据。",
        "!root_id relative_path",
    ),
    (
        "tool_inventory_refresh",
        "检查环境变量指向的缓存目录和联接。",
        "",
    ),
    ("tool_inventory_list", "读取当前开发工具缓存位置。", ""),
    (
        "analysis_note_save",
        "经用户同意后保存带证据的诊断笔记。",
        "!note_type !title !body !evidence root_id relative_path",
    ),
    (
        "analysis_note_list",
        "读取本机已保存诊断。",
        "root_id limit",
    ),
    (
        "recommendation_save",
        "保存带影响和恢复说明的建议。",
        "!title !explanation !evidence root_id relative_path recoverability risk estimated_bytes",
    ),
    ("recommendation_list", "查看已保存的建议。", "root_id limit"),
    (
        "question_create",
        "保存影响决策的问题。",
        "!root_id !relative_path !question",
    ),
    ("question_list", "读取已有问题和回答。", "root_id limit"),
    (
        "question_answer_in_conversation",
        "记录用户在会话中明确给出的回答。",
        "!question_id !answer",
    ),
    (
        "folder_record_context",
        "保存用户确认的目录用途。",
        "!root_id !relative_path !values",
    ),
    ("folder_records", "查看目录档案。", "root_id limit"),
    ("job_get", "查看采集任务最新进展。", "job_id"),
    ("job_cancel", "取消指定扫描任务。", "!job_id"),
    ("pause", "暂停指定盘或全部扫描。", "root_id"),
    ("resume", "恢复指定盘或全部扫描。", "root_id"),
];
fn schema(fields: &str) -> Value {
    let mut required = vec![];
    let mut props = json!({});
    for f in fields.split_whitespace() {
        let k = f.trim_start_matches('!');
        if k != f {
            required.push(k)
        }
        props[k] = match k {
            "evidence" | "values" => json!({"type":"object"}),
            "limit" | "question_id" | "estimated_bytes" => json!({"type":"integer","minimum":0}),
            "items" => json!({"type":"array","items":{"type":"object"}}),
            "root_id" => {
                json!({"type":"string","description":"例如 E: 或 workspace_brief 返回的 mountpoint"})
            }
            _ => json!({"type":"string"}),
        };
    }
    json!({"type":"object","properties":props,"required":required,"additionalProperties":false})
}
fn rpc(q: &Value) -> Option<Value> {
    let id = q.get("id")?;
    let fail = |code: i32, msg: &str| {
        Some(json!({"jsonrpc":"2.0","id":id,"error":{"code":code,"message":msg}}))
    };
    let params = &q["params"];
    let uri = "skill://file-governance/SKILL.md";
    let brief = "file-governance://workspace/brief";
    let data = match q["method"].as_str()? {
        "initialize" => {
            let ver = params["protocolVersion"].as_str().unwrap_or("2025-06-18");
            json!({"protocolVersion":ver,"serverInfo":{"name":"file-governance","version":VERSION},"capabilities":{"tools":{},"resources":{}},"instructions":"先读取 skill://file-governance/SKILL.md，再调用 workspace_brief。文件操作由用户在本机决定。"})
        }
        "ping" => json!({}),
        "resources/list" => {
            json!({"resources":[{"uri":uri,"name":"File Governance Skill","mimeType":"text/markdown"},{"uri":brief,"name":"本机容量摘要","mimeType":"application/json"}]})
        }
        "resources/templates/list" => json!({"resourceTemplates":[]}),
        "resources/read" => {
            let (link, mime, t) = if params["uri"] == uri {
                (uri, "text/markdown", SKILL.to_string())
            } else if params["uri"] == brief {
                match ipc::call("workspace_brief", json!({})) {
                    Ok(v) => (brief, "application/json", v.to_string()),
                    Err(e) => return fail(-32603, &e),
                }
            } else {
                return fail(-32002, "未知资源");
            };
            json!({"contents":[{"uri":link,"mimeType":mime,"text":t}]})
        }
        "tools/list" => {
            json!({"tools":TOOLS.iter().map(|(k,d,f)|json!({"name":k,"description":d,"inputSchema":schema(f)})).collect::<Vec<_>>()})
        }
        "tools/call" => {
            let Some((op, _, fields)) = TOOLS.iter().find(|t| params["name"] == t.0) else {
                return fail(-32602, "工具不存在");
            };
            let args = params.get("arguments").cloned().unwrap_or(json!({}));
            if !args.is_object()
                || fields
                    .split_whitespace()
                    .filter_map(|x| x.strip_prefix('!'))
                    .any(|k| args[k].is_null())
            {
                return fail(-32602, "参数缺失");
            }
            match ipc::call(op, args) {
                Ok(v) => {
                    let out = json!({"schema_version":"3","data":v,"error":null});
                    json!({"content":[{"type":"text","text":out.to_string()}],"structuredContent":out,"isError":false})
                }
                Err(msg) => json!({"isError":true,"content":[{"type":"text","text":msg}]}),
            }
        }
        _ => return fail(-32601, "Unknown method"),
    };
    Some(json!({"jsonrpc":"2.0","id":id,"result":data}))
}
fn mcp() {
    let mut out = io::stdout().lock();
    for line in io::stdin()
        .lock()
        .lines()
        .map_while(std::result::Result::ok)
    {
        let reply = match serde_json::from_str::<Value>(line.trim_start_matches('\u{feff}')) {
            Ok(q) => rpc(&q),
            Err(_) => Some(
                json!({"jsonrpc":"2.0","id":null,"error":{"code":-32700,"message":"Parse error"}}),
            ),
        };
        if let Some(r) = reply
            && (writeln!(out, "{r}").is_err() || out.flush().is_err())
        {
            break;
        }
    }
}
fn run() -> Result<()> {
    let args: Vec<_> = env::args().skip(1).collect();
    let first = args.first().map(String::as_str).unwrap_or("ui");
    let second = args.get(1).map(String::as_str).unwrap_or("");
    let mut idx = 1;
    let op = match first {
        "engine" => return ipc::serve(),
        "ui" => return ipc::launch("FileGovernance.exe", ""),
        "mcp" => {
            mcp();
            return Ok(());
        }
        "--version" | "version" => {
            println!("{VERSION}");
            return Ok(());
        }
        "--help" | "help" => {
            println!(
                "File Governance {VERSION}\nui | status | growth [E:] | pause | resume | shutdown | mcp serve | skill install <directory>\nquery <tool> <json>\n{}",
                TOOLS.iter().map(|t| t.0).collect::<Vec<_>>().join(" ")
            );
            return Ok(());
        }
        "skill" => {
            if second == "install" {
                let p = std::path::PathBuf::from(args.get(2).ok_or("缺少目录")?)
                    .join("file-governance");
                std::fs::create_dir_all(&p).map_err(|e| e.to_string())?;
                std::fs::OpenOptions::new()
                    .write(true)
                    .create_new(true)
                    .open(p.join("SKILL.md"))
                    .and_then(|mut f| f.write_all(SKILL.as_bytes()))
                    .map_err(|e| e.to_string())?;
            } else {
                print!("{SKILL}")
            }
            return Ok(());
        }
        "status" | "brief" => "workspace_brief",
        "growth" => "growth_drivers",
        "workspace" | "collection" => {
            idx = 2;
            match second {
                "growth" => "growth_drivers",
                "status" => "collection_status",
                "start" => "collection_start",
                _ => "workspace_brief",
            }
        }
        "query" => {
            idx = 2;
            second
        }
        other => other,
    };
    let a = if let Some(s) = args.get(idx) {
        if s.starts_with('{') {
            serde_json::from_str(s).map_err(|e| e.to_string())?
        } else {
            json!({"root_id":s,"relative_path":args.get(idx+1)})
        }
    } else {
        json!({})
    };
    println!("{}", ipc::call(op, a)?);
    Ok(())
}
fn main() {
    if let Err(e) = run() {
        eprintln!("{e}");
        std::process::exit(1)
    }
}
