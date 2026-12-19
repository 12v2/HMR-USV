"""Contract tests for V1.2. Read-only project access; all fault injection uses temporary files."""
import tempfile
import unittest
from pathlib import Path

from maritime12_review import slices, read, digest, mask_audit
from maritime12_index import inventory

ROOT=Path(__file__).resolve().parents[1]
CONF=ROOT/"Configs"/"MaritimeV12"


class TestCollection(unittest.TestCase):
    def test_scene_contract(self):
        lib=read(CONF/"library.json")
        recipes={x["type"]:x for x in lib["entries"]}
        self.assertEqual(len(recipes),len(lib["entries"]))
        static={t["type"] for t in read(CONF/"object_catalog.json")["types"]}
        seeds=set()
        for num in range(1,11):
            key=f"S{num:02d}"
            profile=read(CONF/(key+".json"))
            self.assertEqual(profile["scenario"],key)
            self.assertEqual(profile["revision"],"MaritimeV1.2")
            self.assertEqual({b["id"]:b["role"] for b in profile["boats"]},
                             dict(USV_01="environment_search",USV_02="target_recognition",USV_03="target_tracking"))
            layout=read(CONF/"Layouts"/(key+".json"))
            self.assertEqual(layout["id"],key)
            seeds.add(layout["seed"])
            for obj in layout["pieces"]:
                self.assertIn(obj["type"],static)
            traffic=read(CONF/"Traffic"/(key+".json"))["scenarios"][0]
            self.assertEqual(traffic["map"],key)
            self.assertTrue(any(x["mode"]=="Voyage" for x in traffic["obstacles"]))
            for obj in traffic["obstacles"]:
                self.assertIn(obj["type"],recipes)
                if obj["mode"]=="Voyage":
                    self.assertGreaterEqual(len(obj["points"]),2)
                    self.assertEqual(len(obj["points"]),len(obj["legSpeeds"]))
                    self.assertGreater(min(obj["legSpeeds"]),0)
        self.assertEqual(len(seeds),10)

    def test_resources(self):
        old=read(ROOT/"Configs/MaritimeV1/assets.json")["meshes"]
        new=read(CONF/"assets.json")["meshes"]
        signed={(v["mesh"],v["sha256"]) for v in new}
        self.assertTrue(all((v["mesh"],v["sha256"]) in signed for v in old))
        self.assertEqual(len({h for _,h in signed}),len(new))
        for ident,h in signed:
            self.assertEqual(digest(ROOT/"Assets/Resources/Maritime"/(ident+".bytes")),h)
        lib=read(CONF/"library.json")
        for e in lib["entries"]:
            visual,hull,drive=[next(z for z in lib[k+"s"] if z["id"]==e[k]) for k in ("visual","hull","drive")]
            for dim in ("width","length"):
                self.assertTrue(0<visual[dim]<=hull[dim])
            for dim in ("maxSpeed","acceleration","maxTurnDeg"):
                self.assertGreater(drive[dim],0)

    def test_long_presets(self):
        cfg=read(CONF/"capture.json")
        profiles={r["name"]:r for r in cfg["presets"]}
        for minutes in (5,15,30):
            p=profiles[str(minutes)+"min"]
            self.assertEqual(p["seconds"],minutes*60)
            self.assertEqual(len(p["hz"]),3)
            self.assertTrue(all(50%hz==0 for hz in p["hz"]))
        self.assertLessEqual(cfg["flushSeconds"],cfg["segmentSeconds"])

    def test_torn_segment(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)/"data.jsonl"
            first=b'{"tick":1}\n'
            p.write_bytes(first+b'{"tick":')
            def take(end):
                span={p.name:dict(first_byte=0,end_exclusive=end)}
                return list(slices(p.parent,span,p.name))
            self.assertEqual(take(len(first)),[{"tick":1}])
            with self.assertRaises(ValueError):
                take(p.stat().st_size)
            with self.assertRaises(ValueError):
                take(len(first)-1)

    def test_csv_commits(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)/"frames.csv"
            a=b"tick,file\r\n0,a.png\r\n"
            p.write_bytes(a+b"10,b.png\r\n")
            span={p.name:dict(first_byte=len(a),end_exclusive=p.stat().st_size)}
            self.assertEqual(list(slices(p.parent,span,p.name)),[dict(tick="10",file="b.png")])

    def test_malformed_stream(self):
        with tempfile.TemporaryDirectory() as t:
            source=Path(t)/"mission"
            source.mkdir()
            (source/"frames.csv").write_bytes(b"a,b\n1\n")
            with self.assertRaises(ValueError):
                inventory(source,Path(t))

    def test_invisible_has_no_box(self):
        with self.assertRaises(ValueError):
            mask_audit(ROOT,dict(bbox_xyxy=[1,2,3,4],visible_pixels=0,projected_pixels=0,
                                 target_visible=False,visible_ratio=0,occlusion_ratio=-1,mask_ref=""),(4,4))


if __name__=="__main__":
    unittest.main(verbosity=2)

