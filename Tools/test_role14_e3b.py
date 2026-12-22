"""Focused E3-B tests, no Unity runs or collection."""
import numpy as np
import pytest
from role14_e3b import (focus, comparable, context, window, search_grade,
                        recognition_grade, band, ratio, T, FIELDS, unique)

def test_metrics():
    flat=np.zeros((30,30),dtype='uint8')
    grid=(np.indices(flat.shape).sum(0)%2*255).astype('uint8')
    inside=flat==0
    assert focus(flat,inside,32)==(784,0.0)
    assert focus(grid,inside,32)[1]>0
    assert focus(grid,~inside,32)==(0,None)
    assert comparable(grid,grid)==1 and comparable(grid,flat)<1
    cfg=dict(edge_threshold=30,dark_luma=5,bright_luma=250,lower_highlight_luma=220)
    assert context(grid,~inside,cfg)['background_edges']==1
    assert context(grid,inside,cfg)['background_edges'] is None
    assert context(flat+255,~inside,cfg)['lower_highlights']==1
    assert ratio(1,2)==0.5 and ratio(0,0) is None
    assert [band(x,[50,100]) for x in (49,50,100)]==[0,1,2]

def test_separate_roles():
    f=dict(first_ids=[],visible_ids=['a'],adjacent_exact=False,far_ids=['a'])
    assert search_grade(f)[0]=='A'
    assert recognition_grade(dict(target_visible=True,grade='A',focus_lap_var=None))=='C'
    assert recognition_grade(dict(target_visible=True,grade='A',focus_lap_var=120))=='A'
    assert recognition_grade(dict(target_visible=False))=='N'
    f['adjacent_exact']=True
    assert search_grade(f)[0]=='C'

def test_window_identity_and_gaps():
    rows=[]
    for i,ids in enumerate((['a'],['b'],['a'])):
        x=dict.fromkeys(FIELDS,'x')
        x.update(frame_id=i+1,role_id=T,simulation_tick=i*25,visible_ids=ids,qualified_ids=ids)
        rows.append(x)
    w=window(rows,50)
    assert w['grade']=='C' and w['gap_return_ids']==['a']
    rows[1].update(visible_ids=['a'])
    assert window(rows,50)['grade']=='B'
    rows[1]['qualified_ids']=['a']
    assert window(rows,50)['grade']=='A'
    rows[2]['frame_id']=2
    with pytest.raises(ValueError):window(rows,50)
    with pytest.raises(ValueError):unique(rows,['frame_id'])
