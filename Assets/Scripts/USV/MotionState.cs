using System;
using System.IO;
using UnityEngine;

namespace HmrUsv
{
    [Serializable] public struct Waypoint { public double x,z,speed,arcDeg; }

    [Serializable] public sealed class MotionProfile
    {
        public string id, mode;
        public double initialSpeed, commandSpeed, maxSpeed, maxAcceleration;
        public double maxYawDegPerSec, minRadius, steeringSeconds, headingGain;
        public double swayDamping, turnSlip, headingDeg, turnDegPerSec, waypointTolerance;
        public double accelerationNoise, yawNoiseDegPerSec, gpsVelocitySigma;
        public Waypoint[] waypoints;
        // Zero lookahead preserves the original P2a point-to-point guidance.
        public double lookaheadSeconds, minLookahead, turnAcceleration;

        public void Validate(string boat)
        {
            bool ok=boat==id && (mode=="Straight" || mode=="HeadingHold" || mode=="Turning" || mode=="Waypoint")
                && initialSpeed>=0 && initialSpeed<=maxSpeed && commandSpeed>=0 && commandSpeed<=maxSpeed
                && maxSpeed>0 && maxAcceleration>0 && minRadius>0 && maxYawDegPerSec>0
                && steeringSeconds>0 && headingGain>0 && swayDamping>0 && turnSlip>=0
                && accelerationNoise>=0 && yawNoiseDegPerSec>=0 && gpsVelocitySigma>=0
                && double.IsFinite(maxSpeed+maxAcceleration+maxYawDegPerSec+minRadius+steeringSeconds+
                    headingGain+swayDamping+turnSlip+headingDeg+turnDegPerSec+waypointTolerance+
                    accelerationNoise+yawNoiseDegPerSec+gpsVelocitySigma);
            if(mode=="Waypoint"){
                ok &= waypointTolerance>0 && waypoints!=null && waypoints.Length>0;
                if(waypoints!=null)foreach(var p in waypoints)ok &= double.IsFinite(p.x+p.z);
            }
            if(!ok)throw new InvalidDataException("Invalid motion profile for "+boat);
        }
    }

    [Serializable] public sealed class MotionProfiles
    {
        public int version,seed;
        public string scenario;
        public double currentEast,currentNorth;
        public MotionProfile[] boats;
        public static MotionProfiles Parse(string json,MissionConfig mission)
        {
            var p=JsonUtility.FromJson<MotionProfiles>(json);
            if(p==null || (p.version!=1 && p.version!=2) || mission.simulationHz!=50 || p.boats?.Length!=3 ||
                !double.IsFinite(p.currentEast+p.currentNorth) || mission.search?.trial!=null)
                throw new InvalidDataException("Expected motion v1/v2, 50 Hz, three profiles and no legacy trial.");
            foreach(var b in p.boats){
                if(b==null)throw new InvalidDataException("Missing boat profile");
                if(p.version==1)b.minLookahead=0;
                else if(b.mode!="Waypoint" || !(b.minLookahead>0 && b.lookaheadSeconds>0 &&
                    b.turnAcceleration>0 && b.turnAcceleration<=b.maxAcceleration && b.commandSpeed>0 &&
                    double.IsFinite(b.minLookahead+b.lookaheadSeconds+b.turnAcceleration)))
                    throw new InvalidDataException(b.id+" invalid P2b path-following parameters");
            }
            for(int i=0;i<3;i++)p.boats[i].Validate(mission.usvs[i].id);
            return p;
        }
    }

    // Uniform flow in world east/north axes. Other providers can vary it with time or location.
    public interface IWaterCurrent
    {
        (double east,double north) At(double x,double z,double time);
    }
    public sealed class UniformCurrent : IWaterCurrent
    {
        readonly double east,north;
        public UniformCurrent(double east,double north){this.east=east;this.north=north;}
        public (double east,double north) At(double x,double z,double time)=>(east,north);
    }

    // ENU on Unity X,Z,Y. Heading in radians clockwise from north, positive sway to starboard.
    [Serializable] public struct MotionState
    {
        public int tick,waypoint;
        public double x,z,yaw,surge,sway,yaw_rate,surge_accel,water_speed,ground_speed;
        public double current_east,current_north,command_speed,command_rate;
        public Vector3 position,velocity,acceleration,gyro_body;
        public Quaternion attitude;
        public bool arrived;
        // Unity normalizes the transform quaternion. v4 used that exact orientation.
        internal bool legacy;
        internal Vector3 legacyWorldGyro;
        internal int pathSegment;
    }
}
