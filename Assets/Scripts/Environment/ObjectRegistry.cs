using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using UnityEngine;

namespace HmrUsv
{
    [Serializable] public class MaritimeType
    {
        public string type, category, visual, color, mobility, policy;
        public Vector3 size;
    }
    [Serializable] public class MaritimeCatalog
    {
        public int version;
        public MaritimeType[] types;
    }
    [Serializable] public class MaritimeObject
    {
        public string object_id, physical_instance_id, object_type, category, kind, visual, color;
        public string motion_state, collider, navigation, ground_truth_ref;
        public Vector3 position, size, local_size, collider_center;
        public float heading;
        public bool movable;
        public bool Blocks => navigation=="blocked";
        public Rect Footprint => WaterwayMap.Box(position,size);
    }
    [Serializable] public class ObjectRegistry
    {
        public string generator="P1.1", scenario_id, difficulty, distribution;
        public int seed;
        public float area_m, clearance_m, hull_radius_m;
        public List<MaritimeObject> objects=new List<MaritimeObject>();
        public static bool Positive(Vector3 v)=>float.IsFinite(v.x+v.y+v.z)&&v.x>0&&v.y>0&&v.z>0;

        public string Conflict(MaritimeObject item,MissionConfig m)
        {
            Rect rect=item.Footprint;
            if(!Positive(item.size)||!float.IsFinite(item.position.y+item.heading)||!WaterwayMap.Inside(rect,area_m/2))
                return "invalid size or outside boundary";
            if(item.Blocks && WaterwayMap.HitsRoute(m,rect,hull_radius_m+clearance_m))
                return "obstructed route";
            foreach(var other in objects){
                if(other.object_id==item.object_id || other.physical_instance_id==item.physical_instance_id)
                    return "duplicate identity";
                if(item.Blocks && other.Blocks && rect.Overlaps(other.Footprint))
                    return "overlap with "+other.object_id;
            }
            return null;
        }

        public void Add(MaritimeObject item,MissionConfig m)
        {
            var reason=Conflict(item,m);
            if(reason!=null) throw new InvalidDataException(item.object_id+": "+reason);
            objects.Add(item);
        }
    }
}
