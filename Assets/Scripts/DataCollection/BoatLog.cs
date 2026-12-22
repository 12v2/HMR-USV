using System;
using System.Globalization;
using System.IO;
using System.Text;
using UnityEngine;

namespace HmrUsv
{
    [Serializable]
    internal sealed class BoatCounts
    {
        public string usvId, role;
        public int rgb, gps, imu, platform;
    }

    internal sealed class BoatLog : IDisposable
    {
        private readonly BoatConfig config;
        private readonly UsvPlatform platform;
        private readonly SimulatedGps gps;
        private readonly SimulatedImu imu;
        private readonly string rgbDirectory;
        private readonly string missionId;
        private readonly ResearchSettings research;
        private readonly System.Random gpsNoise;
        private StreamWriter idealGps, idealImu;
        private MotionLog motionLog;
        private float Gaussian() => (float)(Math.Sqrt(-2*Math.Log(1-gpsNoise.NextDouble()))*Math.Cos(2*Math.PI*gpsNoise.NextDouble()));
        private RgbCapture capture;
        private StreamWriter rgbRows, gpsRows, imuRows, stateRows;

        public Vector2 Measured;
        public float Yaw;
        public Quaternion Attitude = Quaternion.identity;
        public float Altitude;
        public BoatCounts Counts { get; }

        public BoatLog(string missionDirectory, string missionId, BoatConfig config,
            UsvPlatform platform, SimulatedGps gps, int seed, ResearchSettings settings,MotionProfile motion=null)
        {
            this.missionId = missionId;
            research=settings;
            gpsNoise=new System.Random(unchecked(seed+733));
            this.config = config;
            this.platform = platform;
            this.gps = gps;
            imu = new SimulatedImu(seed);
            Counts = new BoatCounts { usvId = config.id, role = config.role };
            string root = Path.Combine(missionDirectory, config.id);
            rgbDirectory = Path.Combine(root, "RGB");
            try
            {
                idealGps=Open(Path.Combine(root,"GroundTruth"),"gps.csv","frame_id,longitude_deg,latitude_deg,altitude_wgs84_m");
                idealImu=Open(Path.Combine(root,"GroundTruth"),"imu.csv","frame_id,qx,qy,qz,qw,gyro_x,gyro_y,gyro_z,linear_x,linear_y,linear_z,specific_x,specific_y,specific_z");
                rgbRows = Open(rgbDirectory, "frames.csv", "frame_id,file,width_px,height_px,vertical_fov_deg");
                gpsRows = Open(Path.Combine(root, "GPS"), "gps.csv",
                    "frame_id,source,longitude_deg,latitude_deg,altitude_wgs84_m");
                imuRows = Open(Path.Combine(root, "IMU"), "imu.csv",
                    "frame_id,source,qx,qy,qz,qw,gyro_body_x_rad_s,gyro_body_y_rad_s,gyro_body_z_rad_s," +
                    "linear_accel_body_x_m_s2,linear_accel_body_y_m_s2,linear_accel_body_z_m_s2," +
                    "specific_force_body_x_m_s2,specific_force_body_y_m_s2,specific_force_body_z_m_s2");
                stateRows = Open(Path.Combine(root, "Platform"), "state.csv",
                    "frame_id,role,world_x_m,world_y_m,world_z_m,heading_deg,speed_m_s,mission_status");
                capture = new RgbCapture(platform.RgbCamera, config.camera.width, config.camera.height);
                if(motion!=null)motionLog=new MotionLog(root,missionId,settings.scenarioId,config,motion,seed);
            }
            catch
            {
                Dispose();
                throw;
            }
        }

        public void RecordMotion(int tick,string utc)
        {
            if(platform.State.tick!=tick)throw new InvalidDataException("Stale platform state "+config.id);
            motionLog?.State(platform.State,utc);
        }

        public void Sample(int tick, double elapsed, string timestamp, int simulationHz, int platformHz)
        {
            string common = FormattableString.Invariant($"{missionId},{config.id},{timestamp},{tick},{elapsed:F9},");
            if (tick % (simulationHz / config.gps.hz) == 0)
            {
                Vector3 antenna=platform.transform.TransformPoint(config.gps.localPosition);
                motionLog?.GpsVelocity(platform.State,antenna,timestamp,Counts.gps+1);
                var truth=gps.Sample(antenna);
                string prefix=common+$"{research.scenarioId},gps,{Counts.gps+1},";
                idealGps.WriteLine(common+$"{research.scenarioId},gps_truth,{Counts.gps+1},"+FormattableString.Invariant($"{truth.longitudeDeg:R},{truth.latitudeDeg:R},{truth.altitudeMeters:R}"));
                var noisy=antenna+new Vector3(Gaussian()*research.gpsHorizontalSigma,Gaussian()*research.gpsVerticalSigma,Gaussian()*research.gpsHorizontalSigma);
                Measured=new Vector2(noisy.x,noisy.z);
                Altitude=noisy.y;
                var fix=gps.Sample(noisy);
                string altitude = config.gps.altitudeAvailable ?
                    fix.altitudeMeters.ToString("F4", CultureInfo.InvariantCulture) : "";
                gpsRows.WriteLine(prefix + FormattableString.Invariant(
                    $"SIM_GPS,{fix.longitudeDeg:F10},{fix.latitudeDeg:F10},{altitude}"));
                Counts.gps++;
            }
            if (tick % (simulationHz / config.imu.hz) == 0)
            {
                string prefix=common+$"{research.scenarioId},imu,{Counts.imu+1},";
                var truth=imu.Sample(platform,config,true);
                var r=truth.attitude;
                idealImu.WriteLine(common+$"{research.scenarioId},imu_truth,{Counts.imu+1},"+ResearchRecorder.Numbers(r.x,r.y,r.z,r.w)+","+Components(truth.gyro)+","+Components(truth.acceleration)+","+Components(truth.specificForce));
                var sample = imu.Sample(platform, config);
                Quaternion q = sample.attitude; Attitude=q; Yaw=q.eulerAngles.y;
                imuRows.WriteLine(prefix + FormattableString.Invariant($"SIM_IMU,{q.x:R},{q.y:R},{q.z:R},{q.w:R},") +
                    $"{Components(sample.gyro)},{Components(sample.acceleration)},{Components(sample.specificForce)}");
                Counts.imu++;
            }
            if (tick % (simulationHz / platformHz) == 0)
            {
                stateRows.WriteLine(common+$"{research.scenarioId},platform_truth,{Counts.platform+1}," + config.role + "," + Components(platform.transform.position) +
                    FormattableString.Invariant($",{platform.HeadingDeg:R},{platform.VelocityWorld.magnitude:R},Collecting"));
                Counts.platform++;
            }
            if ((CapturePipeline.Current?.options.Images??true) && tick % (simulationHz / config.camera.hz) == 0)
            {
                int frameId = Counts.rgb + 1;
                string name = FormattableString.Invariant($"frame_{frameId:D6}.png");
                capture.Save(Path.Combine(rgbDirectory, name));
                rgbRows.WriteLine(common+$"{research.scenarioId},rgb," + FormattableString.Invariant(
                    $"{frameId},{name},{config.camera.width},{config.camera.height},{platform.RgbCamera.fieldOfView:R}"));
                Counts.rgb++;
            }
        }

        private static StreamWriter Open(string directory, string name, string columns)
        {
            Directory.CreateDirectory(directory);
            var writer = new StreamWriter(Path.Combine(directory, name), false, new UTF8Encoding(false))
                { AutoFlush = true };
            writer.WriteLine("mission_id,usv_id,timestamp_utc,simulation_tick,elapsed_s,scenario_id,sensor_id," + columns);
            return writer;
        }

        private static string Components(Vector3 value) =>
            FormattableString.Invariant($"{value.x:R},{value.y:R},{value.z:R}");

        internal void FlushCapture(){motionLog.FlushCapture();idealGps.Flush();idealImu.Flush();rgbRows.Flush();gpsRows.Flush();imuRows.Flush();stateRows.Flush();}
        public void Dispose()
        {
            motionLog?.Dispose();
            idealGps?.Dispose(); idealImu?.Dispose();
            capture?.Dispose();
            rgbRows?.Dispose();
            gpsRows?.Dispose();
            imuRows?.Dispose();
            stateRows?.Dispose();
        }
    }
}
