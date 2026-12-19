using System;
using UnityEngine;

namespace HmrUsv
{
    [Serializable]
    public sealed class PlannerBoat
    {
        public string id;
        public Vector3 goal;
        public float length,beam,safety,turnReserve,clearanceWeight;
    }

    // A disk enclosing the rectangle at every heading covers yaw sweep, including the stern.
    [Serializable]
    public sealed class ObstacleInflation
    {
        public float radius, effectiveSafety, sweptRadius, minimumWidth;
        public ObstacleInflation(PlannerBoat b, float radiusFloor, float safetyFloor)
        {
            if(!(b.length>0 && b.beam>0 && b.safety>=0 && b.turnReserve>=0 && b.clearanceWeight>=0 &&
                float.IsFinite(b.length+b.beam+b.safety+b.turnReserve+b.clearanceWeight+b.goal.x+b.goal.z)))
                throw new ArgumentException("Invalid dimensions, weights or goal for "+b.id);
            radius=Mathf.Max(radiusFloor,.5f*Mathf.Sqrt(b.length*b.length+b.beam*b.beam));
            effectiveSafety=Mathf.Max(safetyFloor,b.safety);
            sweptRadius=radius+effectiveSafety+b.turnReserve;
            minimumWidth=2*sweptRadius;
        }
    }
}
