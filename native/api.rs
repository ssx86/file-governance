use crate::{
    disk::{self, Snap},
    engine::{Engine, Result, Volume, db},
    now, watch,
};
use serde_json::{Value, json};
use std::{collections::HashSet, path::Path, sync::atomic::Ordering};
pub fn text<'a>(v: &'a Value, k: &str) -> &'a str {
    v[k].as_str().unwrap_or("")
}
fn rel(v: &Value) -> String {
    let r = if v["parent"].is_string() {
        text(v, "parent")
    } else if v["directory"].is_string() {
        text(v, "directory")
    } else {
        text(v, "relative_path")
    };
    r.replace('/', "\\")
        .trim_matches('\\')
        .trim_start_matches(".\\")
        .trim_end_matches('.')
        .to_owned()
}
fn match_child(path: &str, parent: &str) -> bool {
    parent.is_empty()
        || path == parent
        || path
            .strip_prefix(parent)
            .is_some_and(|r| r.starts_with('\\'))
}
fn list(s: &Snap, p: &str, limit: usize) -> Vec<Value> {
    let mut rows: Vec<_> = s
        .tree
        .iter()
        .filter(|(k, _)| k.rsplit_once('\\').map(|(d, _)| d).unwrap_or("") == p)
        .collect();
    rows.sort_unstable_by_key(|(_, st)| std::cmp::Reverse(st.bytes));
    rows.into_iter().take(limit).map(|(path,st)|json!({"relative_path":path,"total_bytes":st.bytes,"file_count":st.files,"logical_bytes":st.logical,"source":watch::category(path)})).collect()
}
fn activity(v: &Volume, parent: &str, n: usize) -> Value {
    let feed = v.feed.lock().unwrap();
    let mut totals = std::collections::HashMap::<String, (i64, usize)>::new();
    let mut unknown = 0;
    for event in &feed.events {
        if !match_child(&event.path, parent) {
            continue;
        }
        let Some(d) = event.delta else {
            unknown += 1;
            continue;
        };
        let rest = event
            .path
            .strip_prefix(parent)
            .unwrap_or("")
            .trim_start_matches('\\');
        let sub = rest.split('\\').next().unwrap_or("");
        if sub.is_empty() {
            continue;
        }
        let path = disk::join(parent, sub);
        let entry = totals.entry(path).or_default();
        entry.0 = entry.0.saturating_add(d);
        entry.1 += 1;
    }
    let mut rows = totals
        .into_iter()
        .filter(|(_, e)| e.0 != 0)
        .collect::<Vec<_>>();
    rows.sort_by_key(|(_, e)| std::cmp::Reverse(e.0.unsigned_abs()));
    let items=rows.into_iter().take(n).map(|(p,(d,count))|json!({"relative_path":p,"source":watch::category(&p),"byte_change":d,"events":count,"file":feed.events.iter().any(|ev|ev.path==p)})).collect::<Vec<_>>();
    json!({"items":items,"from":feed.events.back().map(|e|e.ts),"unmeasured":unknown,"basis":"最近最多 512 条活动中的可测逻辑字节变化。未覆盖首次修改、未知移除和重命名，可能重叠，不能视为净增长"})
}
fn growth(v: &Volume, p: &str, limit: usize) -> Value {
    let (a, b) = {
        let s = v.state.lock().unwrap();
        (s.before.clone(), s.last.clone())
    };
    if a.finished == 0 || b.finished == 0 {
        return json!({"observed":activity(v,p,limit),"root_id":v.path,"status":"insufficient_history","items":[],"message":"需两轮完整检查，当前请结合容量与变化记录判断"});
    }
    let keys: HashSet<_> = a
        .tree
        .keys()
        .chain(b.tree.keys())
        .filter(|k| k.rsplit_once('\\').map(|(d, _)| d).unwrap_or("") == p)
        .collect();
    let mut items = vec![];
    for key in keys {
        let old = a.tree.get(key).map(|x| x.bytes).unwrap_or(0);
        let new = b.tree.get(key).map(|x| x.bytes).unwrap_or(0);
        if new != old {
            items.push((new.abs_diff(old),json!({"relative_path":key,"before_bytes":old,"after_bytes":new,"byte_change":new as i64-old as i64,"source":watch::category(key)})))
        }
    }
    items.sort_unstable_by_key(|r| std::cmp::Reverse(r.0));
    let delta = if p.is_empty() {
        b.total.bytes as i64 - a.total.bytes as i64
    } else {
        b.tree.get(p).map(|x| x.bytes).unwrap_or(0) as i64
            - a.tree.get(p).map(|x| x.bytes).unwrap_or(0) as i64
    };
    json!({"root_id":v.path,"status":"ok","observed":activity(v,p,limit),"net_change_bytes":delta,"before":a.finished,"after":b.finished,"comparable":a.errors+b.errors==0&&!a.truncated&&!b.truncated,"skipped":[a.skipped,b.skipped],"errors":[a.errors,b.errors],"items":items.into_iter().take(limit).map(|i|i.1).collect::<Vec<_>>()})
}
pub fn query(e: &Engine, op: &str, a: Value) -> Result<Value> {
    let id = text(&a, "root_id");
    let p = rel(&a);
    let n = a["limit"].as_u64().unwrap_or(40).clamp(1, 200) as usize;
    match op {
        "cleanup_plan_create"
        | "cleanup_plan_get"
        | "cleanup_plan_dry_run"
        | "authorization_request_create"
        | "authorization_request_get"
        | "recovery_list"
        | "recovery_create_plan" => crate::plan::query(e, op, &a),
        "shutdown" => Ok(json!({"checkpoint_requested":true})),
        "capabilities" => Ok(
            json!({"version":crate::VERSION,"transport":"local pipe","reads_content":false,"agent_can_approve":false,"automatic_scan":true}),
        ),
        "workspace_brief" | "collection_status" => Ok(e.brief()),
        "job_get" => e.brief()["collection"]["states"]
            .as_array()
            .unwrap()
            .iter()
            .find(|s| s["job_id"] == a["job_id"])
            .cloned()
            .ok_or_else(|| "任务不存在".to_string()),
        "collection_start" | "pause" | "resume" | "job_cancel" => {
            let mut ids = vec![];
            for v in &e.volumes {
                if !id.is_empty() && e.volume(id)?.path != v.path {
                    continue;
                }
                let mut s = v.state.lock().unwrap();
                let j = text(&a, "job_id");
                if !j.is_empty() && j != s.job {
                    continue;
                }
                if op == "job_cancel" && j.is_empty() {
                    return Err("需指定任务编号".into());
                }
                if op == "job_cancel" {
                    v.abort.store(true, Ordering::Relaxed);
                } else {
                    if op == "collection_start" && (s.live.finished != 0 || s.cancelled) {
                        v.reset.store(true, Ordering::Relaxed);
                    }
                    s.cancelled = false;
                    v.run.store(op != "pause", Ordering::Relaxed);
                }
                ids.push(s.job.clone());
            }
            if ids.is_empty() {
                return Err("未找到对应任务".into());
            }
            Ok(json!({"job_id":ids[0],"job_ids":ids,"requested":op}))
        }
        "growth_drivers" if id.is_empty() => {
            Ok(json!({"roots":e.volumes.iter().map(|v|growth(v,&p,n)).collect::<Vec<_>>()}))
        }
        "growth_drivers" => Ok(growth(e.volume(id)?, &p, n)),
        "diagnosis_evidence" | "recent_changes" | "folder_context" | "directories_query"
        | "detail" => {
            let v = e.volume(id)?;
            let (live, last) = {
                let st = v.state.lock().unwrap();
                (st.live.clone(), st.last.clone())
            };
            let snap = if last.finished != 0 { last } else { live };
            let mut events: Vec<_> = v
                .feed
                .lock()
                .unwrap()
                .events
                .iter()
                .filter(|x| match_child(&x.path, &p))
                .cloned()
                .collect();
            let mut paths = HashSet::new();
            events.retain(|f| paths.insert(f.path.clone()));
            events.truncate(n);
            if op == "recent_changes" {
                return Ok(json!({"items":events,"scope":"最近 512 条观测中每个路径的最新活动"}));
            }
            let rows = list(&snap, &p, n);
            if op == "directories_query" {
                return Ok(
                    json!({"items":rows,"complete":snap.finished!=0,"limited":snap.truncated}),
                );
            }
            let large: Vec<_> = snap
                .large
                .iter()
                .filter(|r| match_child(&r.0, &p))
                .take(n)
                .collect();
            Ok(
                json!({"root_id":v.path,"relative_path":p,"directories":rows,"large_files":large,"changes":events,"growth":growth(v,&p,n),"completed_at":snap.finished,"source":watch::category(&p),"errors":snap.errors,"skipped":snap.skipped,"limitations":"子目录按占用排序，最多索引六层。变化记录是近期活动，不能直接相加为净增长。硬链接按首次访问路径归属。"}),
            )
        }
        "files_query" | "project_analysis_start" | "project_analysis_latest" => {
            let v = e.volume(id)?;
            let path = disk::local(&v.path, &p)?;
            let mut rows = vec![];
            let mut markers = vec![];
            disk::entries(&path, |x| {
                if x.attrs & 0x400 != 0 {
                    return;
                }
                if [
                    "Cargo.toml",
                    "pyproject.toml",
                    "package.json",
                    "pnpm-lock.yaml",
                    "go.mod",
                    ".git",
                    "node_modules",
                    ".venv",
                    "target",
                    "build",
                    "dist",
                    "requirements.txt",
                ]
                .contains(&x.name.as_str())
                {
                    markers.push(x.name.clone())
                }
                if x.attrs & 16 == 0 {
                    rows.push((x.size, x.len, x.name));
                    if rows.len() > 4 * n {
                        rows.sort_unstable_by_key(|x| std::cmp::Reverse(x.0));
                        rows.truncate(n)
                    }
                }
            })
            .map_err(|e| e.to_string())?;
            rows.sort_unstable_by_key(|x| std::cmp::Reverse(x.0));
            let items = rows
                .into_iter()
                .take(n)
                .map(|(s, l, name)| json!({"name":name,"allocated_bytes":s,"size_bytes":l}))
                .collect::<Vec<_>>();
            Ok(
                json!({"items":items,"project_markers":markers,"read_content":false,"relative_path":p,"source":"live_metadata"}),
            )
        }
        "tool_inventory_refresh" | "tool_inventory_list" => {
            let mut out = vec![];
            for var in [
                "UV_CACHE_DIR",
                "PIP_CACHE_DIR",
                "HF_HOME",
                "CARGO_HOME",
                "TORCH_HOME",
                "GRADLE_USER_HOME",
                "GOCACHE",
                "NPM_CONFIG_CACHE",
            ] {
                if let Ok(dir) = std::env::var(var) {
                    let path = Path::new(&dir);
                    out.push(json!({"variable":var,"value":dir,"exists":path.is_dir(),"resolved":path.canonicalize().ok()}))
                }
            }
            Ok(json!({"items":out,"source":"当前引擎环境变量，目录存在不代表正在使用"}))
        }
        "question_answer_in_conversation" => {
            let num = a["question_id"]
                .as_i64()
                .or_else(|| text(&a, "question_id").parse().ok())
                .ok_or("问题编号无效")?;
            if text(&a, "answer").trim().is_empty() {
                return Err("缺少回答".into());
            }
            let c = db().map_err(|e| e.to_string())?;
            let changes=c.execute("UPDATE notes SET body=json_set(body,'$.answer',?,'$.answered_at',?) WHERE id=? AND kind='question_create'",rusqlite::params![text(&a,"answer"),now(),num]).map_err(|e|e.to_string())?;
            if changes != 1 {
                return Err("问题不存在".into());
            }
            Ok(json!({"id":num,"saved":true}))
        }
        "analysis_note_save"
        | "recommendation_save"
        | "folder_record_context"
        | "question_create" => {
            if op == "analysis_note_save"
                && text(&a, "note_type") != "user_explanation"
                && !a["evidence"].is_object()
            {
                return Err("需要证据".into());
            }
            let c = db().map_err(|e| e.to_string())?;
            c.execute(
                "INSERT INTO notes(kind,body,ts) VALUES(?,?,?)",
                rusqlite::params![op, a.to_string(), now()],
            )
            .map_err(|e| e.to_string())?;
            Ok(json!({"id":c.last_insert_rowid(),"saved":true}))
        }
        "analysis_note_list" | "recommendation_list" | "question_list" | "folder_records" => {
            let key = match op {
                "recommendation_list" => "recommendation_save",
                "question_list" => "question_create",
                "folder_records" => "folder_record_context",
                _ => "analysis_note_save",
            };
            let c = db().map_err(|e| e.to_string())?;
            let mut st=c.prepare("SELECT id,body,ts FROM notes WHERE kind=? AND (?2='' OR json_extract(body,'$.root_id')=?2) ORDER BY id DESC LIMIT ?3").map_err(|e|e.to_string())?;
            let mut out = vec![];
            let rs = st
                .query_map(rusqlite::params![key, id, n], |r| {
                    Ok((
                        r.get::<_, i64>(0)?,
                        r.get::<_, String>(1)?,
                        r.get::<_, i64>(2)?,
                    ))
                })
                .map_err(|e| e.to_string())?;
            for row in rs.flatten() {
                if let Ok(mut item) = serde_json::from_str::<Value>(&row.1)
                    && item.is_object()
                    && (id.is_empty() || item["root_id"] == id)
                {
                    item["id"] = json!(row.0);
                    item["ts"] = json!(row.2);
                    out.push(item)
                }
            }
            Ok(json!({"items":out}))
        }
        _ => Err("未支持的命令".into()),
    }
}
