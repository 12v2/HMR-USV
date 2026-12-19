using System;
using System.IO;
using System.Runtime.Serialization.Json;
using System.Text;
using System.Text.RegularExpressions;
using System.Xml;
using System.Xml.Linq;
using UnityEngine;

namespace HmrUsv
{
    [Serializable]
    public sealed class MissionConfig
    {
        public const string RelativePath = "Configs/mission.json";
        public int schemaVersion, simulationHz, platformHz, noiseSeed, overviewWidth, overviewHeight;
        public int overviewHz = 1;
        public double durationSeconds, warmupSeconds, overviewTimeSeconds;
        public string collectionRoot;
        public string scenarioProfile;
        public string motionProfile;
        public GeoOrigin origin;
        public SearchSettings search;
        public BoatConfig[] usvs;

        public static MissionConfig Parse(string json)
        {
            var config = JsonUtility.FromJson<MissionConfig>(json);
            // Archived absolute values remain readable. MissionRunner authorizes the output separately.
            if (config?.collectionRoot?.StartsWith("@",StringComparison.Ordinal) == true)
                config.collectionRoot = StoragePaths.Load().Collection(config.collectionRoot);
            if (config == null || config.schemaVersion != 1 || config.usvs?.Length != 3 ||
                string.IsNullOrWhiteSpace(config.collectionRoot) || !Path.IsPathFullyQualified(config.collectionRoot) ||
                config.simulationHz < 1 || config.simulationHz > 240 ||
                !(config.durationSeconds > 0 && config.durationSeconds <= 86400) ||
                !(config.warmupSeconds >= 0 && config.warmupSeconds <= 60) ||
                !(config.overviewTimeSeconds >= 0 && config.overviewTimeSeconds < config.durationSeconds) ||
                !ValidImageSize(config.overviewWidth, config.overviewHeight) ||
                config.origin == null || !(Math.Abs(config.origin.latitudeDeg) <= 90) ||
                !(Math.Abs(config.origin.longitudeDeg) <= 180) || !double.IsFinite(config.origin.altitudeMeters))
                throw new InvalidDataException("Invalid HMR-USV mission settings.");

            // Unity materializes missing inline serializable objects. Use JSON member
            // presence to distinguish Baseline from an explicitly configured trial.
            using (var reader = JsonReaderWriterFactory.CreateJsonReader(
                Encoding.UTF8.GetBytes(json), XmlDictionaryReaderQuotas.Max))
            {
                var search = OptionalObject(XElement.Load(reader), "search");
                if (search == null) config.search = null;
                else if (OptionalObject(search, "trial") == null) config.search.trial = null;
            }

            config.ValidateRate(config.overviewHz, "overview");
            config.ValidateRate(config.platformHz, "platform");
            for (int i = 0; i < config.usvs.Length; i++)
            {
                BoatConfig boat = config.usvs[i];
                string expectedId = $"USV_{i + 1:00}";
                if (boat == null || boat.id != expectedId ||
                    !Regex.IsMatch(boat.role ?? "", "^[A-Za-z][A-Za-z0-9_]*$") ||
                    boat.camera == null || boat.gps == null || boat.imu == null ||
                    !ValidImageSize(boat.camera.width, boat.camera.height) ||
                    !(boat.camera.verticalFovDeg > 0 && boat.camera.verticalFovDeg < 179) ||
                    !Positive(boat.motionPeriodSeconds) || boat.motionPeriodSeconds == 0 ||
                    !Positive(boat.speedMetersPerSecond) || !Positive(boat.heaveMeters) ||
                    !Positive(boat.rollDeg) || !Positive(boat.pitchDeg) ||
                    !Positive(boat.imu.attitudeNoiseDeg) || !Positive(boat.imu.gyroNoiseRadPerSec) ||
                    !Positive(boat.imu.accelNoiseMetersPerSec2))
                    throw new InvalidDataException($"Invalid settings for {expectedId}.");

                config.ValidateRate(boat.camera.hz, boat.id + " RGB");
                config.ValidateRate(boat.gps.hz, boat.id + " GPS");
                config.ValidateRate(boat.imu.hz, boat.id + " IMU");
            }
            return config;
        }

        // JsonUtility serializes an absent inline TrialSpec as an empty role group.
        // Remove only the implicit member so a captured P1 mission parses like the source.
        public string ToReplayJson()
        {
            string text=JsonUtility.ToJson(this,true);
            if(search==null || search.trial!=null)return text;
            using var reader=JsonReaderWriterFactory.CreateJsonReader(Encoding.UTF8.GetBytes(text),XmlDictionaryReaderQuotas.Max);
            var root=XElement.Load(reader);
            root.Element("search")?.Element("trial")?.Remove();
            using var stream=new MemoryStream();
            using(var writer=JsonReaderWriterFactory.CreateJsonWriter(stream,Encoding.UTF8,false,true))
                root.WriteTo(writer);
            return Encoding.UTF8.GetString(stream.ToArray());
        }

        private static XElement OptionalObject(XElement parent, string name)
        {
            var field = parent.Element(name);
            var type = (string)field?.Attribute("type");
            if (field == null || type == "null") return null;
            if (type != "object") throw new InvalidDataException($"Expected a JSON object for {name}.");
            return field;
        }

        private static bool ValidImageSize(int width, int height) =>
            width > 0 && width <= 4096 && height > 0 && height <= 4096;

        private static bool Positive(float value) => float.IsFinite(value) && value >= 0;

        private void ValidateRate(int rate, string channel)
        {
            if (rate <= 0 || simulationHz % rate != 0)
                throw new InvalidDataException($"{channel} rate must divide simulationHz ({simulationHz}).");
        }
    }

    [Serializable]
    public sealed class GeoOrigin
    {
        public double latitudeDeg, longitudeDeg, altitudeMeters;
    }

    [Serializable]
    public sealed class BoatConfig
    {
        public string id, role;
        public Vector3 start;
        public float headingDeg, speedMetersPerSecond, heaveMeters, rollDeg, pitchDeg, motionPeriodSeconds;
        public RgbConfig camera;
        public GpsConfig gps;
        public ImuConfig imu;
    }

    [Serializable]
    public sealed class RgbConfig
    {
        public int width, height, hz;
        public float verticalFovDeg, yawDeg, pitchDeg;
        public Vector3 localPosition;
    }

    [Serializable]
    public sealed class GpsConfig
    {
        public int hz;
        public bool altitudeAvailable;
        public Vector3 localPosition;
    }

    [Serializable]
    public sealed class ImuConfig
    {
        public int hz;
        public float attitudeNoiseDeg, gyroNoiseRadPerSec, accelNoiseMetersPerSec2;
    }
}
