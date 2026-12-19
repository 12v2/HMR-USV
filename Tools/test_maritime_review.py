"""Lightweight integrity checks against a real recorded frame, never edit raw observations."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from maritime_review import mask_audit, png, read, lines, review


def rejected(fn, label):
    try:
        fn()
    except (ValueError, OSError, SyntaxError, FileExistsError):
        print("REJECTED", label)
        return
    raise AssertionError(label)


def run(root, output):
    rows = lines(root/"TargetAnnotations/instances.jsonl")
    sample = next(x for x in rows if x["visible_pixels"]>0)
    empty = next(x for x in rows if not x["target_visible"])
    def size(x):
        camera = next(b for b in read(root/"mission_config.json")["usvs"] if b["id"]==x["usv_id"])["camera"]
        return camera["width"],camera["height"]
    mask_audit(root,sample,size(sample))
    mask_audit(root,empty,size(empty))
    rejected(lambda:mask_audit(root,dict(sample,bbox_xyxy=[0,0,1,1]),size(sample)),"wrong mask bbox")
    rejected(lambda:mask_audit(root,dict(empty,bbox_xyxy=[1,1,4,4]),size(empty)),"invisible box")
    rejected(lambda:mask_audit(root,dict(sample,mask_ref="../mask.png"),size(sample)),"foreign reference")
    rejected(lambda:mask_audit(root,dict(sample,visible_pixels=-1),size(sample)),"negative count")
    with TemporaryDirectory() as temp:
        bad = Path(temp)/"short.png"
        bad.write_bytes((root/sample["image_ref"]).read_bytes()[:96])
        rejected(lambda:png(bad,size(sample)),"truncated PNG")
    rejected(lambda:review(root,root/"nested"),"write under raw")
    if not (output/root.name/"quality.json").is_file():
        raise ValueError("An existing review is required to exercise overwrite protection")
    rejected(lambda:review(root,output),"overwrite review")
    print("PASS",root.name)


if __name__=="__main__":
    args=argparse.ArgumentParser()
    args.add_argument("mission",type=Path)
    args.add_argument("output",type=Path)
    opt=args.parse_args()
    run(opt.mission,opt.output)

