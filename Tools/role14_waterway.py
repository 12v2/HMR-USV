"""Read-only, metre-scale geometry from archived WaterwayMap and planner footprints."""
import csv
import math
from collections import Counter, defaultdict
from html import escape as esc
from math import hypot
import numpy as np
from scipy import ndimage
from role14_access import read as J, check, lines


def rows(f):
    if f.suffix == ".csv":
        with f.open(encoding="utf-8-sig") as fp:
            yield from csv.DictReader(fp)
    else:
        yield from lines(f)


def opt(f):
    return J(f) if f.exists() else {}


def quant(xs):
    if not len(xs):
        return None
    return [round(float(x), 3) for x in np.percentile(xs, [0, 10, 50, 90, 100])]


def ratio(n, d):
    return round(float(n) / d, 5) if d else None


def xz(o):
    return [o["x"], o["z"]]


def rect(o):
    x, z = xz(o["position"])
    w, h = xz(o["size"])
    return [x - w / 2, z - h / 2, x + w / 2, z + h / 2]


def box(r):
    x, z, w, h = [r[k] for k in ["x", "y", "width", "height"]]
    return [x - w / 2, z - h / 2, x + w / 2, z + h / 2]


def area(q):
    return max(0, q[2] - q[0]) * max(0, q[3] - q[1])


def common(q, t):
    return [max(q[0], t[0]), max(q[1], t[1]), min(q[2], t[2]), min(q[3], t[3])]


def wet(q, boxes):
    clipped = [common(q, b) for b in boxes if area(common(q, b))]
    cuts = sorted({u for b in clipped for u in b[::2]})
    blocked = 0
    for x, y in zip(cuts, cuts[1:]):
        edge = q[1]
        for z, w in sorted((b[1], b[3]) for b in clipped if b[0] < y and b[2] > x):
            blocked += (y - x) * max(0, w - max(edge, z))
            edge = max(edge, w)
    return round(area(q) - blocked, 3)


def free(X, Z, h, boxes, r):
    ok = (np.abs(X) <= h - r) & (np.abs(Z) <= h - r)
    for l, b, u, t in boxes:
        ok &= ~((X >= l - r) & (X <= u + r) & (Z >= b - r) & (Z <= t + r))
    return ok


def hit(X, Z, x, z, boxes, r=0):
    # Vector slab equivalent of WaterwayMap.Swept.
    X, Z = np.broadcast_arrays(np.asarray(X, dtype=float), np.asarray(Z, dtype=float))
    mask = np.zeros_like(X, dtype=bool)
    for l, b, u, t in boxes:
        lo, hi = 0.0, 1.0
        for a, d, mn, mx in [(X, x - X, l - r, u + r), (Z, z - Z, b - r, t + r)]:
            tiny = abs(d) < 1e-7
            v = np.where(tiny, 1, d)
            lo = np.maximum(
                lo,
                np.where(
                    tiny, np.where((a < mn) | (a > mx), 2.0, 0.0), np.minimum((mn - a) / v, (mx - a) / v)
                ),
            )
            hi = np.minimum(hi, np.where(tiny, 1.0, np.maximum((mn - a) / v, (mx - a) / v)))
        mask |= lo <= hi
    return mask


def runs(ok, vals):
    return [
        [float(vals[g[0]]), float(vals[g[-1]])]
        for g in np.split(np.flatnonzero(ok), np.where(np.diff(np.flatnonzero(ok)) != 1)[0] + 1)
        if len(g)
    ]


def grid(d, water, bc, cfg):
    chart = [
        o
        for o in water["objects"]
        if o["kind"] == "obstacle"
        and o["navigation"] == "blocked"
        and o["motion_state"] in ("stationary", "region")
    ]
    boxes = [rect(o) for o in chart]
    h = water["area_m"] / 2
    q = [-h, -h, h, h]
    code = d.parent.name
    profile = opt(d / "EnvironmentMetadata" / (code + ".json"))
    reg = profile.get("region")
    task = box(reg) if reg else None
    pl = J(d / "planner_config.json")
    g = pl["resolution"]
    axis = np.arange(int(2 * h / g) + 1) * g - h
    X, Z = axis[None, :], axis[:, None]
    nav = opt(d / "navigation.json")
    facts = dict(
        side=2 * h,
        chart_polygon=[[-h, -h], [h, -h], [h, h], [-h, h]],
        chart_m2=area(q),
        static_water_m2=wet(q, boxes),
        task=reg,
        task_polygon=[[task[i], task[j]] for i, j in [(0, 1), (2, 1), (2, 3), (0, 3)]] if task else None,
        task_m2=area(task) if task else None,
        task_water_m2=wet(common(task, q), boxes) if task else None,
        source="EnvironmentMetadata/" + code + ".json region and waterway.json",
        grid_m=g,
        summary_grid_m=nav.get("cell_m"),
        types=Counter(o["object_type"] for o in chart),
        blocked=[dict(id=o["object_id"], type=o["object_type"], xz=rect(o)) for o in chart],
        names=[profile.get(k) for k in ("title", "shoreline", "channel")],
        boats=[],
        independent_basins="unknown",
        visible_water_m2="unknown",
    )
    stats = J(d / "planner_statistics.json")["boats"]
    reach = []
    radii = []
    for b in bc:
        u = b["id"]
        s = next(x for x in stats if x["usv_id"] == u)
        if not s.get("hull"):
            raise ValueError("missing hull " + d.name)
        r = s["hull"]["sweptRadius"]
        radii.append(r)
        check(2 * r > g, "unsupported coarse grid")
        ok = free(X, Z, h, boxes, r)
        labels, count = ndimage.label(ok)
        x, z = xz(b["start"])
        i, j = int(round((x + h) / g)), int(round((z + h) / g))
        ix = np.arange(max(0, i - 2), min(len(axis), i + 3))
        iz = np.arange(max(0, j - 2), min(len(axis), j + 3))
        xx, zz = np.meshgrid(ix, iz)
        xx = xx.ravel()
        zz = zz.ravel()
        allowed = ok[zz, xx] & ~hit(axis[xx], axis[zz], x, z, boxes, r)
        best = np.argmin(np.where(allowed, (axis[xx] - x) ** 2 + (axis[zz] - z) ** 2, np.inf))
        lab = labels[zz[best], xx[best]] if allowed.any() and max(abs(x), abs(z)) <= h - r else -1
        a = labels == lab
        reach.append(a)
        local = a & (X >= task[0]) & (X < task[2]) & (Z >= task[1]) & (Z < task[3]) if task else None
        facts["boats"].append(
            dict(
                id=u,
                spawn=[x, z],
                r=r,
                components=count,
                reach_m2=int(a.sum()) * g * g,
                task_reach_m2=int(local.sum()) * g * g if task else None,
                spawn_in_region=bool(task and task[0] <= x <= task[2] and task[1] <= z <= task[3]),
            )
        )
    shared = reach[0] & reach[1] & reach[2]
    if task:
        inside = (X >= task[0]) & (X < task[2]) & (Z >= task[1]) & (Z < task[3])
        facts["connected_task_patches"] = ndimage.label(shared & inside)[1]
        # Number of independent cut-through strips along the north-south axis, no shared X columns.
        bands = np.flatnonzero((axis >= task[1]) & (axis < task[3]))
        span = runs(shared[bands].all(axis=0) & (axis >= task[0]) & (axis < task[2]), axis)
        facts["through_strips"] = span
        # closed obstacles inside a reachable component imply a local two-sided detour.
        labs, n = ndimage.label(~shared, np.ones((3, 3)))
        outer = set(np.concatenate((labs[0], labs[-1], labs[:, 0], labs[:, -1])))
        facts["bypass_islands"] = sum(i not in outer for i in range(1, n + 1))
        if code in ["S02", "S03", "S04", "S05", "S06"]:
            points = shared & inside
            z, x = np.where(points)
            x = axis[x]
            z = axis[z]
            seen = np.zeros_like(x, bool)
            covered = seen.copy()
            info = []
            for k, o in enumerate(chart):
                if o["object_type"] in ("shoreline", "shoal", "reef", "rock", "island", "islet"):
                    continue
                a, b = xz(o["position"])
                near = (x - a) ** 2 + (z - b) ** 2 <= cfg["range_probe_m"] ** 2
                sight = near & ~hit(x, z, a, b, boxes[:k] + boxes[k + 1 :])
                seen |= sight
                covered |= near
                info.append(
                    dict(
                        id=o["object_id"],
                        type=o["object_type"],
                        los_nodes=int(sight.sum()),
                        blocked_nodes=int((near & ~sight).sum()),
                    )
                )
            facts.update(
                facility=info,
                facility_los_nodes=int(seen.sum()),
                all_near_hidden_nodes=int((covered & ~seen).sum()),
                shared_task_nodes=len(x),
            )
    if code == "S04":
        banks = [rect(o) for o in chart if o["object_type"] == "shoreline"]
        if len(banks) >= 2:
            lo = max(b[1] for b in banks)
            hi = min(b[3] for b in banks)
            line = np.arange(math.ceil(lo), math.floor(hi) + 1, cfg["section_step"])

            def width(z, r):
                left, right = -h + r, h - r
                for x, y, u, w in boxes:
                    if y - r <= z <= w + r:
                        if x - r <= 0 <= u + r:
                            return 0.0
                        if u + r < 0:
                            left = max(left, u + r)
                        else:
                            right = min(right, x - r)
                return right - left

            r = max(radii)
            wid = np.array([width(z, r) for z in line])
            rawwidth = [width(z, 0) for z in line]
            facts["channel"] = dict(
                bank_span=[lo, hi],
                length_m=hi - lo,
                centerline_x=0,
                widths_m=quant(rawwidth),
                center_width_m=quant(wid),
                worst_z=float(line[np.argmin(wid)]),
                meeting_candidate_z=runs(wid > 2 * r, line),
                continuous=bool(wid.min() > 0),
                pier_z=[o["position"]["z"] for o in chart if o["object_type"] == "pier"],
                bends_on_reference=0,
                pier_camera_occlusion="unknown",
                sections=[[float(z), a, float(b)] for z, a, b in zip(line, rawwidth, wid)],
            )
    return facts


def traffic(d, f, hz):
    # sample logged agents at integer seconds. union of collision disks clipped to raw free nodes
    h = f["side"] / 2
    g = f["grid_m"]
    ax = np.arange(int(2 * h / g) + 1) * g - h
    boxes = [o["xz"] for o in f["blocked"]]
    water = free(ax[None, :], ax[:, None], h, boxes, 0)
    areas = []
    routes = defaultdict(list)
    types = {}
    rads = {}
    for x in rows(d / "DynamicObstacleGroundTruth/records.jsonl"):
        check(x["mission_id"] == d.name and x["scenario_id"] == d.parent.name, "traffic ID")
        if x["simulation_tick"] % hz:
            continue
        disk = set()
        for o in x["data"]:
            a = o["state"]["position"]
            xx, z = a["x"], a["y"]
            k = o["object_id"]
            types[k] = o["obstacle_type"]
            routes[k].append([round(xx, 2), round(z, 2)])
            if not o.get("physical_length") or not o.get("physical_width"):
                continue
            r = hypot(o["physical_length"], o["physical_width"]) / 2
            rads[k] = r
            i = np.flatnonzero(abs(ax - xx) <= r)
            j = np.flatnonzero(abs(ax - z) <= r)
            az, ax1 = np.where(
                ((ax[i][None, :] - xx) ** 2 + (ax[j][:, None] - z) ** 2 <= r * r) & water[np.ix_(j, i)]
            )
            disk.update((j[az] * len(ax) + i[ax1]).tolist())
        if len(rads) == len(types):
            areas.append(len(disk) * g * g)
    return dict(
        sample_hz=1,
        occupied_disk_m2=quant(areas),
        samples=len(areas),
        types=types,
        centers=routes,
        radii=rads,
    )


def draw_box(b, color, outline="none", dashes=""):
    l, z, r, v = b
    return f'<rect x="{l}" y="{-v}" width="{r-l}" height="{v-z}" fill="{color}" stroke="{outline}" stroke-width="1.6" stroke-dasharray="{dashes}"/>'


colors = ["#12f0cc", "#ffaf4a", "#ff76a9"]


def svg(e):
    g = e["geometry"]
    h = g["side"] / 2
    u = h / 230
    res = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{-h-8*u} {-h-8*u} {2*h+16*u} {2*h+53*u}" style="background:#102e40;font-family:system-ui"><title>{e["code"]} X east Z north</title>'

    def line(coords, col, w=1.7, dash="none"):
        pts = " ".join(f"{x:.2f},{-z:.2f}" for x, z in coords)
        return f'<polyline fill="none" stroke="{col}" stroke-width="{w*u}" stroke-dasharray="{dash}" points="{pts}"/>'

    def circ(x, z, r, col, text, fill="none"):
        return f'<circle cx="{x}" cy="{-z}" r="{r*u}" stroke="{col}" stroke-width="{1.35*u}" fill="{fill}"><title>{esc(str(text))}</title></circle>'

    def text(x, z, v):
        return f'<text x="{x}" y="{-z}" fill="white" font-size="{11*u}">{esc(str(v))}</text>'

    res += draw_box([-h, -h, h, h], "#165268", "#94b9c5")
    for x in range(-int(h // 50) * 50, int(h) + 1, 50):
        res += line([(x, -h), (x, h)], "#26647a", 0.6) + line([(-h, x), (h, x)], "#26647a", 0.6)
    for o in g["blocked"]:
        res += (
            "<g><title>"
            + esc(o["type"] + " · " + o["id"])
            + "</title>"
            + draw_box(
                o["xz"],
                "#d1be96"
                if o["type"] in ("shoreline", "rock", "island", "shoal", "reef", "islet")
                else "#e7edf0",
            )
            + "</g>"
        )
    if g.get("channel"):
        res += line([(0, z) for z in g["channel"]["bank_span"]], "#82dbfc", 1, "3 3")
    if g["task"]:
        a, b, c, k = g["task_polygon"][0] + g["task_polygon"][2]
        res += draw_box([a, b, c, k], "none", "#ffda69", "5 3")
    if e:
        for i, pts in e["traffic"]["centers"].items():
            if pts:
                res += line(pts, "#abceed", 1.1, "3 2") + circ(*pts[0], 2, "#abceed", i)
        for i, b in enumerate(e["voyage"]):
            col = colors[i]
            res += line(b["track"], col, 2.6)
            if b["track"]:
                res += circ(*b["track"][-1], 2.4, col, b["id"] + " end", col)
            for interval in b["low_speed_intervals"]:
                res += circ(*interval["xz"], 5, "#ff624c", interval)
        for m in e["visual"]["marks"]:
            res += circ(
                *m["xz"],
                3 if m["kind"] == "首见" else 4,
                "#fff176" if m["kind"] == "首见" else "#ef97ff",
                str(m),
            )
        for uid, t in e["messages"]["report_ticks"]:
            for i, b in enumerate(e["voyage"]):
                if b["id"] == uid:
                    res += circ(
                        *b["track"][min(round(2 * t / e["clock"]), len(b["track"]) - 1)],
                        6,
                        "#fff",
                        "Report • approx.",
                    )
    for i, b in enumerate(g["boats"]):
        res += circ(*b["spawn"], 4, colors[i], b["id"] + " start", "#103044")
    z = -h - 20 * u
    res += (
        line([(-h, z), (-h + 50, z)], "white", 2)
        + text(-h + 50 + 6 * u, z - 4 * u, "50 m")
        + text(h - 235 * u, z - 4 * u, "X →   +Z ↑    " + "logged   " + e["code"])
    )
    return res + "</svg>"
