using System;
using UnityEngine;

namespace HmrUsv
{
    public sealed class SimulatedGps
    {
        private const double SemiMajor = 6378137.0;
        private const double Flattening = 1.0 / 298.257223563;
        private const double EccentricitySquared = Flattening * (2 - Flattening);
        private const double Degrees = 180.0 / Math.PI;
        private readonly double sinLat, cosLat, sinLon, cosLon, originX, originY, originZ;

        public SimulatedGps(GeoOrigin origin)
        {
            double lat = origin.latitudeDeg / Degrees;
            double lon = origin.longitudeDeg / Degrees;
            sinLat = Math.Sin(lat);
            cosLat = Math.Cos(lat);
            sinLon = Math.Sin(lon);
            cosLon = Math.Cos(lon);
            double n = Radius(sinLat);
            originX = (n + origin.altitudeMeters) * cosLat * cosLon;
            originY = (n + origin.altitudeMeters) * cosLat * sinLon;
            originZ = (n * (1 - EccentricitySquared) + origin.altitudeMeters) * sinLat;
        }

        public (double longitudeDeg, double latitudeDeg, double altitudeMeters) Sample(Vector3 antenna)
        {
            // Unity +X east, +Z north, +Y up. Transform the local ENU tangent plane into ECEF.
            double x = originX - sinLon * antenna.x - sinLat * cosLon * antenna.z + cosLat * cosLon * antenna.y;
            double y = originY + cosLon * antenna.x - sinLat * sinLon * antenna.z + cosLat * sinLon * antenna.y;
            double z = originZ + cosLat * antenna.z + sinLat * antenna.y;
            double p = Math.Sqrt(x * x + y * y);
            if (p < 1e-7)
                return (Math.Atan2(sinLon, cosLon) * Degrees, Math.Sign(z) * 90,
                    Math.Abs(z) - SemiMajor * (1 - Flattening));

            double latitude = Math.Atan2(z, p * (1 - EccentricitySquared));
            for (int i = 0; i < 6; i++)
                latitude = Math.Atan2(z + EccentricitySquared * Radius(Math.Sin(latitude)) *
                    Math.Sin(latitude), p);

            double sin = Math.Sin(latitude);
            double cos = Math.Cos(latitude);
            double altitude = p * cos + z * sin - SemiMajor * Math.Sqrt(1 - EccentricitySquared * sin * sin);
            return (Math.Atan2(y, x) * Degrees, latitude * Degrees, altitude);
        }

        private static double Radius(double sinLat) =>
            SemiMajor / Math.Sqrt(1 - EccentricitySquared * sinLat * sinLat);
    }
}
