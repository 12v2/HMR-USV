"""One immutable assignment per connected layout/physical-instance group."""
from collections import Counter, defaultdict
from stage2_qa import check

FILES = {"train": "train.jsonl", "validation": "val.jsonl", "test": "test.jsonl",
         "ood_test": "ood_test.jsonl"}


def assign(missions, policy):
    parent = {}

    def find(key):
        parent.setdefault(key, key)
        while parent[key] != key:
            parent[key] = parent[parent[key]]
            key = parent[key]
        return key

    names = set()
    for m in missions:
        check(m.name not in names, "Duplicate mission")
        names.add(m.name)
        check(m.seed != 0, "Missing realized layout seed")
        ids = list(m.instances.values())
        check(len(ids) > 0 and len(ids) == len(set(ids)) and all(i.strip() for i in ids),
              "Missing or duplicated physical target ID")
        for instance in ids:
            a = find("seed:" + str(m.seed))
            b = find("instance:" + instance)
            parent[max(a, b)] = min(a, b)

    groups = defaultdict(list)
    for m in missions:
        groups[find("seed:" + str(m.seed))].append(m)
    assignments = []
    expected = policy["ood"]
    for name, members in sorted(groups.items()):
        seeds = sorted({m.seed for m in members})
        pinned = {policy["seed_splits"][str(seed)] for seed in seeds if str(seed) in policy["seed_splits"]}
        check(len(pinned) == 1, f"Missing or conflicting split declarations for seeds {seeds}")
        split = pinned.pop()
        check(split in FILES, "Unknown benchmark split")
        for m in members:
            observed = dict(sunIntensity=float(m.environment["sun_intensity"]),
                            waveWeight=float(m.environment["crest_fft_weight"]))
            check(all(abs(m.research[k] - value) < 1e-5 for k, value in observed.items()),
                  "Archived environment does not match declaration")
            held_out = all(abs(observed[k] - value) < 1e-5 for k, value in expected.items())
            check(m.research["domain"] in ("ID", "OOD") and
                  (m.research["domain"] == "OOD") == held_out == (split == "ood_test"),
                  "Undeclared OOD or held-out environment seen in ID")
            m.split = split
        assignments.append(dict(group=name, seeds=seeds, split=split,
                                instances=sorted({i for m in members for i in m.instances.values()}),
                                missions=sorted(m.name for m in members)))
    return assignments


def verify_groups(groups):
    assigned = {}
    for group in groups:
        for key in ("missions", "seeds", "instances"):
            for value in group[key]:
                previous = assigned.setdefault((key, value), group["split"])
                check(previous == group["split"], f"Cross-split {key}: {value}")
    counts = Counter(g["split"] for g in groups)
    return {split: counts[split] for split in FILES}
