"""Multi-scenario, multi-rotation Unity batch collector for HMR-USV Role14.

Supports --dry-run to validate plans and print exact commands without Unity.
"""
import argparse
import json
import subprocess
from collections import Counter
from pathlib import Path
from hmr_storage import paths, safe_join
from role14_access import encode, read, ROOT
from stage2_qa import check

VALID_ROTATIONS = {"A", "B", "C", "D", "E", "F"}
VALID_VIEWS = {"Collection", "Demo", "Debug", "Baseline"}


def validate_and_build_commands(plan_path: Path, project: Path, editor: str):
    plan = read(plan_path)
    jobs = plan.get("jobs", [])
    check(isinstance(jobs, list) and len(jobs) > 0, "Batch plan must contain non-empty jobs list")
    seen_seeds = set()
    seen_ids = set()
    domain_counts = Counter()
    id_rotations = Counter()
    ood_rotations = Counter()
    commands = []

    for job in jobs:
        jid = job["id"]
        sc = job["scenario"]
        rot = job["rotation"]
        seed = job["layoutSeed"]
        win = job.get("window", "survey")
        view = job.get("view", "Collection")
        domain = job.get("domain", "ID")

        check(jid not in seen_ids, f"Duplicate job id: {jid}")
        seen_ids.add(jid)
        check((project / "Configs/MaritimeV12" / f"{sc}.json").is_file(), f"Missing scenario config: {sc}")
        check(rot in VALID_ROTATIONS, f"Invalid rotation: {rot}")
        check(view in VALID_VIEWS, f"Invalid view mode: {view}")
        check(domain in ("ID", "OOD"), f"Invalid domain: {domain}")
        check(isinstance(seed, int) and seed > 0 and seed not in seen_seeds, f"Duplicate or invalid seed: {seed}")
        seen_seeds.add(seed)

        domain_counts[domain] += 1
        if domain == "ID":
            id_rotations[rot] += 1
        else:
            ood_rotations[rot] += 1

        cmd = [
            editor,
            "-batchmode",
            "-projectPath", str(project),
            "-executeMethod", "HmrUsv.MainOceanEditor.RunSmoke",
            "-hmrV12", sc,
            "-hmrRotation", rot,
            "-hmrWindow", win,
            "-hmrView", view,
            "-hmrLayoutSeed", str(seed),
            "-logFile", str(Path("Logs") / f"role14_{jid}.log"),
        ]
        if job.get("duration_profile"):
            profiles = read(project / "Configs/MaritimeV12/mission_duration_profiles.json")["profiles"]
            check(any(p["name"] == job["duration_profile"] for p in profiles), "Unknown duration profile")
            cmd.extend(["-hmrDuration", job["duration_profile"]])
        commands.append({"id": jid, "scenario": sc, "rotation": rot, "domain": domain, "layoutSeed": seed, "command": cmd})

    return {
        "total_jobs": len(jobs),
        "domains": dict(domain_counts),
        "id_rotations": dict(sorted(id_rotations.items())),
        "ood_rotations": dict(sorted(ood_rotations.items())),
        "commands": commands,
    }


def _collect_new_missions(raw_root: Path, before: set):
    current = set()
    v12 = raw_root / "MaritimeV12"
    if v12.is_dir():
        for sc_dir in v12.iterdir():
            if not sc_dir.is_dir():
                continue
            for m_dir in sc_dir.iterdir():
                if m_dir.is_dir() and m_dir.name.startswith("Mission_"):
                    current.add(m_dir.resolve())
    return sorted(current - before)


def main():
    ap = argparse.ArgumentParser(description="Validate or execute Role14 multi-scenario batch collection.")
    ap.add_argument("--plan", default=str(ROOT / "Configs/role14_batch_plan.json"))
    ap.add_argument("--editor", default="Unity")
    ap.add_argument("--project", default=str(ROOT))
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--timeout", type=int, default=1800)
    ap.add_argument("--build-name", default=None, help="Optional Role14 release name to build/verify/audit after capture")
    args = ap.parse_args()

    project = Path(args.project).resolve()
    summary = validate_and_build_commands(Path(args.plan), project, args.editor)
    if args.dry_run:
        print(encode(summary))
        return

    store = paths()
    before = set(_collect_new_missions(store.raw, set()))
    (project / "Logs").mkdir(parents=True, exist_ok=True)
    for item in summary["commands"]:
        subprocess.run(item["command"], check=True, timeout=args.timeout)

    if args.build_name:
        new_missions = _collect_new_missions(store.raw, before)
        check(new_missions, "No newly completed missions found under @raw/MaritimeV12")
        from role14_build import build
        from role14_verify import verify
        from role14_stats import analyze_release
        target = safe_join(store.roles, f"Role14/{args.build_name}")
        build(new_missions, target, read(ROOT / "Configs/role_build.json"))
        verify(target)
        analyze_release(target, preview=True, run_verify=True)
        print(f"Built, verified, and audited: {target}")


if __name__ == "__main__":
    main()
