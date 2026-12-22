"""F2-R: pair a completed S02 run and its extension, optionally with a prior attempt. Diagnostic only, including interrupted runs.
No model inputs, release manifests, or changes to the Role14 admission gate.
"""
import argparse
import csv
from datetime import datetime, timezone
import itertools
import math
import re
import uuid

from hmr_storage import paths
from role14_access import ROOT, check, read, lines, trusted_file
from role14_e3a import snapshot, dump, digest
from role14_e3c import checksums
from role14_scene_audit import track, visual, tbl, amount, num
from role14_waterway import grid, traffic, svg, free, rect

MATCH = (
    "waterway.json",
    "scenario.json",
    "capture_settings.json",
    "role_policy.json",
    "planner_config.json",
    "motion_profiles.json",
    "dynamic_config.json",
    "revision.json",
    "research.json",
    "EnvironmentMetadata/role14_e3c.json",
)
SETTINGS = dict(wait_mps=0.1, section_step=1, range_probe_m=110)
BOATS = ("USV_01", "USV_02", "USV_03")


def journal(root, kind):
    for x in lines(trusted_file(root, kind + "/records.jsonl")):
        check(x["mission_id"] == root.name and x["scenario_id"] == "S02", kind + " identity")
        yield x


def trajectory(root, u):
    result = list(lines(trusted_file(root, u + "/GroundTruth/actual_path.jsonl")))
    check(
        all(
            r["mission_id"] == root.name and r["usv_id"] == u and r["simulation_tick"] == i
            for i, r in enumerate(result)
        ),
        u + " trajectory ID/tick",
    )
    return result


def prefix(a, b, n, repair=False):
    """Match clocks, IDs, trajectory and exogenous traffic before interpreting the extension."""
    config = [read(r / "mission_config.json") for r in (a, b)]
    times = [c.pop("durationSeconds") for c in config]
    check(config[0] == config[1] and (times[1] == times[0] if repair else times[1] > times[0]), "config differs beyond duration")
    check(config[0]["simulationHz"] == 50 and (0 < n <= times[0] * 50 if repair else times[0] * 50 == n), "baseline clock")
    same = {k: digest(trusted_file(a, k)) == digest(trusted_file(b, k)) for k in MATCH}
    check(all(same.values()), "changed inputs " + str([k for k in same if not same[k]]))
    delta = {}
    for u in BOATS:
        x, y = trajectory(a, u), trajectory(b, u)
        check((len(x) >= n if repair else len(x) == n) and len(y) >= n, "prefix truncated")
        delta[u] = max(math.hypot(v["x"] - w["x"], v["z"] - w["z"]) for v, w in zip(x[:n], y[:n]))

    def compare(kind):
        def sequence(r):
            for row in journal(r, kind):
                if row["simulation_tick"] >= n:
                    break
                yield (row["simulation_tick"], row["usv_id"], row["data"])

        total = bad = 0
        for x, y in itertools.zip_longest(sequence(a), sequence(b)):
            total += 1
            bad += int(x != y)
        check(total > 0, "empty " + kind)
        return dict(records=total, different=bad)

    logs = {k: compare(k) for k in ("DynamicObstacleGroundTruth", "AvoidanceDecisions")}
    return dict(
        seconds=times,
        checked_ticks=n,
        identical_inputs=same,
        max_position_delta_m=delta,
        logs=logs,
        prefix_matches=not any(delta.values()) and not any(v["different"] for v in logs.values()),
    )


def sensor_counts(root, report):
    result = {}
    for x in report["usvs"]:
        u = x["usvId"]
        result[u] = {}
        for sensor, rel in [("gps", "GPS/gps.csv"), ("imu", "IMU/imu.csv"), ("rgb", "RGB/frames.csv")]:
            with trusted_file(root, u + "/" + rel).open(encoding="utf-8-sig") as f:
                last = -1
                count = 0
                for row in csv.DictReader(f):
                    count += 1
                    tick = int(row["simulation_tick"])
                    check(
                        row["mission_id"] == root.name
                        and row["usv_id"] == u
                        and row["scenario_id"] == "S02"
                        and tick > last
                        and int(row["frame_id"]) == count,
                        "sensor association " + rel,
                    )
                    last = tick
                result[u][sensor] = dict(rows=count, reported=x[sensor], match=count == x[sensor])
    return result


def forward_m(prev, point):
    yaw = point["yaw_rad"]
    return (point["x"] - prev["x"]) * math.sin(yaw) + (point["z"] - prev["z"]) * math.cos(yaw)


def sustained_forward(path, start, end):
    # A successful withdrawal is not resumed forward navigation.
    run = 0
    for i in range(max(1, start), min(end, len(path))):
        row = path[i]
        run = run + 1 if row["ground_speed_m_s"] >= 0.5 and forward_m(path[i-1], row) > 0 else 0
        if run >= 100:
            origin = path[i-100]
            displacement = math.hypot(row["x"]-origin["x"], row["z"]-origin["z"])
            if displacement >= 1:
                return dict(first_tick=i-99, advance_m=displacement)
    return None


def response(path, interval):
    # A single sample over the threshold is not evidence of sustained recovery.
    first = interval["resumed_tick"]
    if first is None:
        return dict(status="not_observed")
    end = next((i for i in range(first, len(path)) if path[i]["ground_speed_m_s"] < 0.1), len(path))
    result = sustained_forward(path, first, end)
    return dict(status="sustained_forward", **result) if result else dict(status="insufficient_evidence")


def trace(root, boat):
    u = boat["id"]
    risk = {
        x["simulation_tick"]: {y["obstacle_id"]: y for y in x["data"]}
        for x in journal(root, "CollisionRisk")
        if x["usv_id"] == u
    }
    graphs = {
        x["simulation_tick"]: x["data"] for x in journal(root, "ConflictGraph") if x["usv_id"] == u
    }
    tasks = {x["simulation_tick"]: x for x in lines(trusted_file(root, u + "/TaskEvents.jsonl"))}
    path = trajectory(root, u)
    steps = []
    for row in journal(root, "AvoidanceDecisions"):
        if row["usv_id"] != u:
            continue
        tick = row["simulation_tick"]
        x = row["data"]
        o = x["most_dangerous"]
        obs = risk.get(tick, {}).get(o, {})
        step = tasks.get(tick, {})
        graph = graphs[tick]
        check(not step or (step["mission_id"] == root.name and step["usv_id"] == u and
                           step["role_id"] == boat["role"]), "task identity")
        # Task t records the action that produced pose t. Decision t applies from t+1.
        applied = steps[-1] if steps else None
        steps.append(
            dict(
                tick=tick,
                action=x["avoidance_action"],
                reason=x["reason"],
                safe=x["safe_candidate"],
                navigation=x["navigation_status"],
                threat=o,
                risk=obs.get("risk_level"),
                observed_gap_m=obs.get("hull_gap"),
                feasible=graphs.get(tick, {}).get("feasible"),
                speed=path[tick]["ground_speed_m_s"],
                task=step.get("event_type"),
                activity=step.get("navigation_activity"),
                applied_tick=applied["tick"] if applied else None,
                task_action=step.get("action"),
                action_match=step["action"] == applied["action"] if step and applied else None,
                speed_match=abs(path[tick]["ground_speed_m_s"] - step["horizontal_speed_m_s"]) < 1e-4 if step else None,
                wait_conflicts=[edge for edge in graph["edges"] if edge["candidate"] == "Wait"],
                signed_limit=x["command"]["speedLimit"] if x["command"]["enabled"] else None,
            )
        )
    for interval in boat["low_speed_intervals"]:
        interval["recovery"] = response(path, interval)
        interval["task_events"] = sorted(
            {
                s["task"]
                for s in steps
                if interval["first_tick"] <= s["tick"] <= interval["last_tick"] and s["task"]
            }
        )
    back = [s for s in steps if s["navigation"] == "YieldingAstern"]
    last = back[-1]["tick"] if back else None
    # Several reverse/brake commands can belong to one encounter. Stop looking
    # for recovery at the next hold or unresolved conflict, never borrow its exit.
    episodes = []
    pending = None
    for idx, s in enumerate(steps):
        if s["navigation"] == "YieldingAstern" and pending is None:
            pending = dict(first_tick=s["tick"], resume=None, forward=None)
            episodes.append(pending)
        if pending and s["safe"] and s["navigation"] in ("Following", "Rerouted", "Rejoining"):
            end = next((a["tick"] + 1 for a in steps[idx+1:]
                        if not a["safe"] or a["navigation"] in ("SafetyHold", "YieldingAstern")), len(path))
            pending.update(resume=s["tick"], forward=sustained_forward(path, s["tick"]+1, end))
            pending = None
    boat["yield_review"] = dict(
        wait_rejected=sum(bool(s["wait_conflicts"]) for s in steps),
        unsafe_decisions=sum(not s["safe"] for s in steps),
        astern_decisions=len(back),
        invalid_astern=sum((s["signed_limit"] or 0)<0 and not s["safe"] for s in steps),
        first_astern=back[0]["tick"] if back else None,
        last_astern=last,
        reverse_distance_m=sum(max(0, -forward_m(prev, row)) for prev, row in zip(path, path[1:])),
        episodes=episodes,
        final_xy=[path[-1]["x"], path[-1]["z"]],
        resume_decision=episodes[-1]["resume"] if episodes else None,
        sustained_forward=episodes[-1]["forward"] if episodes else None,
        joined_tasks=sum(s["action_match"] is not None for s in steps),
        task_mismatches=sum(s["action_match"] is False or s["speed_match"] is False for s in steps),
    )
    if back:
        changes = [x for x in journal(root, "ReplanningEvents")
                   if x["usv_id"] == u and x["data"]["status"] == "Accepted"]
        prior = [x for x in changes if x["simulation_tick"] <= back[0]["tick"]]
        if prior:
            goal = prior[-1]["data"]["route"]["goal"]
            def remaining(p):
                return math.hypot(p["x"]-goal["x"], p["z"]-goal["z"])
            boat["yield_review"]["original_leg"] = dict(
                goal=goal, at_retreat_m=remaining(path[back[0]["tick"]]), at_end_m=remaining(path[-1]),
                replaced=changes[-1] != prior[-1])
    return steps


def search_rejoin(root):
    """Grade the interrupted search leg independently of controller action names."""
    cfg = read(root / "mission_config.json")
    u = next(b["id"] for b in cfg["usvs"] if b["role"] == "environment_search")
    prof = next(b for b in read(root / "motion_profiles.json")["boats"] if b["id"] == u)
    path = trajectory(root, u)
    decisions = [x for x in journal(root, "AvoidanceDecisions") if x["usv_id"] == u]
    first = next((x["simulation_tick"] for x in decisions
                  if x["data"]["navigation_status"] == "YieldingAstern"), None)
    if first is None:
        return dict(usv=u, outcome="no_retreat")
    legs = [x for x in journal(root, "ReplanningEvents")
            if x["usv_id"] == u and x["data"]["status"] == "Accepted"]
    old = [x for x in legs if x["simulation_tick"] <= first]
    if not old:
        return dict(usv=u, outcome="no_reference")
    route = old[-1]["data"]["route"]
    goal, samples = route["goal"], route["smooth"]
    if len(samples) < 2:
        return dict(usv=u, outcome="no_reference")
    stop = next((x["simulation_tick"] for x in legs if x["simulation_tick"] > first), len(path))
    check(first < stop <= len(path), "invalid rejoin interval")
    checkpoint = path[first]["station_m"]
    eps = prof["waypointTolerance"]
    angle = eps / prof["minLookahead"]
    def gap(row):
        return math.hypot(row["x"] - goal["x"], row["z"] - goal["z"])

    # Project onto original segments, including endpoints. No extrapolation outside the leg.
    segments = [(a, b["x"]-a["x"], b["z"]-a["z"], b["s"]-a["s"])
                for a, b in zip(samples, samples[1:]) if b["s"] > a["s"]]
    def project(row):
        best = (float("inf"), 0., 0.)
        for a, dx, dz, ds in segments:
            x, z = row["x"]-a["x"], row["z"]-a["z"]
            t = min(1., max(0., (x*dx+z*dz)/(dx*dx+dz*dz)))
            d = math.hypot(x-t*dx, z-t*dz)
            if d < best[0]:
                best = (d, a["s"]+t*ds, abs(math.remainder(row["yaw_rad"]-math.atan2(dx, dz), math.tau)))
        return best

    streak = 0
    result = None
    peak = 0.
    for i in range(first+1, stop):
        row = path[i]
        distance, station, heading = project(row)
        peak = max(distance, peak)
        ok = (distance <= eps and heading <= angle and station >= checkpoint and
              forward_m(path[i-1], row) > 0 and gap(row) < gap(path[i-1]))
        streak = streak+1 if ok else 0
        if streak == 100 and result is None:
            result = dict(start_tick=i-99, confirmed_tick=i, gap_m=gap(row), distance_m=distance)
    return dict(usv=u, outcome="confirmed" if result else "unconfirmed", first=first, stop=stop,
                goal=goal, checkpoint_m=checkpoint, tolerance_m=eps, heading_deg=math.degrees(angle),
                initial_gap_m=gap(path[first]), final_gap_m=gap(path[stop-1]),
                peak_offset_m=peak, final_offset_m=project(path[stop-1])[0], confirmed=result,
                reverse_m=sum(max(0., -forward_m(path[i-1], path[i])) for i in range(first+1, stop)),
                transit_decisions=sum(x["data"]["navigation_status"] == "Rejoining"
                                      for x in decisions if first <= x["simulation_tick"] < stop))


def start_review(root):
    """Reconstruct only the static part of previous StartBlocked decisions."""
    water = read(root / "waterway.json")
    boxes = [rect(o) for o in water["objects"] if o["kind"] == "obstacle" and
             o["navigation"] == "blocked" and o["motion_state"] in ("stationary", "region")]
    radius = {o["usv_id"]: o["hull"]["sweptRadius"]
              for o in read(root / "planner_statistics.json")["boats"]}
    result = []
    for x in journal(root, "ReplanningEvents"):
        if x["data"]["status"] != "StartBlocked":
            continue
        p = x["data"]["route"]["start"]
        r = radius[x["usv_id"]]
        clear = free(p["x"], p["z"], water["area_m"]/2, boxes, r)
        result.append(dict(tick=x["simulation_tick"], boat=x["usv_id"], radius=r,
                           static_clear=bool(clear), start=p))
    return result


def traffic_clearance(root):
    """Offline disk clearance at recorded poses only. Never fed to control."""
    paths = {u: trajectory(root, u) for u in BOATS}
    radii = {o["usv_id"]: o["hull"]["radius"]
             for o in read(root / "planner_statistics.json")["boats"]}
    closest = {}
    for tick, row in enumerate(journal(root, "DynamicObstacleGroundTruth")):
        check(row["simulation_tick"] == tick, "traffic clock")
        for o in row["data"]:
            p = o["state"]["position"]
            radius = math.hypot(o["physical_length"], o["physical_width"])/2
            for u in BOATS:
                xy = paths[u][tick]
                gap = math.hypot(xy["x"]-p["x"], xy["z"]-p["y"]) - radii[u] - radius
                if u not in closest or gap < closest[u]["gap_m"]:
                    closest[u] = dict(tick=tick, gap_m=gap, other=o["object_id"])
    return closest


def inspect(a, b):
    base = read(a / "mission_report.json")
    r = read(b / "mission_report.json")
    check(
        base["status"] == "Completed" and base["missionId"] == a.name and r["missionId"] == b.name,
        "baseline or trial ID",
    )
    check(r["status"] in ("Completed", "Failed", "Stopped", "Timeout"), "not sealed")
    comparison = prefix(a, b, round(base["elapsedSeconds"] * 50))
    cfg = read(b / "mission_config.json")
    g = grid(b, read(b / "waterway.json"), cfg["usvs"], SETTINGS)
    boats = track(b, cfg, g, SETTINGS)
    history = {u["id"]: trace(b, u) for u in boats}
    shields = [x["data"] for x in journal(b, "ShieldInterceptions")]
    v = visual(b, cfg, r)
    perf = read(b / "performance.json")
    return dict(
        version="F2-R",
        scope="diagnostic_only",
        allowed_for_inference=False,
        approved_for_dataset=False,
        baseline=a.name,
        mission=b.name,
        code="S02",
        clock=50,
        comparison=comparison,
        seconds=r["elapsedSeconds"],
        status=r["status"],
        error=r["error"].splitlines()[0] if r.get("error") else None,
        shields=shields,
        oracle=read(b / "oracle_intervention_report.json"),
        history=history,
        geometry=g,
        voyage=boats,
        visual=v,
        traffic=traffic(b, g, 50),
        search_rejoin=search_rejoin(b),
        sampled_clearance=traffic_clearance(b),
        buffer=read(b / "dynamic_config.json")["rules"]["buffer"],
        messages={"report_ticks": []},
        sensors=sensor_counts(b, r),
        performance={
            k: perf.get(k)
            for k in ("rtf", "peakQueue", "submitted", "finished", "backpressure", "pressureMs")
        },
        disk_bytes=sum(p.stat().st_size for p in b.rglob("*") if p.is_file()),
        evidence={
            k: digest(trusted_file(b, k))
            for k in (
                *MATCH,
                "mission_report.json",
                "ShieldInterceptions/records.jsonl",
                "AvoidanceDecisions/records.jsonl",
                "ReplanningEvents/records.jsonl",
                "CollisionRisk/records.jsonl",
                "TargetAnnotations/instances.jsonl",
            )
        },
        source={
            k: digest(ROOT / k)
            for k in (
                "Assets/Scripts/USV/LocalCollisionAvoidance.cs",
                "Assets/Scripts/USV/NavigationPath.cs",
                "Assets/Scripts/USV/ConflictGraph.cs",
                "Assets/Scripts/USV/CollisionAvoidanceController.cs",
                "Assets/Scripts/USV/UsvMotionController.cs",
                "Assets/Editor/RevisionChecks.cs",
                "Assets/Editor/Role14PortMenu.cs",
                "Assets/Scripts/DataCollection/CapturePlan.cs",
                "Configs/MaritimeV12/capture.json",
                "Tools/role14_f2.py",
                "Tools/role14_scene_audit.py",
                "Tools/role14_waterway.py",
            )
        },
    )


def plot(e):
    width = 900
    limit = e["seconds"]
    scale = lambda t: 50 + width * t / limit
    s = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 980 235"><rect width="980" height="235" fill="#f1f7fa"/>'
    vmax = max(1, math.ceil(max(x["speed"] for steps in e["history"].values() for x in steps)))
    for i in range(vmax + 1):
        y = 196 - 160 * i / vmax
        s += f'<path stroke="#cbdce6" d="M50 {y}h900"/><text x="18" y="{y+4}">{i}</text>'
    for i in range(0, math.ceil(limit), 5):
        s += f'<text x="{scale(i)}" y="222">{i}s</text>'
    for i, u in enumerate(BOATS):
        pts = " ".join(
            f"{scale(x['tick']/50):.2f},{196-x['speed']*160/vmax:.2f}" for x in e["history"][u]
        )
        col = ["#007b70", "#d88000", "#bd3771"][i]
        s += f'<polyline points="{pts}" fill="none" stroke="{col}" stroke-width="2.3"/><text x="{75+125*i}" y="20" fill="{col}">{u}</text>'
    s += f'<path stroke="#424e69" stroke-dasharray="5 4" d="M{scale(e["comparison"]["seconds"][0])} 32v164"/>'
    return s + "</svg>"


def page(e):
    c = e["comparison"]
    p = e["performance"]
    v = e["visual"]
    s = e["shields"]
    title = "安全联锁中止" if s and e["status"] == "Failed" else e["status"]
    text = f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>F2-R · 续航检查</title>
 <style>body{{max-width:1150px;margin:auto;padding:24px;background:#edf3f5;font:15px/1.65 system-ui;color:#163345}}
 header,section{{padding:22px;margin-bottom:16px;background:white;border-radius:10px}}header{{background:#103346;color:white}}small{{overflow-wrap:anywhere}}h1,h2{{margin:0 0 10px}}table{{width:100%;font-size:14px;border-collapse:collapse}}th{{background:#16465d;color:white}}th,td{{padding:9px;text-align:left;border-bottom:1px solid #cedbe4}}.scroll{{overflow:auto}}img,svg{{width:100%}}a{{color:#05726b}}</style>
 <header>HMR-USV　/　S02　/　F2-R　·　仅供故障诊断
 <h1>{title}　{e['seconds']:.2f} / {c['seconds'][1]:g} s</h1>
 <small>基线 {e['baseline']}<br>延时 {e['mission']}</small></header>
 <section><h2>01　原窗口对照</h2>配置对照 {len(c['identical_inputs'])} 项一致，任务配置仅时长不同。基线前 {c['checked_ticks']} 个仿真步的三艇最大水平位置偏差 {max(c['max_position_delta_m'].values()):.6f} m。匹配结果 {c['prefix_matches']}。"""
    text += tbl("记录|逐条核对|差异", [[k, x["records"], x["different"]] for k, x in c["logs"].items()])
    if "previous" in e:
        old = e["previous"]
        n = old["comparison"]["checked_ticks"]
        text += f"""<h2>F2-R　同预算复核</h2><small>{old['mission']}</small>
        <p>上次 {old['status']}，记录至 {old['seconds']:.2f} s，联锁 {len(old['shields'])} 次。本次 {e['status']}，记录至 {e['seconds']:.2f} s，联锁 {len(s)} 次。
        共同窗口 {n/50:.2f} s，外部交通 {n} 条逐步一致。上表含决策与航迹，控制动作改变时不要求逐步相同。</p>"""
        text += tbl("艇|上次无安全候选次数|本次无安全候选次数", [
            [u, old["unsafe"][u], sum(x["tick"] < n and not x["safe"] for x in e["history"][u])]
            for u in BOATS])
        text += tbl("上次起点受阻|秒|膨胀半径 m|静态复核", [
            [x["boat"], x["tick"]/50, round(x["radius"], 2),
             "静态可用，预测交通覆盖" if x["static_clear"] else "静态不可用"]
            for x in old["start_review"]])
    records = [(tag, source["search_rejoin"]) for tag, source in
               [("上次", e.get("previous")), ("本次", e)] if source]
    text += "<h2>搜索艇 · 原航段回归</h2>" + tbl(
        "记录|倒车投影 m|最大偏离 m|末次偏离 m|退让前 / 航段末距目标 m|回归起始 / 确认 s", [
            [tag + " " + y["usv"], round(y["reverse_m"], 2), round(y["peak_offset_m"], 2),
             round(y["final_offset_m"], 2), f"{y['initial_gap_m']:.2f} / {y['final_gap_m']:.2f}",
             (f"{y['confirmed']['start_tick']/50:.2f} / {y['confirmed']['confirmed_tick']/50:.2f}"
              if y["confirmed"] else "未证实")] for tag, y in records if "goal" in y])
    for tag, y in records:
        if "goal" not in y:
            text += f"<p>{tag}未发生搜索退让或缺少参考线。</p>"
        else:
            text += (f"<p>{tag}按首次退让前已接受的航线独立投影，观察到 {y['stop']/50:.2f} s 或换段前。"
                     f"连续 100 步向前并接近原目标，投影进度至少 {y['checkpoint_m']:.2f} m，"
                     f"偏离 ≤ {y['tolerance_m']:.2f} m，航向误差 ≤ {y['heading_deg']:.1f}°。"
                     "返回航线不代表搜索任务已完成。</p>")
    text += "<p>三艇对地速度 m/s，取避碰决策时刻。虚线为原采集窗口终点。</p>" + plot(e) + "</section><section><h2>02　低速与恢复</h2>"
    text += tbl(
        "艇|航程 m|低速秒数|起止 s|区间决策采样|任务事件|持续恢复",
        [
            [
                b["id"],
                b["distance_m"],
                round(sum(x["seconds"] for x in b["low_speed_intervals"]), 2),
                " / ".join(
                    f"{x['first_tick']/50:.2f}–{(x['last_tick']+1)/50:.2f}"
                    for x in b["low_speed_intervals"]
                )
                or "无",
                " / ".join(amount(x["decision_samples"]) for x in b["low_speed_intervals"]),
                " / ".join(", ".join(x["task_events"]) for x in b["low_speed_intervals"]),
                " / ".join(x["recovery"]["status"] for x in b["low_speed_intervals"]) or "不适用",
            ]
            for b in e["voyage"]
        ],
    )
    text += (
        "<p>低速阈值 0.1 m/s。恢复采用诊断条件，沿艇首前进且连续 2 s 达到 0.5 m/s 且净位移至少 1 m。窗口内未观察到恢复不等于永久停滞。任务状态、实际运动、避碰指令分别记录。</p>"
    )
    def instant(t):
        return "—" if t is None else f"{t/50:.2f}"

    text += tbl("艇|等待被否次数|倒车指令次数|首末指令 s|反向位移 m|末次后前进指令 s|持续前进起点 s|任务关联条数 / 不符", [
        [boat["id"], y["wait_rejected"], y["astern_decisions"],
         instant(y["first_astern"]) + " / " + instant(y["last_astern"]),
         round(y["reverse_distance_m"], 2), instant(y["resume_decision"]),
         instant((y["sustained_forward"] or {}).get("first_tick")),
         str(y["joined_tasks"]) + " / " + str(y["task_mismatches"])]
        for boat in e["voyage"] for y in [boat["yield_review"]]])
    text += tbl("艇|开始退让 s|恢复跟航指令 s|持续前进起点 s|连续 2 秒净位移 m", [
        [boat["id"], instant(x["first_tick"]), instant(x["resume"]),
         instant((x["forward"] or {}).get("first_tick")),
         round(x["forward"]["advance_m"], 2) if x["forward"] else "未证实"]
        for boat in e["voyage"] for x in boat["yield_review"]["episodes"]])
    text += tbl("艇|全程无安全候选次数|对应时刻 s|未通过检查却发出倒车次数", [
        [boat["id"], boat["yield_review"]["unsafe_decisions"],
         " / ".join(instant(x["tick"]) for x in e["history"][boat["id"]] if not x["safe"]) or "无",
         boat["yield_review"]["invalid_astern"]]
        for boat in e["voyage"]])
    text += tbl("艇|首次退让时距当时目标 m|期末距该目标 m|后续已换航段", [
        [boat["id"], round(g["at_retreat_m"], 2), round(g["at_end_m"], 2), "是" if g["replaced"] else "否"]
        for boat in e["voyage"] if (g := boat["yield_review"].get("original_leg"))])
    text += "<p>沿艇首前进不代表已回归航线或完成角色任务。换段后的目标距离不用于评判新任务。</p>"
    text += tbl("艇|最接近的交通对象|秒|已提交瞬时最小净距 m|要求 m", [
        [u, g["other"], g["tick"]/50, round(g["gap_m"], 3), round(e["buffer"], 2)]
        for u, g in e["sampled_clearance"].items()])
    text += """<p>净距只对存档的动态交通外接圆按 50 Hz 离线核对，不含艇间、静态障碍和步间扫掠，也不含被拦截的候选步。</p>
    <p>等待被否按 Wait 候选出现冲突边的决策计。反向位移累计相邻位置沿艇首方向的负投影绝对值。
    恢复跟航前的多次后退与制动合并为一次退让。只有发出回归、跟航或重规划指令，并连续 100 步向前且满足上述速度、位移条件才计持续前进。
    任务日志按同刻实速、上一条已应用动作核对。破折号表示未发生或证据不足。</p>"""
    text += tbl(
        "拒绝前的候选步|艇|对象|净距 m|要求 m|接触|拦截",
        [
            [
                x["candidate_tick"],
                x["subject"],
                x["other"],
                f"{x['gap']:.4f}",
                f"{x['required']:.4f}",
                x["collision"],
                x["intercepted"],
            ]
            for x in s
        ],
    )
    text += "<p>候选步净距来自独立联锁，拒绝后未提交到实际轨迹。完整错误信息保留在原始任务报告内。</p></section><section><h2>03　冲突与换段</h2>"
    text += tbl(
        "艇|秒|请求|状态|说明",
        [
            [b["id"], r["tick"] / 50, r["reason"], r["status"], r["detail"]]
            for b in e["voyage"]
            for r in b["replanning"]
        ],
    )
    text += (
        "<details><summary>展开安全等待决策与当时的观测间距</summary>"
        + tbl(
            "艇|秒|对象|风险|观测净距 m|可行数|动作|原因",
            [
                [
                    u,
                    x["tick"] / 50,
                    x["threat"],
                    x["risk"],
                    x["observed_gap_m"],
                    x["feasible"],
                    x["action"],
                    x["reason"],
                ]
                for u in BOATS
                for x in e["history"][u]
                if x["navigation"] == "SafetyHold"
            ],
        )
        + "</details></section>"
    )
    text += "<section><h2>04　归档核查</h2>" + tbl(
        "艇|RGB 实际/报告|GPS 实际/报告|IMU 实际/报告",
        [
            [u] + [f"{k[sensor]['rows']}/{k[sensor]['reported']}" for sensor in ("rgb", "gps", "imu")]
            for u, k in e["sensors"].items()
        ],
    )
    text += f"""<p>已关联实例 {v['linked']}，缺图 {v['missing_images']}，缺非空掩膜引用 {v['missing_mask_refs']}，标定或 ID 错误 {v['bad_calibration_or_id']}。这里只核对已记录部分，未逐图检查像素内容。RTF {num(p['rtf'])}，完成/提交 {p['finished']}/{p['submitted']}，背压 {p['backpressure']} 次，占用 {e['disk_bytes']/2**20:.1f} MiB。本诊断不批准入库。</p>
 <a href="statistics.json">逐决策 JSON</a>　<a href="SHA256SUMS">校验值</a>
 <p>下图北向上，虚框为任务区域，红圈为低速起点，青、橙、粉为三艇轨迹，蓝色虚线为交通。</p><a href="map.svg"><img src="map.svg" alt="航迹"></a></section></html>"""
    return text


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("baseline")
    ap.add_argument("trial")
    ap.add_argument("--before", help="Previous S02 attempt with the same duration budget")
    args = ap.parse_args()
    st = paths()

    def mission(mid):
        check(re.fullmatch("Mission_[0-9]+T[0-9]+Z_[a-f0-9]{32}", mid), "expected a Mission ID")
        return st.raw_ref("MaritimeV12/S02/" + mid)

    a, b = mission(args.baseline), mission(args.trial)
    previous = mission(args.before) if args.before else None
    roots = (a, b, previous) if previous else (a, b)
    check(len(set(roots)) == len(roots), "duplicate mission")
    before = [snapshot(root) for root in roots]
    data = inspect(a, b)
    if previous:
        old = read(previous / "mission_report.json")
        check(old["missionId"] == previous.name and old["status"] in
              ("Completed", "Failed", "Stopped", "Timeout"), "unsealed comparison")
        n = min(len(trajectory(root, u)) for root in (previous, b) for u in BOATS)
        pair = prefix(previous, b, n, repair=True)
        check(pair["logs"]["DynamicObstacleGroundTruth"] == dict(records=n, different=0),
              "external traffic changed or missing")
        data["previous"] = dict(mission=previous.name, status=old["status"],
                                seconds=old["elapsedSeconds"], comparison=pair,
                                search_rejoin=search_rejoin(previous),
                                start_review=start_review(previous),
                                shields=[x["data"] for x in journal(previous, "ShieldInterceptions")],
                                unsafe={u: sum(x["usv_id"] == u and not x["data"]["safe_candidate"]
                                               for x in journal(previous, "AvoidanceDecisions")
                                               if x["simulation_tick"] < n) for u in BOATS})
    check([snapshot(root) for root in roots] == before, "raw files changed during inspection")
    data["raw_inventory"] = before
    report = page(data)
    chart = svg(data)
    key = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ_") + uuid.uuid4().hex[:8]
    out = st.resolve("SceneAudit/" + key, "experiments", True)
    out.mkdir(parents=True, exist_ok=False)
    dump(out / "statistics.json", data)
    for filename, content in [("index.html", report), ("map.svg", chart)]:
        with (out / filename).open("x", encoding="utf8") as f:
            f.write(content)
    checksums(out)
    print(out)
    print(data["status"], data["seconds"], data["comparison"]["prefix_matches"])


if __name__ == "__main__":
    main()
