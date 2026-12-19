using System;
using UnityEngine;

namespace HmrUsv
{
    public sealed class SimulatedImu
    {
        private readonly System.Random noise;

        public SimulatedImu(int seed) => noise = new System.Random(seed);

        public (Quaternion attitude, Vector3 gyro, Vector3 acceleration, Vector3 specificForce) Sample(
            UsvPlatform platform, BoatConfig boat, bool ideal = false)
        {
            Quaternion truth = platform.State.attitude;
            Quaternion globalToBody = Quaternion.Inverse(truth);
            Vector3 gyro = platform.State.gyro_body;
            if (ideal) {
                Vector3 a = globalToBody * platform.AccelerationWorld;
                return (truth,gyro,a,a-globalToBody*Physics.gravity);
            }
            Vector3 accelNoise = Noise(boat.imu.accelNoiseMetersPerSec2);
            Vector3 acceleration = globalToBody * platform.AccelerationWorld + accelNoise;
            return (truth * Quaternion.Euler(Noise(boat.imu.attitudeNoiseDeg)),
                gyro + Noise(boat.imu.gyroNoiseRadPerSec),
                acceleration, acceleration - globalToBody * Physics.gravity);
        }

        private Vector3 Noise(float sigma) => new Vector3(Gaussian(), Gaussian(), Gaussian()) * sigma;

        private float Gaussian()
        {
            double u1 = 1.0 - noise.NextDouble();
            double u2 = noise.NextDouble();
            return (float)(Math.Sqrt(-2.0 * Math.Log(u1)) * Math.Cos(2.0 * Math.PI * u2));
        }
    }
}
