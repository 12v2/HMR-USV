"""Single-mission chart, movement and observation audit for Role14. Offline evidence only."""
import argparse, math, re, uuid, shutil
from datetime import datetime, timezone
from collections import Counter, defaultdict
import itertools
from html import escape as esc
import numpy as np
from hmr_storage import paths
from role14_access import Archive, ROOT, read as J, check, lines
from role14_e3a import digest as H, snapshot, dump
from role14_e3b import OFFLINE
from role14_e3c import verify_actions, checksums, PLAN
from role14_e3d1 import arrived

from role14_waterway import grid, traffic, svg, quant, ratio, rows, opt, box, runs, xz


def track(d, meta, chart, cfg):
    hz = meta["simulationHz"]
    budget = meta["durationSeconds"]
    duration = J(d / "mission_report.json")["elapsedSeconds"]
    plans = J(d / "planner_statistics.json")["boats"]
    result = []
    nav = defaultdict(Counter)
    for a in rows(d / "NavigationLogs/state.jsonl"):
        nav[a["usv_id"]][a["avoidance"]] += 1
    events = {x["usv_id"]: x["event"] for x in rows(d / "Task/events.csv")}
    for k, b in enumerate(meta["usvs"]):
        u = b["id"]
        s = next(i for i in plans if i["usv_id"] == u)
        obs = list(rows(d / u / "GroundTruth/actual_path.jsonl"))
        check(
            obs
            and all(
                x["mission_id"] == d.name
                and x["usv_id"] == u
                and x["scenario_id"] == d.parent.name
                and x["role_id"] == b["role"]
                for x in obs
            ),
            "path association " + u,
        )
        t = np.array([a["simulation_tick"] for a in obs])
        xy = np.array([[a["x"], a["z"]] for a in obs])
        v = np.array([a["ground_speed_m_s"] for a in obs])
        status = Counter(a["navigation_status"] for a in obs)
        delta = np.diff(t)
        dist = np.linalg.norm(np.diff(xy, axis=0), axis=1)
        check(
            t[0] == 0
            and np.all(delta == 1)
            and len(t) == round(hz * duration)
            and np.all(np.isfinite(xy))
            and np.all(np.isfinite(v)),
            "incomplete or invalid trajectory " + u,
        )
        length = float(dist[delta == 1].sum())
        r = s["hull"]["sweptRadius"]
        margin = chart["side"] / 2 - r - np.max(np.abs(xy), axis=1)
        hitids = np.flatnonzero(margin <= 1e-5)
        completed = next(
            (a["simulation_tick"] / hz for a in obs if a["navigation_status"] == "Completed"), None
        )
        dt = v >= cfg["wait_mps"]
        cruise = float(v[dt].mean()) if dt.any() else 0
        end = events.get(u, "unknown")
        ref = chart["task"]
        foot = None
        if ref:
            l, z, h, q = box(ref)
            slack = np.min([xy[:, 0] - l, h - xy[:, 0], xy[:, 1] - z, q - xy[:, 1]], axis=0)
            idx = np.flatnonzero(slack <= 0)
            foot = float(t[idx[0]] / hz) if len(idx) else None
        result.append(
            dict(
                id=u,
                role=b["role"],
                samples=len(obs),
                tick_gaps=int((delta != 1).sum()),
                status=status,
                planner=s["status"],
                plan_m=s["smoothed_length_m"],
                plan_eta=s["eta_s"],
                elapsed_s=duration,
                budget_s=budget,
                average_mps=ratio(length, duration),
                moving_mps=cruise,
                distance_m=length,
                wait=ratio(int((~dt).sum()), len(obs)),
                wait_after_arrival=ratio(
                    sum(
                        a["navigation_status"] == "Completed" and a["ground_speed_m_s"] < cfg["wait_mps"]
                        for a in obs
                    ),
                    len(obs),
                ),
                cruise_need_m=budget * cruise,
                margin_m=float(margin.min()),
                boundary_contact_s=float(t[hitids[0]] / hz) if len(hitids) else None,
                first_outside_region_s=foot,
                arrival_s=completed,
                action=nav[u],
                terminal_event=end,
                boundary_turn="unknown" if len(hitids) else "no_contact",
                **low_speed(d, u, t, xy, v, dt, hz),
                track=xy[:: max(1, hz // 2)].round(3).tolist() + [xy[-1].tolist()],
            )
        )
    return result


def low_speed(d, u, t, xy, v, moving, hz):
    """Join only logged decisions within the interval. Do not infer causes between samples."""

    def journal(folder):
        for row in rows(d / folder / "records.jsonl"):
            check(
                row["mission_id"] == d.name and row["scenario_id"] == d.parent.name, folder + " identity"
            )
            if row["usv_id"] == u:
                yield row["simulation_tick"], row["data"]

    decisions = list(journal("AvoidanceDecisions"))
    plans = [
        dict(tick=k, reason=a["replanning_reason"], status=a["status"], detail=a["detail"])
        for k, a in journal("ReplanningEvents")
    ]
    episodes = []
    for start, end in runs(~moving, t):
        i, j = int(start), int(end)
        reasons = Counter(
            a["navigation_status"] + "/" + a["avoidance_action"] + "/" + a["reason"]
            for k, a in decisions
            if i <= k <= j
        )
        obstacles = Counter(a.get("most_dangerous", "unknown") for k, a in decisions if i <= k <= j)
        episodes.append(
            dict(
                first_tick=i,
                last_tick=j,
                seconds=(j - i + 1) / hz,
                xz=xy[i].tolist(),
                decision_samples=reasons,
                reported_threats=obstacles,
                resumed_tick=j + 1 if j + 1 < len(t) else None,
                end="window_censored" if j + 1 == len(t) else "speed_recovered",
            )
        )
    return dict(low_speed_intervals=episodes, replanning=plans)


def msgs(a):
    transitions = []
    sends = Counter()
    reports = []
    broadcast = 0
    for u in sorted(a.boats):
        tasks = list(rows(a.p / u / "TaskEvents.jsonl"))
        for e in tasks:
            check(
                e["mission_id"] == a.mid and e["usv_id"] == u and e["role_id"] == a.mapping[u],
                "task association",
            )
            if e["event_type"] == "REPORT_CANDIDATE":
                reports.append([u, e["simulation_tick"]])
        for x in rows(a.p / u / "Communication/messages.jsonl"):
            if x["direction"] != "send":
                continue
            if x["message_type"] == "PEER_STATUS":
                broadcast += 1
            else:
                sends[x["message_type"]] += 1
        for x in a.task_inbox[u]:
            if x["message_type"] not in (
                "RECOGNITION_REQUEST",
                "TRACKING_REQUEST",
                "REACQUISITION_REQUEST",
                "HANDOFF_REQUEST",
            ):
                continue
            before = next(
                (y for y in reversed(tasks) if y["timestamp_ns"] < x["available_timestamp_ns"]), None
            )
            response = next(
                (
                    y
                    for y in tasks
                    if y["parent_event_id"] == x["message_id"]
                    and arrived(x, u, y["correlation_id"], y["timestamp_ns"])
                ),
                None,
            )
            if response and before and response["event_type"] != before["event_type"]:
                transitions.append(
                    dict(
                        boat=u,
                        type=x["message_type"],
                        parent=x["message_id"],
                        received=x["simulation_tick"],
                        tick=response["simulation_tick"],
                        before=before["event_type"],
                        after=response["event_type"],
                    )
                )
    return dict(sent=sends, peer_status=broadcast, transitions=transitions, report_ticks=reports)


def visual(d, mc, report):
    hz = mc["simulationHz"]
    nt = report["targets"]
    dur = report["elapsedSeconds"]
    camera_rows = list(rows(d / "GroundTruth/cameras.csv"))
    cams = {(x["usv_id"], int(x["frame_id"])): x for x in camera_rows}
    check(
        len(cams) == len(camera_rows)
        and all(x["mission_id"] == d.name and x["scenario_id"] == d.parent.name for x in camera_rows),
        "camera identity",
    )
    seen = defaultdict(lambda: defaultdict(dict))
    mark = []
    counts = Counter()
    bad = 0
    uids = [b["id"] for b in mc["usvs"]]
    missing = 0
    images = 0
    linked = 0
    missing_masks = 0
    roles = {b["id"]: b["role"] for b in mc["usvs"]}
    frame_index = {
        (u, int(r["simulation_tick"])): r for u in roles for r in rows(d / u / "RGB/frames.csv")
    }
    for x in rows(d / "TargetAnnotations/instances.jsonl"):
        u, t = x["usv_id"], x["simulation_tick"]
        k = (u, x["frame_id"])
        row = frame_index.get((u, t))
        check(
            row
            and k in cams
            and x["mission_id"] == d.name
            and x["scenario_id"] == d.parent.name
            and x["role_id"] == roles[u]
            and x["sensor_id"] == "rgb"
            and cams[k]["timestamp_utc"] == x["timestamp_utc"] == row["timestamp_utc"]
            and int(row["frame_id"]) == k[1]
            and x["image_ref"] == u + "/RGB/" + row["file"],
            "instance association",
        )
        if x.get("mask_ref") and not (d / x["mask_ref"]).is_file():
            missing_masks += 1
        check(x["target_id"] not in seen[u][t], "duplicate instance")
        seen[u][t][x["target_id"]] = x
        if x["target_visible"]:
            counts[x["visual_class"]] += 1
        linked += 1
    byboat = []
    first = {}
    gap_count = 0
    perms = []
    for b in mc["usvs"]:
        u = b["id"]
        frames = list(rows(d / u / "RGB/frames.csv"))
        config = b["camera"]
        ct = next(z["rgb"] for z in report["usvs"] if z["usvId"] == u)
        calib = [x for (w, i), x in cams.items() if w == u]
        expected = (
            math.ceil(mc["durationSeconds"] * config["hz"]) if report["status"] == "Completed" else None
        )
        lost = 0
        pix = []
        ds = []
        visible = set()
        valid_ticks = set()
        new = []
        empty = 0
        last = {}
        gaps = 0
        reentry = 0
        invalid = 0
        initial = None
        for i, r in enumerate(frames):
            t = int(r["simulation_tick"])
            k = u, int(r["frame_id"])
            if not (d / u / "RGB" / r["file"]).is_file():
                lost += 1
            vv = seen[u][t]
            if len(vv) != nt or k not in cams or cams[k]["timestamp_utc"] != r["timestamp_utc"]:
                invalid += 1
                last = {}
                continue
            valid_ticks.add(t)
            ids = {z for z, o in vv.items() if o["target_visible"]}
            if i == 0:
                initial = len(ids)
            elif ids - visible:
                new.append(t / hz)
            empty += int(not ids)
            for z, o in vv.items():
                state = (
                    "visible"
                    if o["target_visible"]
                    else ("full" if o["projected_pixels"] > 0 else "off")
                )
                if state == "visible":
                    ds.append(o["distance_m"])
                    pix.append(o["visible_pixels"])
                    if z not in first or t < first[z]["t"]:
                        first[z] = dict(kind="首见", u=u, t=t, id=z, xz=xz(o["position"]))
                    if last.get(z) == "full":
                        gaps += 1
                        mark.append(dict(kind="遮挡后重现", u=u, t=t, id=z, xz=xz(o["position"])))
                    if last.get(z) == "off":
                        reentry += 1
                    last[z] = state
                elif z in last:
                    last[z] = state if last[z] in ("visible", state) else "mixed"
            visible |= ids
        images += len(frames)
        missing += lost
        gap_count += gaps
        usable = len(frames) - invalid
        if usable:
            perms.append(valid_ticks)
        fov = lambda k: quant([float(x[k]) for x in calib])
        byboat.append(
            dict(
                id=u,
                role=b["role"],
                index=len(frames),
                missing=lost,
                reported=ct,
                expected_if_enabled=expected,
                resolution=sorted(set((x["width"], x["height"]) for x in calib)),
                hz=config["hz"],
                vfov=fov("vfov_deg"),
                hfov=fov("hfov_deg"),
                nominal_v=config["verticalFovDeg"],
                nominal_h=math.degrees(
                    2
                    * math.atan(
                        math.tan(math.radians(config["verticalFovDeg"] / 2))
                        * config["width"]
                        / config["height"]
                    )
                ),
                first=initial,
                targets=nt,
                new_s=new[0] if new else None,
                empty=empty,
                valid_frames=usable,
                empty_ratio=ratio(empty, usable),
                invalid=invalid,
                visible=len(ds),
                distinct_ids=len(visible),
                distance_m=quant(ds),
                pixels=quant(pix),
                full_returns=gaps if usable else None,
                off_returns=reentry if usable else None,
            )
        )
    common_ticks = sorted(set.intersection(*perms)) if len(perms) == 3 else []
    unique = Counter()
    paironly = Counter()
    hist = Counter()
    angles = []
    pairs = defaultdict(list)
    tri = 0
    angles3 = []
    for t in common_ticks:
        if any(len(seen[u][t]) != nt for u in uids):
            continue
        objects = set(seen[uids[0]][t])
        check(all(set(seen[u][t]) == objects for u in uids), "cross-boat target set mismatch")
        for obj in sorted(objects):
            us = [u for u in uids if seen[u][t][obj]["target_visible"]]
            hist[len(us)] += 1
            if len(us) == 1:
                unique[us[0]] += 1
            if len(us) == 2:
                paironly["+".join(us)] += 1
            if len(us) == 3:
                rays = []
                for u in us:
                    x = seen[u][t][obj]
                    cam = cams[u, x["frame_id"]]
                    pos = x["position"]
                    rays.append([float(cam["world_" + k]) - pos[k] for k in "xyz"])
                aa = []
                for i, j in itertools.combinations(range(3), 2):
                    v1, v2 = rays[i], rays[j]
                    angle = math.degrees(
                        math.acos(
                            np.clip(
                                np.dot(v1, v2) / max(1e-10, np.linalg.norm(v1) * np.linalg.norm(v2)),
                                -1,
                                1,
                            )
                        )
                    )
                    aa.append(angle)
                    pairs[us[i] + "-" + us[j]].append(angle)
                angles += aa
                angles3.append(max(aa))
                tri += 1
    sector = [x for f in sorted((d / "RoleTasks/SearchCoverage").glob("*.jsonl")) for x in rows(f)]
    geom = None
    if sector:
        best = max(sector, key=lambda k: k["covered_cells"])
        geom = dict(
            centers=best["covered_cells"],
            cells=best["cells"],
            fraction=ratio(best["covered_cells"], best["cells"]),
        )
    return dict(
        boats=byboat,
        target_count=nt,
        visible_classes=counts,
        first_events={k: x["t"] for k, x in first.items()},
        marks=sorted(mark + list(first.values()), key=lambda x: x["t"]),
        union_first=sum(x["t"] == 0 for x in first.values()) if images else None,
        union_new_s=min((x["t"] / hz for x in first.values() if x["t"] > 0), default=None),
        unique_per_boat=unique,
        pair_only=paironly,
        target_ticks=sum(hist.values()),
        joint_2plus=hist[2] + hist[3],
        first_minute_equiv=ratio(len(first) * 60, dur) if images else None,
        return_minute_equiv=ratio(gap_count * 60, dur) if images else None,
        common_ticks=len(common_ticks),
        hist=hist,
        tri=tri,
        n_visible=sum(hist[i] for i in (1, 2, 3)),
        three_max_deg=quant(angles3),
        three_pairs_deg=quant(angles),
        pair_deg={k: quant(z) for k, z in pairs.items()},
        frustum=geom,
        water_after_occlusion_m2="unknown",
        images=images,
        missing_images=missing,
        missing_mask_refs=missing_masks,
        linked=linked,
        bad_calibration_or_id=bad,
    )


def num(v):
    if v is None:
        return "unknown"
    return f"{v:,.2f}" if isinstance(v, float) else str(v)


def dist(v):
    return " / ".join(map(num, v[1:4])) if v else "unknown"


def amount(d):
    return " · ".join(f"{k} ×{n}" for k, n in d.items()) or "—"


def tbl(header, rows_):
    def line(cells, tag):
        return "<tr>" + "".join(f"<{tag}>{esc(num(c))}</{tag}>" for c in cells) + "</tr>"

    return (
        '<div class="scroll"><table>'
        + line(header.split("|"), "th")
        + "".join(line(row, "td") for row in rows_)
        + "</table></div>"
    )


def page(e):
    g, v, boats, msg = e["geometry"], e["visual"], e["voyage"], e["messages"]
    p = e["performance"]
    c = e["provenance"]
    t = g["task"]
    hz = e["clock"]
    h = f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
 <title>F1 场景与采集审查 · {e['code']}</title>
 <style>body{{margin:0;background:#edf3f5;color:#123749;font:15px/1.7 "Microsoft YaHei",sans-serif}}
 header{{background:#103346;color:#fff;padding:24px 4vw;border-bottom:5px solid #1fb69e}}
 main{{max-width:1380px;margin:auto;padding:1em 3vw}}section{{background:white;padding:18px;margin:16px 0}}
 h2{{font-size:20px;color:#087467;margin:4px 0 15px}}h1{{margin:4px 0}}.pair{{display:grid;grid-template-columns:38% 60%;gap:2%}}
 .scroll{{overflow:auto}}table{{border-collapse:collapse;width:100%;font-size:14px;font-variant-numeric:tabular-nums}}
 th,td{{text-align:left;padding:9px;border-bottom:1px solid #d6e4e8}}th{{color:white;background:#22556a}}
 tr:nth-child(odd){{background:#f2f8f9}}small{{overflow-wrap:anywhere}}img{{width:100%}}a{{color:#087467}}
 @media(max-width:850px){{.pair{{display:block}}}}</style>
 <header>HMR-USV　/　Role14　/　F1　·　只读航次复核<h1>{e['code']}　{esc(g['names'][0] or '')}　·　{e['seconds']:g} s</h1>
 <small>{e['mission']}　·　{esc(e['experiment'])}　·　{esc(e['domain'])}</small></header><main>
 <section class="pair"><a href="map.svg"><img src="map.svg" alt="任务区和艇迹"></a><div>
 <h2>01　空间与可达性</h2>
 导航外框 {g['side']:g} × {g['side']:g} m，静态水域 {num(g['static_water_m2'])} m²。任务矩形 {str(t['width'])+' × '+str(t['height'])+' m' if t else 'unknown'}，区内静水 {num(g['task_water_m2'])} m²。"""
    h += tbl(
        "艇|出生 X,Z|安全半径 m|连通 m²|区内连通 m²",
        [[x[k] for k in ["id", "spawn", "r", "reach_m2", "task_reach_m2"]] for x in g["boats"]],
    )
    h += f"""<p>按注册的静态禁航矩形裁剪并集。复用规划器 {g['grid_m']:g} m 格点和每艇 sweptRadius，安全距离只扣一次。四邻域连通为估计，不能保证逐点转弯可行。动态船舶外接圆占水 P10/50/90 为 {dist(e['traffic']['occupied_disk_m2'])} m²，独立于静态可达面积。</p>
 青、橙、粉依次代表 01、02、03。空心圈出生，实点终点，红圈低速段起点，黄圈目标首见，紫圈遮挡重现，白圈上报艇位约值。黄虚框任务区，浅色矩形不可航。北向上，图示 50 m 标尺。"""
    if "facility" in g:
        h += f"<p>三艇共通节点 {g['shared_task_nodes']}，{e['criteria']['range_probe_m']} m 内可连通至少一个设施中心的平面视线节点 {g['facility_los_nodes']}，附近设施全挡 {g['all_near_hidden_nodes']}。不计高度。独立港池数量 unknown。</p>"
    if "channel" in g:
        ch = g["channel"]
        h += f"<p>双岸重叠 {num(ch['length_m'])} m，X=0 断面最小 / 中位宽 {num(ch['widths_m'][0])} / {num(ch['widths_m'][2])} m。扣最大艇安全半径后中心可用 {num(ch['center_width_m'][0])} / {num(ch['center_width_m'][2])} m。桥墩 Z {sorted(set(ch['pier_z']))}。</p>"
    h += "</div></section><section><h2>02　实际航行与低速区间</h2>"
    h += tbl(
        "艇 / 角色|航程 m|均速 / 移动均速 m/s|初始规划 m|外界余量 m|首次触边 s|到点 s|低速 %|到点后低速 %|换段或重规划|终止事件",
        [
            [
                x["id"] + " " + x["role"],
                x["distance_m"],
                num(x["average_mps"]) + " / " + num(x["moving_mps"]),
                x["plan_m"],
                x["margin_m"],
                x["boundary_contact_s"] if x["boundary_contact_s"] != None else "未触",
                x["arrival_s"] if x["arrival_s"] != None else "未到",
                100 * x["wait"],
                100 * x["wait_after_arrival"],
                amount(Counter(a["status"] for a in x["replanning"])),
                x["terminal_event"],
            ]
            for x in boats
        ],
    )
    h += f"<p>按 {hz} Hz 连续轨迹求和。低速指对地速度低于 {e['criteria']['wait_mps']} m/s，以全部轨迹步为分母。仅列同时段的决策采样，不推断两次决策之间的原因。窗口结束时仍低速的区间，恢复情况未知。</p>"
    h += tbl(
        "艇|低速起止 s（右端不含）|秒|状态 / 动作 / 原因及样本数|主要风险对象|恢复",
        [
            [
                x["id"],
                f"{a['first_tick']/hz:.2f}–{(a['last_tick']+1)/hz:.2f}",
                a["seconds"],
                amount(a["decision_samples"]),
                amount(a["reported_threats"]),
                "窗口结束，恢复未知" if a["resumed_tick"] == None else f"{a['resumed_tick']/hz:.2f} s",
            ]
            for x in boats
            for a in x["low_speed_intervals"]
        ],
    )
    h += "</section><section><h2>03　搜索、识别和跟踪证据</h2>"
    h += tbl(
        "艇|有效 / RGB|首帧 / 目标|首次新增 s|空帧|可见实例行|距离 m|可见像素|全挡重现 / 出画返回",
        [
            [
                b["id"],
                f"{b['valid_frames']}/{b['index']}",
                f"{b['first']}/{b['targets']}" if b["targets"] else "无目标",
                b["new_s"] if b["new_s"] != None else "未新增",
                b["empty"],
                b["visible"],
                dist(b["distance_m"]),
                dist(b["pixels"]),
                f"{b['full_returns']} / {b['off_returns']}",
            ]
            for b in v["boats"]
        ],
    )
    h += f"""<p>联合首帧可见 {v['union_first']} 个，目标总数 {v['target_count']}。距离、像素、夹角按 P10 / P50 / P90。几何首见按目标 ID 取三艇最早 tick。全挡重现要求可见→仍有投影但不可见→可见，混合缺口不归因。联合首见 {num(v['first_minute_equiv'])} 次/分钟，各艇全挡重现共 {num(v['return_minute_equiv'])} 次/分钟，按窗口折算。</p>"""
    if v["frustum"]:
        h += f"<p>几何视锥格心 {v['frustum']['centers']}/{v['frustum']['cells']}。遮挡后可见水面面积 unknown。</p>"
    h += "</section><section><h2>04　共同观测、互补与任务响应</h2>"
    h += f"""同步 {v['common_ticks']} 个时刻，共 {v['target_ticks']} 个目标时刻。至少两艇可见 {v['joint_2plus']}，其中三艇 {v['tri']}。只一艇可见 {v['hist'][1]}，均不可见 {v['hist'][0]}。独有观测分布 {esc(amount(v['unique_per_boat']))}。三艇共视时每组取三个光心夹角，分布 {dist(v['three_pairs_deg'])}°。
 <p>任务发送 {esc(amount(msg['sent']))}。另有 {msg['peer_status']} 条状态广播未计入。以下仅含通过权限和时间校验、同关联链且父消息匹配的后续状态变化，不证明消息造成航迹改变。几何标签不作艇载输入。</p>"""
    h += tbl(
        "接收艇|请求|接收 tick|响应 tick|之前|之后",
        [
            [x[k] for k in ("boat", "type", "received", "tick", "before", "after")]
            for x in msg["transitions"]
        ],
    )
    h += f"""</section><section><h2>05　数据质量与版本</h2>
 <p>RGB {v['images']} 张，缺文件 {v['missing_images']}，已关联实例 {v['linked']}，缺非空掩膜引用 {v['missing_mask_refs']}。检查文件存在及关联，不保证图像像素质量。RTF {num(p.get('rtf'))}，峰值队列 {num(p.get('peakQueue'))}，背压 {num(p.get('backpressure'))} 次，累计 {num(p.get('pressureMs'))} ms。航次 {e['disk_bytes']/2**20:.1f} MiB。</p>
 <p>有来源记录的 C# 匹配 {c['matches']}/{c['total']}。未列源文件不作保证。联锁记录 {num(e['shield_rows'])}，协议 {esc(e['protocol'])}。仅供离线复核，未进行人工批准。</p>
 <a href="statistics.json">完整 JSON</a>　<a href="SHA256SUMS">校验清单</a></section></main></html>"""
    return h


def provenance(raw):
    f = raw / "Provenance/sha256.csv"
    src = {
        r["project_relative_path"].replace(chr(92), "/"): r["sha256"]
        for r in rows(f)
        if r["project_relative_path"].endswith(".cs")
    }
    diff = []
    for k, v in src.items():
        p = (ROOT / k).resolve()
        check(p.is_relative_to(ROOT), "source path")
        if not p.is_file() or H(p) != v:
            diff.append(k)
    return dict(total=len(src), matches=len(src) - len(diff), different=diff, manifest_hash=H(f))


def audit(raw):
    before = snapshot(raw)
    # Enforce existing sensor, identity, P2P and Oracle boundary. No fallback on failed admission.
    a = Archive(raw)
    check(
        a.new and a.sc == raw.parent.name and all(b["rgb"] > 0 for b in a.report["usvs"]),
        "requires Role14 Collection with matched scenario",
    )
    settings = a.settings
    cfg = dict(wait_mps=0.1, section_step=1, range_probe_m=settings["range"])
    actions = verify_actions(raw, a.report) if (raw / PLAN).exists() else None
    chart = grid(raw, J(raw / "waterway.json"), a.cfg["usvs"], cfg)
    vis = visual(raw, a.cfg, a.report)
    check(
        all(
            not b["invalid"] and b["index"] == b["reported"] and b["index"] == b["expected_if_enabled"]
            for b in vis["boats"]
        ),
        "incomplete frames or labels",
    )
    shield = raw / "ShieldInterceptions/records.jsonl"
    research = J(raw / "research.json")
    e = dict(
        **OFFLINE,
        version="F1.0",
        mission=a.mid,
        edition=raw.parent.parent.name,
        code=a.sc,
        experiment=research.get("experimentId", "unknown"),
        domain=research.get("domain", "unknown"),
        seconds=a.report["elapsedSeconds"],
        clock=a.hz,
        criteria=cfg,
        geometry=chart,
        voyage=track(raw, a.cfg, chart, cfg),
        traffic=traffic(raw, chart, a.hz),
        visual=vis,
        messages=msgs(a),
        role_capture=actions,
        sensor_counts=a.report["usvs"],
        performance={k: v for k, v in opt(raw / "performance.json").items() if k != "options"},
        disk_bytes=sum(f.stat().st_size for f in raw.rglob("*") if f.is_file()),
        provenance=provenance(raw),
        protocol=settings["protocol_id"],
        shield_rows=sum(1 for x in lines(shield)) if shield.is_file() else None,
        source_sha256={
            k: H(raw / k)
            for k in [
                "mission_report.json",
                "scenario.json",
                "capture_settings.json",
                "mission_config.json",
                "planner_config.json",
                "planner_statistics.json",
                "waterway.json",
                "GroundTruth/cameras.csv",
                "TargetAnnotations/instances.jsonl",
                "ReplanningEvents/records.jsonl",
                "AvoidanceDecisions/records.jsonl",
                "EnvironmentMetadata/" + a.sc + ".json",
                PLAN,
            ]
            if (raw / k).is_file()
        },
        tools_sha256={
            k: H(ROOT / "Tools" / k)
            for k in [
                "role14_scene_audit.py",
                "role14_waterway.py",
                "role14_access.py",
                "role14_e3c.py",
                "role14_e3d1.py",
            ]
        },
        raw_inventory=before,
    )
    check(snapshot(raw) == before, "archive changed while reading")
    return e


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mission", help="Exact completed Collection Mission ID")
    parser.add_argument("--scenario", default="S02", choices=[f"S{i:02d}" for i in range(1, 11)])
    args = parser.parse_args()
    check(re.fullmatch(r"Mission_[0-9]+T[0-9]+Z_[a-f0-9]{32}", args.mission), "mission ID")
    st = paths()
    raw = st.raw_ref("MaritimeV12/" + args.scenario + "/" + args.mission)
    label = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ_") + uuid.uuid4().hex[:8]
    out = st.resolve("SceneAudit/" + label, "experiments", True)
    check(shutil.disk_usage(st.root).free > 256 * 1024**2, "low disk space")
    data = audit(raw)
    html = page(data)
    chart = svg(data)
    out.mkdir(parents=True, exist_ok=False)
    print(out, flush=True)
    dump(out / "statistics.json", data)
    for k, text in [("map.svg", chart), ("index.html", html)]:
        with (out / k).open("x", encoding="utf8") as f:
            f.write(text)
    checksums(out)
    print("F1", args.mission, data["visual"]["images"], data["visual"]["linked"])


if __name__ == "__main__":
    main()
