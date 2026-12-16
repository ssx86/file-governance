//! Only use a self-created fixture. Never touch the user's collection.
use governance::{now, plan};
use serde_json::{Value, json};
use std::{
    io::{BufRead, BufReader, Write},
    process::{Command, Stdio},
    thread,
    time::{Duration, Instant},
};
const EXE: &str = env!("CARGO_BIN_EXE_file-governance");
fn cli(op: &str, args: Value) -> Value {
    let out = Command::new(EXE)
        .args(["query", op, &args.to_string()])
        .output()
        .unwrap();
    assert!(
        out.status.success(),
        "{}: {}",
        op,
        String::from_utf8_lossy(&out.stderr)
    );
    serde_json::from_slice(&out.stdout).unwrap()
}
fn wait_for(f: impl Fn() -> bool) {
    let t = Instant::now();
    while !f() {
        assert!(t.elapsed().as_secs() < 30);
        thread::sleep(Duration::from_millis(150));
    }
}
fn brief() -> Value {
    cli("workspace_brief", json!({}))
}
fn state() -> Value {
    brief()["volumes"][0]["state"].clone()
}
fn mcp() {
    let mut child = Command::new(EXE)
        .args(["mcp", "serve"])
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .spawn()
        .unwrap();
    let mut w = child.stdin.take().unwrap();
    let mut r = BufReader::new(child.stdout.take().unwrap());
    let mut call = |method: &str, params: Value| {
        writeln!(
            w,
            "{}",
            json!({"id":1,"jsonrpc":"2.0","method":method,"params":params})
        )
        .unwrap();
        let mut buf = String::new();
        r.read_line(&mut buf).unwrap();
        let mut reply: Value = serde_json::from_str(&buf).unwrap();
        assert!(reply.get("error").is_none(), "{reply}");
        reply["result"].take()
    };
    assert_eq!(
        call("initialize", json!({"protocolVersion":"2025-06-18"}))["serverInfo"]["version"],
        governance::VERSION
    );
    let list = call("tools/list", json!({}));
    let tools = list["tools"].as_array().unwrap();
    assert!(
        !tools
            .iter()
            .any(|t| matches!(t["name"].as_str(), Some("approve" | "execute" | "shutdown")))
    );
    assert!(
        call(
            "resources/read",
            json!({"uri":"skill://file-governance/SKILL.md"})
        )["contents"][0]["text"]
            .as_str()
            .unwrap()
            .contains("workspace_brief")
    );
    let pid = brief()["pid"].clone();
    let mut ms = vec![];
    for _ in 0..100 {
        let t = Instant::now();
        let a = call(
            "tools/call",
            json!({"name":"workspace_brief","arguments":{}}),
        );
        assert_eq!(a["structuredContent"]["data"]["pid"], pid);
        ms.push(t.elapsed().as_secs_f64() * 1000.);
    }
    ms.sort_by(f64::total_cmp);
    println!(
        "MCP tools {} p95 {:.2}ms max {:.2}ms",
        tools.len(),
        ms[94],
        ms[99]
    );
    assert!(ms[94] < 300.);
    drop(w);
    assert!(child.wait().unwrap().success());
}
fn request(id: &Value) {
    for op in ["cleanup_plan_dry_run", "authorization_request_create"] {
        cli(op, json!({"plan_id":id}));
    }
}
#[test]
fn lifecycle() {
    let root = std::env::temp_dir().join(format!("fg-check-{}-{}", std::process::id(), now()));
    let index = root.join("index");
    let project = root.join("project");
    std::fs::create_dir(&root).unwrap();
    std::fs::create_dir(&index).unwrap();
    std::fs::create_dir(&project).unwrap();
    // Single-test integration binary, before creating any worker.
    unsafe {
        std::env::set_var("FG_SCOPE", &root);
        std::env::set_var("FILE_GOVERNANCE_DATA_DIR", &index);
    }
    let file = project.join("样例.txt");
    std::fs::write(&file, [1; 8192]).unwrap();
    let big = std::env::var_os("FG_STRESS").is_some();
    let old = rusqlite::Connection::open(index.join("governance.db")).unwrap();
    if big {
        old.execute_batch("PRAGMA journal_mode=OFF; CREATE TABLE events(id INTEGER PRIMARY KEY);WITH RECURSIVE x(i) AS (VALUES(1) UNION ALL SELECT i+1 FROM x WHERE i<10000000) INSERT INTO events SELECT i FROM x;").unwrap();
    }
    old.execute_batch("BEGIN EXCLUSIVE").unwrap();
    let start = Instant::now();
    let init = brief();
    let elapsed = start.elapsed().as_millis();
    println!("Cold CLI {elapsed}ms, legacy lock, stress={big}");
    let pid = init["pid"].clone();
    let scope = json!({"root_id":root});
    assert_eq!(init["volumes"].as_array().unwrap().len(), 1);
    assert!(init["volumes"][0]["total_bytes"].as_u64().unwrap() > 0);
    wait_for(|| {
        state()["baseline_status"] == "completed" && state()["observer_status"] == "active"
    });
    assert_eq!(state()["files"], 1);
    assert_eq!(
        cli("growth_drivers", scope.clone())["status"],
        "insufficient_history"
    );
    std::fs::write(index.join("write.tmp"), [1; 16]).unwrap();
    std::fs::write(&file, [2; 16384]).unwrap();
    wait_for(|| {
        !cli("recent_changes", scope.clone())["items"]
            .as_array()
            .unwrap()
            .is_empty()
    });
    assert!(
        cli("recent_changes", scope.clone())["items"]
            .as_array()
            .unwrap()
            .iter()
            .all(|e| !e["path"].as_str().unwrap().starts_with("index"))
    );
    cli("collection_start", scope.clone());
    wait_for(|| cli("growth_drivers", scope.clone())["net_change_bytes"] == 8192);
    cli("pause", json!({}));
    assert_eq!(state()["baseline_status"], "paused");
    cli("resume", json!({}));
    let q = cli(
        "question_create",
        json!({"root_id":root,"question":"用途？","relative_path":"project"}),
    );
    cli(
        "question_answer_in_conversation",
        json!({"question_id":q["id"],"answer":"fixture"}),
    );
    assert_eq!(
        cli("question_list", scope.clone())["items"][0]["answer"],
        "fixture"
    );
    let create = || {
        cli(
            "cleanup_plan_create",
            json!({"root_id":root,"relative_path":"project\\样例.txt"}),
        )
    };
    let a = create();
    request(&a["plan_id"]);
    plan::review(|_| false).unwrap();
    assert!(file.exists());
    let b = create();
    request(&b["plan_id"]);
    std::fs::write(&file, [3; 20480]).unwrap();
    assert!(plan::review(|_| true).is_err());
    assert!(file.exists());
    let c = create();
    request(&c["plan_id"]);
    let dest = std::path::Path::new(c["destination"].as_str().unwrap());
    std::fs::write(dest, "collision").unwrap();
    assert!(plan::review(|_| true).is_err());
    assert!(file.exists());
    assert_eq!(std::fs::read(dest).unwrap(), b"collision");
    let d = create();
    request(&d["plan_id"]);
    plan::review(|_| true).unwrap();
    assert!(!file.exists());
    let restore = cli("recovery_create_plan", json!({"plan_id":d["plan_id"]}));
    request(&restore["plan_id"]);
    plan::review(|_| true).unwrap();
    assert_eq!(std::fs::read(&file).unwrap(), [3; 20480]);
    mcp();
    cli("shutdown", json!({}));
    thread::sleep(Duration::from_secs(1));
    wait_for(|| brief()["pid"] != pid && state()["baseline_status"] == "completed");
    assert_eq!(cli("growth_drivers", scope)["net_change_bytes"], 8192);
    cli("shutdown", json!({}));
    thread::sleep(Duration::from_secs(1));
    if big {
        assert_eq!(
            old.query_row("SELECT count(*) FROM events", [], |r| r.get::<_, i64>(0))
                .unwrap(),
            10000000
        );
    }
    drop(old);
    assert_eq!(root.parent().unwrap(), std::env::temp_dir());
    std::fs::remove_dir_all(&root).unwrap();
}
