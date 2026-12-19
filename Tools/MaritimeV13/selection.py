"""Deterministic role-specific offline selection. Never delete a video frame."""
from frames import delta,deg,note
from collections import Counter
from math import hypot
from bisect import bisect_right

def center(l):
    x,y,u,v=l['bbox_xyxy']
    return ((x+u)/2,(y+v)/2)

def changes(now,prior,rules):
    a,b=center(now);x,y=center(prior)
    n,p=now['visible_pixels'],prior['visible_pixels']
    return hypot(a-x,b-y),max(n/p,p/n),deg(now['heading_deg'],prior['heading_deg']),deg(now['aspect_deg'],prior['aspect_deg'])

def select(seq,rules):
    role=seq[0]['role_id'];period=int(rules['period_seconds'][role]*50)
    prev=None; seen=set();prev_visible={}; clear=set(); last_dist={}
    for index,f in enumerate(seq):
        tick=f['simulation_tick']; cam=f['calibration']
        if tick%period==0:note(f,'periodic')
        if index==len(seq)-1:note(f,'sequence_end')
        f['adjacent_similar']=f['adjacent_mad'] is not None and f['adjacent_mad']<=rules['adjacent_mad']
        f['reference_mad']=None if prev is None else delta(f['thumb'],prev['thumb'])
        f['reference_frame']=prev['frame_id'] if prev else None
        f['change']={}
        visible=f['visible']; kinds=Counter(f['labels'][o]['visual_class'] for o in visible)
        for oid in visible:
            lab=f['labels'][oid]
            size=bisect_right(rules['size_bands_px'],lab['visible_pixels'])
            same=kinds[lab['visual_class']]>1
            if lab['clear'] and oid not in clear:
                note(f,'first_clear',oid);clear.add(oid)
            if role=='target_recognition':
                signature=(oid,lab['distance_band'],int((lab['aspect_deg']%360)//rules['recognition_bins_deg']),
                           size,same,lab['truncated'],oid in f['tags'].get('K07',()))
                if signature not in seen:
                    seen.add(signature);note(f,'new_recognition_bin',oid)
                if same:note(f,'similar_class',oid)
            if oid in prev_visible:
                shift,scale,yaw,angle=changes(lab,prev_visible[oid],rules)
                shift/=hypot(cam['width'],cam['height'])
                f['change'][oid]=dict(center_diagonal=round(shift,6),area_factor=round(scale,5),yaw_deg=round(yaw,4),aspect_deg=round(angle,4))
                if shift>=rules['center_diagonal']:note(f,'target_moved',oid)
                if scale>=rules['area_factor']:note(f,'target_resized',oid)
                if yaw>=rules['heading_delta']:note(f,'posture_change',oid)
                if angle>=rules['aspect_delta']:note(f,'aspect_change',oid)
            if role=='environment_search' and oid in f['tags'].get('K03',()) and tick-last_dist.get(oid,-100000)>=period*2:
                note(f,'distant_small_target',oid);last_dist[oid]=tick
        if role=='environment_search' and prev:
            if len(visible)>=2 and set(prev['visible'])!=set(visible):note(f,'multiple_in_view',*visible)
            if deg(f['coverage']['camera_yaw_deg'],prev['coverage']['camera_yaw_deg'])>=rules['heading_delta']:note(f,'scan_direction')
        if f['reference_mad'] is not None and f['reference_mad']>=rules['selection_mad']:note(f,'image_change')
        force={'periodic','sequence_end','role_chain','first_visible','occlusion_start','occlusion_end','return_after_gap',
               'first_clear','track_intersection'}
        soft={'image_change','shared_observation','bright_patch','target_moved','target_resized','posture_change','aspect_change','partial_onset'}
        if role=='environment_search':
            force|={'coverage_growth','distant_small_target'}
            soft|={'multiple_in_view','scan_direction'}
        if role=='target_recognition':
            soft|={'new_recognition_bin','similar_class'}
        if role=='target_tracking':
            force|={'before_gap','left_projection'}
            soft|={'motion_turning','motion_acceleration','motion_deceleration','traffic_relation'}
        reasons=set(f['reasons'])
        anchor=bool(force & reasons)
        enough=prev is None or tick-prev['simulation_tick']>=50*rules['min_gap_seconds'][role]
        novelty=prev is None or f['reference_mad']>rules['adjacent_mad'] or bool(reasons-{'image_change','similar_class','shared_observation','bright_patch'})
        pick=anchor or bool(enough and novelty and soft & reasons)
        f['keyframe']=pick
        f['selection']=sorted(reasons&(force|soft)) if pick else []
        f['selection_class']='anchor' if anchor else 'change' if pick else 'continuous_only'
        if pick:
            prev=f
            for oid in visible:prev_visible[oid]=f['labels'][oid]
        f['tags']={k:sorted(items) for k,items in sorted(f['tags'].items())}
        f['reasons']={k:sorted(items) for k,items in sorted(f['reasons'].items())}
        f['event_ids']=sorted(f['event_ids'])
    for f in seq:del f['thumb']

