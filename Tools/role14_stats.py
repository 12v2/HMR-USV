"""Publication-grade dataset validation and cross-role divergence audit for HMR-USV Role14."""
import argparse
import json
import math
from collections import Counter, defaultdict
from pathlib import Path
import numpy as np
from PIL import Image
from role14_access import encode, lines, read, RULE, DS
from role14_build import prevent_overlap
from role14_loader import Release
from stage2_qa import check

SPLITS = ("train", "val", "test", "ood_test")
ROLES = ("environment_search", "target_recognition", "target_tracking")
ROLE_SHORT = {"environment_search": "S", "target_recognition": "R", "target_tracking": "T"}


def _jsd(p: np.ndarray, q: np.ndarray) -> float:
    p = np.asarray(p, dtype=np.float64)
    q = np.asarray(q, dtype=np.float64)
    if p.sum() <= 0 or q.sum() <= 0:
        return 0.0
    p = p / p.sum()
    q = q / q.sum()
    m = 0.5 * (p + q)
    def _kl(a, b):
        mask = (a > 0) & (b > 0)
        return float(np.sum(a[mask] * np.log2(a[mask] / b[mask])))
    return max(0.0, 0.5 * _kl(p, m) + 0.5 * _kl(q, m))


def _jaccard(a: set, b: set) -> float:
    union = a | b
    return round(len(a & b) / len(union), 4) if union else 0.0


def _frame_visual_stats(img_path: Path):
    with Image.open(img_path) as im:
        rgb = np.asarray(im.convert("RGB"), dtype=np.float32)
        w, h = im.size
    gray = 0.299 * rgb[:, :, 0] + 0.587 * rgb[:, :, 1] + 0.114 * rgb[:, :, 2]
    lum_hist, _ = np.histogram(gray, bins=16, range=(0, 256))
    r_hist, _ = np.histogram(rgb[:, :, 0], bins=16, range=(0, 256))
    g_hist, _ = np.histogram(rgb[:, :, 1], bins=16, range=(0, 256))
    b_hist, _ = np.histogram(rgb[:, :, 2], bins=16, range=(0, 256))
    gx = np.abs(np.diff(gray, axis=1)).mean() if w > 1 else 0.0
    gy = np.abs(np.diff(gray, axis=0)).mean() if h > 1 else 0.0
    return {
        "resolution": f"{w}x{h}",
        "lum_mean": float(gray.mean()),
        "lum_std": float(gray.std()),
        "edge_energy": float(0.5 * (gx + gy)),
        "lum_hist": lum_hist.astype(np.float64),
        "rgb_hist": np.concatenate([r_hist, g_hist, b_hist]).astype(np.float64),
    }


def _percentile(values, p):
    if not values:
        return None
    s = sorted(values)
    idx = min(len(s) - 1, max(0, int(math.ceil(p * len(s))) - 1))
    return round(float(s[idx]), 3)


def analyze_release(release_dir, *, preview: bool = False, out_dir=None, run_verify: bool = False):
    rel_path = Path(release_dir).resolve()
    loader = Release(rel_path)
    prevent_overlap(loader.groups)

    split_summary = {s: {"groups": 0, "missions": 0, "seeds": set(), "instances": set(), "samples": 0} for s in SPLITS}
    for g in loader.groups:
        s = g["split"]
        split_summary[s]["groups"] += 1
        split_summary[s]["missions"] += len(g["missions"])
        split_summary[s]["seeds"].update(g["seeds"])
        split_summary[s]["instances"].update(g["instances"])

    role_sample_types = {r: Counter() for r in ROLES}
    role_task_types = {r: Counter() for r in ROLES}
    role_specific_tasks = {r: set() for r in ROLES}
    role_answer_keys = {r: set() for r in ROLES}

    role_visual_raw = {r: {"resolutions": Counter(), "lum_means": [], "lum_stds": [], "edges": [],
                           "lum_hist": np.zeros(16), "rgb_hist": np.zeros(48), "frames": 0} for r in ROLES}
    seen_frames = set()

    s_coverages = []
    s_first_disc = 0
    s_repeat_disc = 0

    r_classes_by_split = {s: Counter() for s in SPLITS}
    r_sample_kinds = Counter()

    t_windows = 0
    t_forecast_valid = 0
    t_occ_windows = 0
    t_loss_windows = 0
    t_reacq_windows = 0

    msg_type_counts = Counter()
    msg_delivered = Counter()
    msg_latencies = []

    for mid, m_info in loader.manifest["missions"].items():
        a = loader.archive(mid)
        for m in getattr(a, "sent", {}).values():
            msg_type_counts[m["message_type"]] += 1
        for m in getattr(a, "tasks", {}).values():
            msg_type_counts[m["message_type"]] += 1
        for ms in a.inbox.values():
            for m in ms:
                msg_delivered[m["message_type"]] += 1
                msg_latencies.append(m["latency_ms"])
        for m in getattr(a, "receipts", {}).values():
            msg_delivered[m["message_type"]] += 1
            msg_latencies.append(m["latency_ms"])

    for d_key in ("S", "R", "T"):
        for split in SPLITS:
            fpath = rel_path / f"Dataset_{d_key}/{split}.jsonl"
            if not fpath.is_file():
                continue
            for row, a in loader.checked(d_key, split, preview=preview):
                role = row["role_id"]
                stype = row["sample_type"]
                ttype = row["task_type"]
                ans = row["supervision"]["answer"]
                labels = row["supervision"]["labels"]

                split_summary[split]["samples"] += 1
                role_sample_types[role][stype] += 1
                role_task_types[role][ttype] += 1
                if stype == "role_specific":
                    role_specific_tasks[role].add(ttype)
                    if isinstance(ans, dict):
                        role_answer_keys[role].update(ans.keys())

                # Deduplicate visual stats per (mission, usv, frame)
                u = row["usv_id"]
                last_fid = row["provenance"]["source_frame_ids"][-1]
                fkey = (row["mission_id"], u, last_fid)
                if fkey not in seen_frames:
                    seen_frames.add(fkey)
                    vs = _frame_visual_stats(a.image(u, last_fid))
                    rv = role_visual_raw[role]
                    rv["resolutions"][vs["resolution"]] += 1
                    rv["lum_means"].append(vs["lum_mean"])
                    rv["lum_stds"].append(vs["lum_std"])
                    rv["edges"].append(vs["edge_energy"])
                    rv["lum_hist"] += vs["lum_hist"]
                    rv["rgb_hist"] += vs["rgb_hist"]
                    rv["frames"] += 1

                if d_key == "S" and ttype == "region_assessment":
                    s_coverages.append(float(labels["coverage_ratio"]))
                    s_first_disc += len(labels.get("first_discovery", []))
                    s_repeat_disc += len(labels.get("repeated_discovery", []))
                elif d_key == "R" and stype == "role_specific":
                    r_sample_kinds[labels.get("sample_kind", "unknown")] += 1
                    for inst in labels.get("instances", []):
                        cat = inst.get("vessel_category", "unknown")
                        r_classes_by_split[split][cat] += 1
                elif d_key == "T" and ttype == "motion_understanding":
                    t_windows += 1
                    if labels.get("forecast_valid"):
                        t_forecast_valid += 1
                    if isinstance(ans, dict):
                        if ans.get("has_occlusion_event"):
                            t_occ_windows += 1
                        if ans.get("has_target_loss"):
                            t_loss_windows += 1
                        if any(o.get("continuity_state") == "reacquired" for o in ans.get("tracked_objects", [])):
                            t_reacq_windows += 1

    # Cross-split overlap check
    overlap_check = {}
    for field_name in ("seeds", "instances"):
        seen_map = {}
        overlaps = 0
        for s in SPLITS:
            for item in split_summary[s][field_name]:
                if item in seen_map and seen_map[item] != s:
                    overlaps += 1
                seen_map[item] = s
        overlap_check[field_name] = overlaps

    visual_summary = {}
    for r in ROLES:
        rv = role_visual_raw[r]
        visual_summary[ROLE_SHORT[r]] = {
            "unique_frames": rv["frames"],
            "resolutions": dict(rv["resolutions"]),
            "lum_mean": round(float(np.mean(rv["lum_means"])), 3) if rv["lum_means"] else None,
            "lum_std": round(float(np.mean(rv["lum_stds"])), 3) if rv["lum_stds"] else None,
            "edge_energy": round(float(np.mean(rv["edges"])), 3) if rv["edges"] else None,
        }

    pairs = [("environment_search", "target_recognition"),
             ("environment_search", "target_tracking"),
             ("target_recognition", "target_tracking")]
    divergence = {}
    for r1, r2 in pairs:
        k = f"{ROLE_SHORT[r1]}_{ROLE_SHORT[r2]}"
        divergence[k] = {
            "luminance_jsd": round(_jsd(role_visual_raw[r1]["lum_hist"], role_visual_raw[r2]["lum_hist"]), 6),
            "rgb_jsd": round(_jsd(role_visual_raw[r1]["rgb_hist"], role_visual_raw[r2]["rgb_hist"]), 6),
            "task_jaccard": _jaccard(role_specific_tasks[r1], role_specific_tasks[r2]),
            "answer_key_jaccard": _jaccard(role_answer_keys[r1], role_answer_keys[r2]),
        }

    train_classes = set(r_classes_by_split["train"].keys())
    ood_classes = set(r_classes_by_split["ood_test"].keys())
    ood_unseen_classes = sorted(ood_classes - train_classes)

    verify_result = None
    if run_verify:
        from role14_verify import verify
        verify_result = verify(rel_path)

    total_sent = sum(msg_type_counts.values())
    total_delivered = sum(msg_delivered.values())
    report = {
        "release": str(rel_path),
        "preview": preview,
        "splits": {
            s: {
                "groups": split_summary[s]["groups"],
                "missions": split_summary[s]["missions"],
                "unique_seeds": len(split_summary[s]["seeds"]),
                "unique_instances": len(split_summary[s]["instances"]),
                "samples": split_summary[s]["samples"],
            }
            for s in SPLITS
        },
        "cross_split_overlaps": overlap_check,
        "role_distributions": {
            ROLE_SHORT[r]: {
                "role_id": r,
                "sample_types": dict(role_sample_types[r]),
                "task_types": dict(role_task_types[r]),
            }
            for r in ROLES
        },
        "visual_statistics": visual_summary,
        "cross_role_divergence": divergence,
        "role_specific_metrics": {
            "S": {
                "mean_coverage": round(float(np.mean(s_coverages)), 4) if s_coverages else None,
                "min_coverage": round(float(np.min(s_coverages)), 4) if s_coverages else None,
                "max_coverage": round(float(np.max(s_coverages)), 4) if s_coverages else None,
                "first_discovery_total": s_first_disc,
                "repeated_discovery_total": s_repeat_disc,
            },
            "R": {
                "sample_kinds": dict(r_sample_kinds),
                "classes_by_split": {s: dict(r_classes_by_split[s]) for s in SPLITS},
                "ood_unseen_classes": ood_unseen_classes,
            },
            "T": {
                "windows": t_windows,
                "forecast_valid_rate": round(t_forecast_valid / t_windows, 4) if t_windows else None,
                "occlusion_window_rate": round(t_occ_windows / t_windows, 4) if t_windows else None,
                "loss_window_rate": round(t_loss_windows / t_windows, 4) if t_windows else None,
                "reacquisition_window_rate": round(t_reacq_windows / t_windows, 4) if t_windows else None,
            },
        },
        "communication": {
            "sent_by_type": dict(msg_type_counts),
            "delivered_by_type": dict(msg_delivered),
            "total_sent": total_sent,
            "total_delivered": total_delivered,
            "delivery_rate": round(total_delivered / total_sent, 4) if total_sent else None,
            "mean_latency_ms": round(float(np.mean(msg_latencies)), 3) if msg_latencies else None,
            "p95_latency_ms": _percentile(msg_latencies, 0.95),
        },
        "verify": verify_result,
    }

    dest = Path(out_dir) if out_dir else rel_path
    dest.mkdir(parents=True, exist_ok=True)
    (dest / "quality_validation.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    md = [
        "# HMR-USV Role14 Dataset Validation Report",
        "",
        f"- **Release**: `{rel_path}`",
        f"- **Preview mode**: `{preview}`",
        "",
        "## 1. Split & Leakage Integrity",
        "| Split | Groups | Missions | Unique Seeds | Unique Instances | Samples |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for s in SPLITS:
        sp = report["splits"][s]
        md.append(f"| {s} | {sp['groups']} | {sp['missions']} | {sp['unique_seeds']} | {sp['unique_instances']} | {sp['samples']} |")
    md.extend([
        "",
        f"- Cross-split seed overlaps: `{overlap_check['seeds']}`",
        f"- Cross-split instance overlaps: `{overlap_check['instances']}`",
        "",
        "## 2. Cross-Role Boundary & Visual Divergence",
        "| Pair | Luminance JSD | RGB JSD | Task Jaccard | Answer Key Jaccard |",
        "|---|---:|---:|---:|---:|",
    ])
    for k, v in divergence.items():
        md.append(f"| {k} | {v['luminance_jsd']} | {v['rgb_jsd']} | {v['task_jaccard']} | {v['answer_key_jaccard']} |")
    md.extend([
        "",
        "## 3. Role-Specific Summary",
        f"- **S** coverage mean/min/max: `{report['role_specific_metrics']['S']['mean_coverage']}` / `{report['role_specific_metrics']['S']['min_coverage']}` / `{report['role_specific_metrics']['S']['max_coverage']}`",
        f"- **R** sample kinds: `{json.dumps(report['role_specific_metrics']['R']['sample_kinds'], ensure_ascii=False)}`",
        f"- **R** OOD unseen classes: `{ood_unseen_classes}`",
        f"- **T** windows={t_windows}, forecast_valid_rate=`{report['role_specific_metrics']['T']['forecast_valid_rate']}`, occlusion_rate=`{report['role_specific_metrics']['T']['occlusion_window_rate']}`, loss_rate=`{report['role_specific_metrics']['T']['loss_window_rate']}`",
        "",
        "## 4. Communication Summary",
        f"- Total sent / delivered: `{total_sent}` / `{total_delivered}` (rate=`{report['communication']['delivery_rate']}`)",
        f"- Latency mean / P95 (ms): `{report['communication']['mean_latency_ms']}` / `{report['communication']['p95_latency_ms']}`",
        "",
    ])
    if verify_result:
        md.extend([
            "## 5. Automated Negative-Injection Verification",
            f"- Rejected probes ({len(verify_result['negative_rejected'])}): `{', '.join(verify_result['negative_rejected'])}`",
            "",
        ])
    (dest / "DATASET_VALIDATION_REPORT.md").write_text("\n".join(md), encoding="utf-8")
    return report


def main():
    ap = argparse.ArgumentParser(description="Audit Role14 dataset quality, split integrity, and cross-role divergence.")
    ap.add_argument("release_dir")
    ap.add_argument("--preview", action="store_true")
    ap.add_argument("--out-dir", default=None)
    ap.add_argument("--run-verify", action="store_true")
    args = ap.parse_args()
    report = analyze_release(args.release_dir, preview=args.preview, out_dir=args.out_dir, run_verify=args.run_verify)
    print(encode({"splits": report["splits"], "divergence": report["cross_role_divergence"], "overlaps": report["cross_split_overlaps"]}))


if __name__ == "__main__":
    main()
