"""D/E exposure audit only. Never emits training rows or edits an archive."""
import csv
import hashlib
import io
import json
import math
from collections import Counter
from pathlib import Path

import numpy as np
from PIL import Image


MAD_LIMIT = 0.012


def _read(p):
    return json.loads(p.read_bytes())


def _rate(k, n):
    return k/n if n else None


def _median(xs):
    return float(np.median(xs)) if xs else None


def _compare_d3(raw, windows, rows, report, issues):
    """Compare D3's existing T index against independently enumerated valid windows."""
    from hmr_storage import paths
    storage = paths()
    directory = storage.roles/'Role14'/'D3-01'/raw.name
    if not directory.exists():
        return
    report.update(source='d3_index', d3_verified=False)
    try:
        manifest = _read(directory/'manifest.json')
        index = directory/'Dataset_T'/'samples.jsonl'
        with index.open('rb') as f:
            checksum = hashlib.file_digest(f, 'sha256').hexdigest()
        if (checksum != manifest['sha256']['T'] or manifest['mission_id'] != raw.name or
                manifest['raw_path'] != raw.relative_to(storage.raw).as_posix()):
            raise ValueError('index hash or origin')
        tasks = set(manifest['rules']['tasks']['target_tracking'])
        expected = {w:set() for w in windows}
        ids = set()
        with index.open(encoding='utf-8-sig') as fp:
            for line in fp:
                x = json.loads(line)
                v = x['provenance']
                seq = tuple(v['source_frame_ids'])
                images = x['input']['history']+x['input']['images']
                if (x['mission_id'] != raw.name or x['role_id'] != 'target_tracking' or
                        x['usv_id'] != report['usv_id'] or seq not in expected or
                        x['sample_id'] in ids or x['task_type'] in expected[seq] or
                        v['simulation_ticks'] != [rows[i]['simulation_tick'] for i in seq] or
                        v['image_refs'] != [manifest['raw_path']+'/'+rows[i]['image_ref'] for i in seq] or
                        [im['value']['sha256'] for im in images] != [rows[i]['sha256'] for i in seq]):
                    raise ValueError('window, content or identity mismatch')
                ids.add(x['sample_id'])
                expected[seq].add(x['task_type'])
        if not tasks or any(s != tasks for s in expected.values()) or len(expected)!=manifest['roles']['T']['windows']:
            raise ValueError('window coverage or task set')
        report.update(d3_verified=True, d3_rows=len(ids), d3_index_sha256=checksum)
    except (ValueError, OSError, TypeError, KeyError) as error:
        issues.append('D3 T index: '+str(error))


def _windows(raw, u, rate, rows, issues):
    n = rate+1
    valid = {r['frame_id']:r for r in rows if r['valid']}
    windows = []
    qualified = continuous = visible = 0
    exact = near = overlap = comparisons = 0
    for i in sorted(valid):
        seq = tuple(range(i,i+n))
        if any(k not in valid for k in seq):
            continue
        active = [valid[k] for k in seq]
        if any(r['adjacent_mad'] is None for r in active[1:]):
            continue
        qualified += any(r['qualified_ids'] for r in active)
        continuous += bool(set.intersection(*(set(r['qualified_ids']) for r in active)))
        visible += bool(set.intersection(*(set(r['visible_ids']) for r in active)))
        if windows and windows[-1][0] == i-1:
            comparisons += 1
            overlap += len(set(windows[-1]).intersection(seq))
            if all(r['adjacent_exact'] for r in active):
                exact += 1
            elif all(r['adjacent_mad'] <= MAD_LIMIT for r in active):
                near += 1
        windows.append(seq)
    result = dict(source='estimated', usv_id=u, seconds=1, length=n, stride=1, count=len(windows),
                  adjacent_pairs=comparisons, adjacent_overlap_rate=_rate(overlap,n*comparisons),
                  exact_duplicate_windows=exact, near_duplicate_windows=near,
                  with_qualified_target=qualified, same_visible_target_all_frames=visible,
                  same_qualified_target_all_frames=continuous, d3_rows=None, d3_verified=None)
    _compare_d3(raw, windows, valid, result, issues)
    return result


def _decode(path, row, width, height):
    content = path.read_bytes()
    row['sha256'] = hashlib.sha256(content).hexdigest()
    with Image.open(io.BytesIO(content)) as im:
        im.verify()
    with Image.open(io.BytesIO(content)) as im:
        if im.format != 'PNG' or im.size != (width,height) or im.mode not in ('RGB','RGBA'):
            raise ValueError('unexpected RGB dimensions, format or channels')
        im.load()
        rgb = im.convert('RGB')
        row['rgb_sha256'] = hashlib.sha256(rgb.tobytes()).hexdigest()
        return np.asarray(rgb.resize((64,36), Image.Resampling.BOX), dtype=np.int16)


def audit_temporal(raw: Path, frames: list[dict]) -> dict:
    """raw is one mission directory. Relative image paths always belong to that mission."""
    raw = Path(raw).resolve(strict=True)
    config = _read(raw/'mission_config.json')
    mission = _read(raw/'mission_report.json')
    hz = int(config['simulationHz'])
    ticks = round(mission['elapsedSeconds']*hz)
    camera_cfg = {b['id']:b['camera'] for b in config['usvs']}
    boats = {b['usvId']:b for b in mission['usvs']}
    cameras, output, issues, windows = {}, [], [], {}
    if mission['missionId'] != raw.name or any(x['usv_id'] not in boats for x in frames):
        issues.append('unexpected mission or camera ID')
    for u, boat in sorted(boats.items()):
        camera = camera_cfg[u]
        rate, width, height = (int(camera[k]) for k in ('hz','width','height'))
        if hz % rate:
            raise ValueError('nonintegral sensor period')
        step = hz//rate
        expected = math.ceil(ticks/step)
        with (raw/u/'RGB'/'frames.csv').open(encoding='utf-8-sig', newline='') as fp:
            journal = list(csv.DictReader(fp))
        refs = {int(x['frame_id']):x for x in journal}
        seq = sorted((f for f in frames if f['usv_id']==u), key=lambda r:int(r['frame_id']))
        counts = Counter(int(x['frame_id']) for x in seq)
        missing = sorted(set(range(1,expected+1))-counts.keys())
        if (missing or len(seq)!=expected or len(counts)!=expected or len(journal)!=len(refs)
                or set(refs)!=set(counts) or boat['rgb']!=expected):
            issues.append(u+' incomplete or duplicated RGB index')
        rows, mads = [], []
        previous = None
        bad_ticks = 0
        for f in seq:
            i = int(f['frame_id'])
            tick = int(f['simulation_tick'])
            ref = str(f['image_ref']).replace('\\','/')
            row = dict(usv_id=u,frame_id=i,simulation_tick=tick,image_ref=ref,valid=False,
                       visible_ids=sorted(f['visible_ids']),qualified_ids=sorted(f['qualified_ids']),
                       sha256=None,rgb_sha256=None,adjacent_mad=None,adjacent_exact=None,adjacent_near=None)
            rows.append(row)
            if tick != (i-1)*step or (len(rows)>1 and tick-rows[-2]['simulation_tick']!=step):
                bad_ticks += 1
            try:
                record = refs[i]
                path = raw/ref
                if (ref!=f'{u}/RGB/frame_{i:06d}.png' or path.resolve()!=path or counts[i]!=1 or
                        record['mission_id']!=raw.name or record['usv_id']!=u or record['file']!=path.name or
                        int(record['simulation_tick'])!=tick or tick!=(i-1)*step or tick>=ticks or
                        int(record['width_px'])!=width or int(record['height_px'])!=height):
                    raise ValueError('RGB journal, clock or path mismatch')
                thumb = _decode(path,row,width,height)
                row['valid'] = True
                if previous is not None and i==rows[-2]['frame_id']+1:
                    mad = round(float(np.abs(thumb-previous).mean())/255,7)
                    exact = row['rgb_sha256']==rows[-2]['rgb_sha256']
                    row.update(adjacent_mad=mad,adjacent_exact=exact,adjacent_near=not exact and mad<=MAD_LIMIT)
                    mads.append(mad)
                previous = thumb
            except (OSError, ValueError, KeyError, SyntaxError, EOFError) as error:
                previous = None
                issues.append(f'{u} F{i}: {error}')
        total = len(mads)
        hashes = [r['rgb_sha256'] for r in rows if r['valid']]
        exact = sum(r['adjacent_exact'] is True for r in rows)
        near = sum(r['adjacent_near'] is True for r in rows)
        cameras[u] = dict(frames=len(seq),decoded=len(hashes),expected=expected,width=width,height=height,
                          pairs=total,exact_pairs=exact,near_pairs=near,similar_pairs=exact+near,
                          exact_rate=_rate(exact,total),near_rate=_rate(near,total),
                          similar_rate=_rate(exact+near,total),mean_mad=_rate(sum(mads),total),
                          median_mad=_median(mads),repeated_rgb_frames=len(hashes)-len(set(hashes)),
                          missing_frames=missing,interval_errors=bad_ticks,step_ticks=step)
        output.extend(rows)
        if boat['role']=='target_tracking':
            windows = _windows(raw,u,rate,rows,issues)
    return dict(cameras=cameras, windows=windows, frames=output, issues=issues, mad_threshold=MAD_LIMIT,
                method='RGB BOX 64x36 mean absolute difference / 255. Exact by decoded RGB SHA-256. '
                       'Near excludes exact. Only consecutive pairs. Water/sky dominate this proxy. '
                       'Window overlap counts shared frame IDs. Near requires every aligned pair below or '
                       'at the MAD limit. No inference about target identity from image similarity.')
