using System;
using UnityEngine;

namespace HmrUsv
{
    public sealed class UsvPlatform : MonoBehaviour
    {
        [SerializeField] private Camera rgbCamera;
        public Camera RgbCamera { get => rgbCamera; set => rgbCamera = value; }
        public MotionState State { get; private set; }
        public Vector3 VelocityWorld => State.velocity;
        public Vector3 AccelerationWorld => State.acceleration;
        public float HeadingDeg => Mathf.Repeat((float)(State.yaw*180/Math.PI),360);

        public void ApplyCamera(BoatConfig boat)
        {
            RgbConfig config = boat.camera;
            rgbCamera.enabled = false;
            rgbCamera.fieldOfView = config.verticalFovDeg;
            rgbCamera.aspect = (float)config.width / config.height;
            rgbCamera.transform.SetLocalPositionAndRotation(config.localPosition,
                Quaternion.Euler(config.pitchDeg, config.yawDeg, 0));
        }

        public void Commit(MotionState next)
        {
            transform.SetPositionAndRotation(next.position,next.attitude);
            if(next.legacy){
                next.attitude=transform.rotation;
                next.gyro_body=Quaternion.Inverse(next.attitude)*next.legacyWorldGyro;
            }
            State=next;
        }
    }
}
