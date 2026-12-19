"""Read-only P2a regression checks. Pass a closed Mission_* directory."""
import argparse
from collections import defaultdict
from contextlib import redirect_stdout
import csv
import io
import json
import math
from pathlib import Path

import numpy as np
from PIL import Image

from benchmark_qa import check_visibility
from input_policy import instant
from verify_mission import check, verify


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def lines(path):
    with path.open(encoding="utf-8-sig") as stream:
        return [json.loads(s) for s in stream if s.strip()]


def rows(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def vector(d, prefix="", fields="xyz"):
    return np.array([float(d[prefix+k]) for k in fields])


def rotate(q, v):
    t = 2*np.cross(q[:3], v)
    return v + q[3]*t + np.cross(q[:3], t)


def angular_velocity(previous, current, dt):
    # Quaternion log of inverse(previous) * current, expressed in body axes.
    vec = previous[3]*current[:3]-current[3]*previous[:3]-np.cross(previous[:3], current[:3])
    w = np.dot(previous, current)
    if w < 0:
        vec, w = -vec, -w
    length = np.linalg.norm(vec)
    return vec * (2*math.atan2(length,w)/(length*dt)) if length else vec


def ecef(point):
    lat = math.radians(float(point["latitude_deg"]))
    lon = math.radians(float(point["longitude_deg"]))
    alt = float(point["altitude_wgs84_m"])
    e2 = 1-(1-1/298.257223563)**2
    n = 6378137/math.sqrt(1-e2*math.sin(lat)**2)
    return np.array([(n+alt)*math.cos(lat)*math.cos(lon), (n+alt)*math.cos(lat)*math.sin(lon),
                     (n*(1-e2)+alt)*math.sin(lat)])


def tangent(origin):
    lat, lon = math.radians(origin["latitudeDeg"]), math.radians(origin["longitudeDeg"])
    x = ecef(dict(latitude_deg=origin["latitudeDeg"], longitude_deg=origin["longitudeDeg"],
                  altitude_wgs84_m=origin["altitudeMeters"]))
    s, c, u, v = math.sin(lon), math.cos(lon), math.sin(lat), math.cos(lat)
    mat = np.array([[-s,c,0],[v*c,v*s,u],[-u*c,-u*s,v]])
    return lambda fix: mat @ (ecef(fix)-x)


def inspect_boat(root, b, profile, config, report, cameras, grid):
    boat = b["id"]
    folder = root / boat
    gt = folder / "GroundTruth"
    stream = lines(gt / "motion.jsonl")
    states = [r["state"] for r in stream]
    dt = 1/config["simulationHz"]
    epoch = instant(report["epochUtc"])
    stats = defaultdict(float)

    def error(metric, value, limit):
        val = float(np.linalg.norm(value))
        check(val <= limit, f"{boat} {metric} {val} > {limit}")
        stats[metric] = max(stats[metric], val)

    check(len(states)==math.ceil(config["durationSeconds"]*config["simulationHz"]), "Motion count")
    for i, (record,s) in enumerate(zip(stream, states)):
        check(i==record["simulation_tick"]==s["tick"] and record["frame_id"]==i+1 and
              record["usv_id"]==boat and record["mission_id"]==root.name and
              record["scenario_id"]==grid["scenario_id"] and record["role_id"]==b["role"] and
              record["mode"]==profile["mode"] and instant(record["timestamp_utc"])==epoch+i*200000,
              "Motion identity or tick mismatch")
        sn, cs = math.sin(s["yaw"]), math.cos(s["yaw"])
        vx, vz = s["surge"]*sn+s["sway"]*cs+s["current_east"], s["surge"]*cs-s["sway"]*sn+s["current_north"]
        error("ground_velocity_error", vector(s["velocity"],fields="xz")-[vx,vz], 1e-5)
        error("position_rounding_m", vector(s["position"],fields="xz")-[s["x"],s["z"]], .0001)
        error("water_speed_error", math.hypot(s["surge"],s["sway"])-s["water_speed"], 1e-6)
        error("ground_speed_error", math.hypot(vx,vz)-s["ground_speed"], 1e-6)
        check(s["water_speed"]<=profile["maxSpeed"]+1e-6 and
              abs(s["yaw_rate"])<=math.radians(profile["maxYawDegPerSec"])+1e-6 and
              abs(s["yaw_rate"])*profile["minRadius"]<=s["water_speed"]+1e-5 and
              abs(s["surge_accel"])<=profile["maxAcceleration"]+1e-5, "Control bounds")
        if i:
            prev=states[i-1]
            error("yaw_derivative_rad_s",(s["yaw"]-prev["yaw"])/dt-s["yaw_rate"], 1e-8)
            error("accel_derivative_m_s2", (vector(s["velocity"])-vector(prev["velocity"]))/dt-
                  vector(s["acceleration"]), .0001)
            error("integration_m", np.array([s["x"]-prev["x"],s["z"]-prev["z"]])-
                  (vector(prev["velocity"],fields="xz")+vector(s["velocity"],fields="xz"))*(dt/2), 1e-6)

    def at(r):
        tick=int(r["simulation_tick"])
        check(r["usv_id"]==boat and r["mission_id"]==root.name and
              r["timestamp_utc"]==stream[tick]["timestamp_utc"], "Sensor not synchronized")
        return states[tick]

    gps, imu = rows(gt/"gps.csv"), rows(gt/"imu.csv")
    velocities = lines(gt/"gps_velocity.jsonl")
    observed = lines(folder/"GPS/velocity.jsonl")
    local = tangent(config["origin"])
    gps_noise, speed_noise, imu_noise = [], [], []
    for f,obs,v,noisy in zip(gps, rows(folder/"GPS/gps.csv"),velocities,observed,strict=True):
        s=at(f)
        for r in [obs,v,noisy]:
            check(at(r) is s and int(r["frame_id"])==int(f["frame_id"]), "GPS pair")
        check(noisy["source"]=="SIM_GPS" and v["source"]=="SIM_TRUTH", "Truth separation")
        q=vector(s["attitude"],fields="xyzw")
        offset=rotate(q,vector(b["gps"]["localPosition"]))
        error("gps_antenna_m",local(f)-vector(s["position"])-offset, .00015)
        expected=vector(s["velocity"])+np.cross(rotate(q,vector(s["gyro_body"])),offset)
        error("gps_velocity_m_s",vector(v["velocity_m_s"])-expected, .0001)
        error("gps_horizontal_m_s",np.linalg.norm(expected[[0,2]])-v["horizontal_speed_m_s"], .0001)
        speed_noise.append(vector(noisy["velocity_m_s"])-expected)
        gps_noise.append((local({**obs,"altitude_wgs84_m":obs["altitude_wgs84_m"] or f["altitude_wgs84_m"]})-local(f))[[0,2]])
    for f,obs in zip(imu,rows(folder/"IMU/imu.csv"),strict=True):
        s=at(f)
        check(at(obs) is s,"IMU pair")
        q=vector(s["attitude"],fields="xyzw")
        error("imu_quaternion",vector(f,"q","xyzw")-q,1e-6)
        error("imu_acceleration_m_s2",rotate(q,vector(f,"linear_"))-vector(s["acceleration"]),.0001)
        error("imu_specific_m_s2",rotate(q,vector(f,"specific_"))-vector(s["acceleration"])-[0,9.81,0],.0001)
        if s["tick"]:
            prev=vector(states[s["tick"]-1]["attitude"],fields="xyzw")
            error("imu_gyro_rad_s",angular_velocity(prev,q,dt)-vector(f,"gyro_"),.0001)
        imu_noise.append([float(obs["gyro_body_"+a+"_rad_s"])-float(f["gyro_"+a]) for a in "xyz"])
    for f in rows(folder/"Platform/state.csv"):
        s=at(f)
        error("platform_m",vector(s["position"])-[float(f["world_"+k+"_m"]) for k in "xyz"],.0001)
    frames=rows(folder/"RGB/frames.csv")
    for f in frames:
        s=at(f)
        cam=cameras[boat,f["frame_id"]]
        check(cam["timestamp_utc"]==f["timestamp_utc"],"Camera timestamp")
        offset=rotate(vector(s["attitude"],fields="xyzw"),vector(b["camera"]["localPosition"]))
        error("camera_origin_m",vector(cam,"world_")-vector(s["position"])-offset,.00015)
        with Image.open(folder/"RGB"/f["file"]) as im:
            im.load()
    def rms(data):
        return float(np.sqrt(np.mean(np.square(data))))
    pos=np.array([[s["x"],s["z"]] for s in states])
    delta=np.diff(pos,axis=0)
    margin=grid["hull_radius_m"]+grid["clearance_m"]
    check(abs(pos).max()+margin<=grid["area_m"]*.5,"Outside layout")
    # A conservative box around each 20 ms segment, independent of the runtime slab test.
    lo=np.minimum(pos[:-1],pos[1:])-margin
    hi=np.maximum(pos[:-1],pos[1:])+margin
    for o in grid["objects"]:
        if o["navigation"]!="blocked":
            continue
        center=vector(o["position"],fields="xz")
        extent=vector(o["size"],fields="xz")/2
        check(not np.any(np.all((lo<=center+extent)&(hi>=center-extent),axis=1)), "Static overlap")
    return dict(boat=boat,mode=profile["mode"],ticks=len(states),gps=len(gps),imu=len(imu),rgb=len(frames),
                max_errors=stats,observed_rms=dict(gps_horizontal_axis_m=rms(gps_noise),velocity_axis_m_s=rms(speed_noise),
                gyro_axis_rad_s=rms(imu_noise)),distance_m=float(np.linalg.norm(delta,axis=1).sum()),
                peak_sway=max(abs(s["sway"]) for s in states),peak_speed=max(s["water_speed"] for s in states),
                peak_yaw_deg_s=max(abs(math.degrees(s["yaw_rate"])) for s in states),
                final_heading=math.degrees(s["yaw"])%360,arrived=states[-1]["arrived"],
                reached=states[-1]["waypoint"],end=pos[-1].tolist()),pos


def audit(root):
    root=Path(root)
    with redirect_stdout(io.StringIO()):
        verify(root.parent,root.name)
    config=read(root/"mission_config.json")
    profiles=read(root/"motion_profiles.json")["boats"]
    grid=read(root/"waterway.json")
    report=read(root/"mission_report.json")
    cameras={(r["usv_id"],r["frame_id"]):r for r in rows(root/"GroundTruth/cameras.csv")}
    stats,paths=[],[]
    closest=math.inf
    for b,p in zip(config["usvs"],profiles,strict=True):
        measures,path=inspect_boat(root,b,p,config,report,cameras,grid)
        for other in paths:
            diff=path-other
            d=np.diff(diff,axis=0)
            t=np.clip(-np.sum(diff[:-1]*d,axis=1)/np.maximum(np.sum(d*d,axis=1),1e-20),0,1)
            closest=min(closest,float(np.linalg.norm(diff[:-1]+t[:,None]*d,axis=1).min()))
        stats.append(measures)
        paths.append(path)
    check(closest>2*(grid["hull_radius_m"]+grid["clearance_m"]), "Peer overlap")
    poses=lines(root/"TargetTrajectories/rgb_poses.jsonl")
    lookup={(r["simulation_tick"],r["target_id"]):r["timestamp_utc"] for r in poses}
    targets={o["object_id"] for o in grid["objects"] if o["kind"]=="target"}
    labels=rows(root/"GroundTruth/visibility.csv")
    masks=0
    pairs=set()
    for r in labels:
        key=r["observer_usv_id"],r["frame_id"]
        cam=cameras[key]
        check(r["target_id"] in targets and lookup[int(r["simulation_tick"]),r["target_id"]]==r["timestamp_utc"]==
              cam["timestamp_utc"], "Pose mismatch")
        pairs.add((key,r["target_id"]))
        masks+=check_visibility(root,r,(int(cam["width"]),int(cam["height"])))
    check(len(pairs)==len(labels)==sum(r["rgb"] for r in stats)*len(targets),"Incomplete visibility")
    return dict(mission=root.name,boats=stats,closest_m=closest,targets=len(targets),pairs=len(pairs),masks=masks)


from hmr_storage import paths, arg
if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mission",type=arg("raw",False))
    print(json.dumps(audit(parser.parse_args().mission),indent=2,allow_nan=False))
