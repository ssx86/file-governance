use crate::{
    data,
    disk::{self, Snap, Work},
    now, watch,
};
use rusqlite::{Connection, OptionalExtension, params};
use serde_json::{Value, json};
use std::{
    collections::{HashSet, VecDeque},
    sync::{
        Arc, Mutex,
        atomic::{AtomicBool, Ordering},
    },
    thread,
    time::{Duration, Instant},
};
type Activity = (VecDeque<watch::Event>, u64, VecDeque<(u64, u64)>, u64);
pub type Result<T> = std::result::Result<T, String>;
pub fn db() -> rusqlite::Result<Connection> {
    let c = Connection::open(data().join("storage.sqlite"))?;
    c.busy_timeout(Duration::from_secs(6))?;
    Ok(c)
}
pub fn init() -> Result<()> {
    std::fs::create_dir_all(data()).map_err(|e| e.to_string())?;
    db().and_then(|c|c.execute_batch("PRAGMA journal_mode=WAL; PRAGMA user_version=1;
 CREATE TABLE IF NOT EXISTS checkpoints(root TEXT PRIMARY KEY,payload BLOB,ids BLOB);
 CREATE TABLE IF NOT EXISTS baseline(root TEXT PRIMARY KEY,current BLOB,previous BLOB);
 CREATE TABLE IF NOT EXISTS activity(root TEXT PRIMARY KEY,payload BLOB);
 CREATE TABLE IF NOT EXISTS notes(id INTEGER PRIMARY KEY,kind TEXT NOT NULL,body TEXT NOT NULL,ts INTEGER NOT NULL);
 CREATE INDEX IF NOT EXISTS notes_kind ON notes(kind,id);
 CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY,val TEXT NOT NULL);")).map_err(|e|e.to_string())
}
fn save(root: &str, w: &Work) -> rusqlite::Result<()> {
    let mut c = db()?;
    if w.snap.finished > 0 {
        let t = c.transaction()?;
        t.execute("INSERT INTO baseline(root,current) VALUES(?,?) ON CONFLICT(root) DO UPDATE SET previous=current,current=excluded.current",params![root,serde_json::to_vec(&w.snap).unwrap()])?;
        t.execute("DELETE FROM checkpoints WHERE root=?", [root])?;
        t.commit()
    } else {
        let ids: Vec<u8> = w.ids.iter().flat_map(|id| id.to_le_bytes()).collect();
        c.execute(
            "INSERT OR REPLACE INTO checkpoints VALUES(?,?,?)",
            params![root, serde_json::to_vec(w).unwrap(), ids],
        )?;
        Ok(())
    }
}
fn restore(root: &str) -> Result<Work> {
    let c = db().map_err(|e| e.to_string())?;
    let pair = c
        .query_row(
            "SELECT payload,ids FROM checkpoints WHERE root=?",
            [root],
            |r| Ok((r.get::<_, Vec<u8>>(0)?, r.get::<_, Vec<u8>>(1)?)),
        )
        .optional()
        .map_err(|e| e.to_string())?;
    if let Some((bytes, ids)) = pair {
        let mut w: Work = serde_json::from_slice(&bytes).map_err(|e| e.to_string())?;
        w.ids = ids
            .chunks_exact(8)
            .map(|x| i64::from_le_bytes(x.try_into().unwrap()))
            .collect();
        Ok(w)
    } else {
        Ok(Work::new())
    }
}
pub struct Volume {
    pub lane: Arc<Mutex<()>>,
    pub device: Option<u32>,
    pub path: String,
    pub key: String,
    pub feed: watch::Shared,
    pub state: Mutex<Status>,
    pub run: AtomicBool,
    pub reset: AtomicBool,
    pub abort: AtomicBool,
}
#[derive(Default)]
pub struct Status {
    pub samples: VecDeque<(u64, u64)>,
    pub capacity: u64,
    pub free: u64,
    pub checked: u64,
    pub live: Arc<Snap>,
    pub last: Arc<Snap>,
    pub before: Arc<Snap>,
    pub cursor: String,
    pub pending: usize,
    pub error: String,
    pub job: String,
    pub cancelled: bool,
    pub offline: bool,
}
pub struct Engine {
    pub volumes: Vec<Arc<Volume>>,
    pub stop: Arc<AtomicBool>,
    pub started: u64,
    pub errors: Mutex<VecDeque<String>>,
}
fn volume_key(root: &str) -> String {
    use windows_sys::Win32::Storage::FileSystem::GetVolumeInformationW;
    let mut serial = 0;
    unsafe {
        GetVolumeInformationW(
            crate::wide(root).as_ptr(),
            std::ptr::null_mut(),
            0,
            &mut serial,
            std::ptr::null_mut(),
            std::ptr::null_mut(),
            std::ptr::null_mut(),
            0,
        );
    }
    format!("{root}#{serial}")
}
impl Engine {
    pub fn new(roots: Vec<String>) -> Arc<Self> {
        let mut lanes = std::collections::HashMap::<u32, Arc<Mutex<()>>>::new();
        let volumes = roots
            .into_iter()
            .map(|path| {
                let key = volume_key(&path);
                let (t, f) = disk::capacity(&path).unwrap_or_default();
                let mut st = Status {
                    capacity: t,
                    free: f,
                    ..Status::default()
                };
                st.samples.push_back((now(), f));
                st.checked = now();
                st.job = format!("scan-{}", path.trim_end_matches(['\\', ':']));
                let device = disk::device(&path);
                let lane = device
                    .map(|d| lanes.entry(d).or_default().clone())
                    .unwrap_or_default();
                Arc::new(Volume {
                    lane,
                    device,
                    key,
                    path,
                    feed: Arc::default(),
                    state: Mutex::new(st),
                    run: AtomicBool::new(true),
                    reset: AtomicBool::new(false),
                    abort: AtomicBool::new(false),
                })
            })
            .collect();
        Arc::new(Self {
            volumes,
            started: now(),
            stop: Arc::new(AtomicBool::new(false)),
            errors: Mutex::default(),
        })
    }
    pub fn report(&self, msg: String) {
        let mut e = self.errors.lock().unwrap();
        e.push_front(msg);
        e.truncate(4);
    }
    pub fn workers(self: &Arc<Self>) -> Vec<thread::JoinHandle<()>> {
        let mut out = vec![];
        for v in &self.volumes {
            let root = v.path.clone();
            let k = v.key.clone();
            let state = db().and_then(|db| {
                db.query_row("SELECT payload FROM activity WHERE root=?", [&k], |r| {
                    r.get::<_, Vec<u8>>(0)
                })
                .optional()
            });
            if let Ok(Some(s)) = state
                && let Ok((events, seen, samples, gaps)) = serde_json::from_slice::<Activity>(&s)
                    .or_else(|_| {
                        serde_json::from_slice(&s)
                            .map(|(events, seen, samples)| (events, seen, samples, 0))
                    })
            {
                let mut feed = v.feed.lock().unwrap();
                feed.events = events;
                feed.seen = seen;
                feed.gaps.store(gaps, Ordering::Relaxed);
                let mut st = v.state.lock().unwrap();
                let current = st.free;
                st.samples = samples;
                st.samples.push_back((now(), current));
            }
            watch::start(root, v.feed.clone(), self.stop.clone());
            let a = v.clone();
            let stop = self.stop.clone();
            thread::spawn(move || {
                while !stop.load(Ordering::Relaxed) {
                    if let Some((t, f)) = disk::capacity(&a.path) {
                        let mut s = a.state.lock().unwrap();
                        s.capacity = t;
                        s.free = f;
                        s.checked = now();
                        s.offline = false;
                        if s.samples
                            .back()
                            .is_none_or(|p| now().saturating_sub(p.0) >= 30)
                        {
                            s.samples.push_back((now(), f));
                        }
                        while s.samples.len() > 2880 {
                            s.samples.pop_front();
                        }
                    } else {
                        a.state.lock().unwrap().offline = true;
                    }
                    thread::sleep(Duration::from_secs(5));
                }
            });
            let eng = self.clone();
            let a = v.clone();
            out.push(thread::spawn(move || {
                if let Err(err) = scan(&a, &eng.stop) {
                    a.state.lock().unwrap().error = err;
                }
            }));
        }
        let eng = self.clone();
        out.push(thread::spawn(move || {
            let mut ticks = 0;
            loop {
                thread::sleep(Duration::from_millis(250));
                ticks += 1;
                let stop = eng.stop.load(Ordering::Relaxed);
                if ticks < 120 && !stop {
                    continue;
                }
                ticks = 0;
                for v in &eng.volumes {
                    let (events, seen, gaps) = {
                        let f = v.feed.lock().unwrap();
                        (f.events.clone(), f.seen, f.gaps.load(Ordering::Relaxed))
                    };
                    let samples = v.state.lock().unwrap().samples.clone();
                    let bytes = serde_json::to_vec(&(events, seen, samples, gaps)).unwrap();
                    if let Err(e) = db().and_then(|db| {
                        db.execute(
                            "INSERT OR REPLACE INTO activity VALUES(?,?)",
                            params![v.key, bytes],
                        )
                    }) {
                        eng.report(e.to_string())
                    }
                }
                if stop {
                    break;
                }
            }
        }));
        out
    }
    pub fn volume(&self, id: &str) -> Result<&Arc<Volume>> {
        self.volumes
            .iter()
            .find(|v| {
                v.path.eq_ignore_ascii_case(id)
                    || v.path
                        .trim_end_matches([':', '\\'])
                        .eq_ignore_ascii_case(id.trim_end_matches([':', '\\']))
            })
            .ok_or_else(|| "未找到该磁盘".into())
    }
    pub fn brief(&self) -> Value {
        let mut states = vec![];
        let mut scans = vec![];
        let mut events = 0;
        let vols:Vec<_>=self.volumes.iter().map(|v|{
 let f=v.feed.lock().unwrap();let s=v.state.lock().unwrap();
 let ratio=1.-s.free as f64/s.capacity.max(1) as f64;
 let risk=if s.free<10<<30||ratio>0.95{"critical"}else if s.free<20<<30||ratio>0.85{"elevated"}else{"normal"};
 let base=s.samples.iter().find(|x|x.0>=now().saturating_sub(3600)).copied().unwrap_or((s.checked,s.free));
 let status=if s.offline{"offline"}else if !s.error.is_empty(){"failed"}else if s.cancelled{"cancelled"}else if !v.run.load(Ordering::Relaxed){"paused"}else if s.live.finished==0{"running"}else{"completed"};
 events+=f.seen;
 let state=json!({"root_id":v.path,"device":v.device,"path":v.path,"job_id":s.job,"baseline_status":status,"observer_status":if f.active{"active"}else{"unavailable"},"gap_count":f.gaps.load(Ordering::Relaxed),"last_full_calibration_at":s.last.finished,"directories":s.live.dirs,"files":s.live.total.files,"measured":s.live.total.bytes,"pending":s.pending,"cursor":s.cursor,"skipped":s.live.skipped,"errors":s.live.errors,"error":s.error,"hard_links":s.live.linked,"limited":s.live.truncated,"observed_since":f.since,"updates":f.seen});
 states.push(state.clone());
 scans.push(json!({"root_id":v.path,"path":v.path,"active_scan":if status=="running"{Some(json!({"status":status,"started_at":s.live.started}))}else{None},"latest_scan":if s.last.finished>0{Some(json!({"status":"completed","completed_at":s.last.finished}))}else{None}}));
 json!({"mountpoint":v.path,"root_id":v.path,"total_bytes":s.capacity,"free_bytes":s.free,"used_bytes":s.capacity.saturating_sub(s.free),"used_ratio":ratio,"risk":{"level":risk},"sample_start":base.0,"sample_end":s.checked,"net_bytes":base.1 as i64-s.free as i64,"state":state})
 }).collect();
        let ready = self
            .volumes
            .iter()
            .all(|v| v.state.lock().unwrap().before.finished != 0);
        json!({"version":crate::VERSION,"generated_at":now(),"engine_started":self.started,"pid":std::process::id(),"volumes":vols,"latest_scans":scans,"collection":{"states":states,"automatic_volume_discovery":true,"reads_file_content":false,"recorded_change_events":events},"data_quality":{"level":if ready{"comparable"}else{"collecting"},"message":if ready{"已有两轮检查，需核对跳过项"}else{"目录增长需两轮完整检查。实时活动只代表观测窗口。"}},"errors":*self.errors.lock().unwrap(),"safety":{"agent_can_approve_file_operations":false}})
    }
}
fn scan(v: &Volume, stop: &AtomicBool) -> Result<()> {
    let pair = db()
        .and_then(|c| {
            c.query_row(
                "SELECT current,previous FROM baseline WHERE root=?",
                [&v.key],
                |r| Ok((r.get::<_, Vec<u8>>(0)?, r.get::<_, Option<Vec<u8>>>(1)?)),
            )
            .optional()
        })
        .map_err(|e| e.to_string())?;
    let mut w = restore(&v.key)?;
    if let Some((last, before)) = pair {
        let latest: Snap = serde_json::from_slice(&last).map_err(|e| e.to_string())?;
        let mut s = v.state.lock().unwrap();
        s.last = Arc::new(latest);
        s.before = Arc::new(
            before
                .and_then(|b| serde_json::from_slice(&b).ok())
                .unwrap_or_default(),
        );
        if w.snap.dirs == 0 && now().saturating_sub(s.last.finished) < 21600 {
            w.snap = (*s.last).clone();
            w.queue.clear();
        }
    }
    let mut published = Instant::now() - Duration::from_secs(2);
    let mut saved = Instant::now();
    let mut lease = None;
    let mut started = Instant::now();
    let mut release = started;
    let mut paused = false;
    let mut dirty = false;
    let exclude = data();
    let excluded = exclude.parent().unwrap();
    loop {
        let stopping = stop.load(Ordering::Relaxed);
        if v.abort.swap(false, Ordering::Relaxed) {
            v.run.store(false, Ordering::Relaxed);
            v.state.lock().unwrap().cancelled = true;
            db().and_then(|c| c.execute("DELETE FROM checkpoints WHERE root=?", [&v.key]))
                .map_err(|e| e.to_string())?;
            dirty = false;
            w = Work::new();
        }
        if v.reset.swap(false, Ordering::Relaxed)
            || w.snap.finished > 0 && now().saturating_sub(w.snap.finished) > 21600
        {
            let mut st = v.state.lock().unwrap();
            st.cancelled = false;
            w = Work::new();
            dirty = true;
            published = Instant::now() - Duration::from_secs(2);
        }
        let running = v.run.load(Ordering::Relaxed) && !stopping;
        if (!running || w.snap.finished != 0 || started.elapsed().as_secs() >= 3)
            && lease.take().is_some()
        {
            release = Instant::now() + Duration::from_millis(90);
        }
        if running && w.snap.finished == 0 && lease.is_none() && release <= Instant::now() {
            lease = v.lane.try_lock().ok();
            started = Instant::now();
        }
        if running && w.snap.finished == 0 && lease.is_some() {
            if !w.step(&v.path, excluded) {
                return Err("检查点无效".into());
            }
            dirty = true;
        }
        let complete = dirty && w.snap.finished != 0;
        if (published.elapsed().as_millis() >= 1250
            && (running && w.snap.finished == 0 || v.state.lock().unwrap().live.started == 0))
            || complete
            || (!running && !paused)
        {
            let snap = if !complete && w.snap.finished != 0 {
                v.state.lock().unwrap().last.clone()
            } else {
                Arc::new(w.snap.clone())
            };
            let mut s = v.state.lock().unwrap();
            if complete {
                s.before = s.last.clone();
                s.last = snap.clone();
            }
            s.live = snap;
            s.cursor = w.queue.front().cloned().unwrap_or_default();
            s.pending = w.queue.len();
            published = Instant::now();
        }
        if dirty && (complete || !running || saved.elapsed().as_secs() >= 120) {
            save(&v.key, &w).map_err(|e| e.to_string())?;
            saved = Instant::now();
            dirty = false;
            if complete {
                w.ids = HashSet::new();
            }
        }
        if w.snap.finished != 0 {
            w.snap.tree = Default::default();
            w.snap.large.clear();
        }
        if stopping {
            break;
        }
        paused = !running;
        if paused || w.snap.finished > 0 {
            thread::sleep(Duration::from_millis(300))
        } else if lease.is_none() {
            thread::sleep(Duration::from_millis(35))
        } else if w.snap.dirs % 128 == 0 {
            thread::sleep(Duration::from_millis(8))
        }
    }
    Ok(())
}
