using System;
using System.IO;

namespace HmrUsv
{
    internal static class LatestMission
    {
        private const string Marker = ".hmr-mission-id";
        private const string LatestId = "latest_mission.txt";

        public static void Publish(string root, string missionDirectory, string id, BoatConfig[] boats)
        {
            string stage = Path.Combine(root, ".publish-" + id);
            string backup = Path.Combine(stage, "previous");
            using var publishLock = new FileStream(Path.Combine(root, ".hmr-publish.lock"),
                FileMode.OpenOrCreate, FileAccess.ReadWrite, FileShare.None);

            foreach (BoatConfig boat in boats)
            {
                string current = Path.Combine(root, boat.id);
                if (Directory.Exists(current) && !File.Exists(Path.Combine(current, Marker)))
                    throw new IOException("Existing output directory is not managed by HMR-USV: " + current);
            }

            Directory.CreateDirectory(backup);
            int moved = 0;
            bool canDeleteStage = false;
            try
            {
                foreach (BoatConfig boat in boats)
                {
                    string source = Path.Combine(missionDirectory, boat.id);
                    string target = Path.Combine(stage, boat.id);
                    foreach (string original in Directory.EnumerateFiles(source, "*", SearchOption.AllDirectories))
                    {
                        string copy = Path.Combine(target, Path.GetRelativePath(source, original));
                        Directory.CreateDirectory(Path.GetDirectoryName(copy));
                        File.Copy(original, copy);
                    }
                    File.WriteAllText(Path.Combine(target, Marker), id);
                }

                string stagedPointer = Path.Combine(stage, LatestId);
                string pointer = Path.Combine(root, LatestId);
                File.WriteAllText(stagedPointer, id + Environment.NewLine);
                foreach (BoatConfig boat in boats)
                {
                    string current = Path.Combine(root, boat.id);
                    if (Directory.Exists(current)) Directory.Move(current, Path.Combine(backup, boat.id));
                    moved++;
                    Directory.Move(Path.Combine(stage, boat.id), current);
                }
                if (File.Exists(pointer)) File.Replace(stagedPointer, pointer, null);
                else File.Move(stagedPointer, pointer);
                canDeleteStage = true;
            }
            catch
            {
                for (int i = 0; i < moved; i++)
                {
                    string current = Path.Combine(root, boats[i].id);
                    if (Directory.Exists(current)) Directory.Move(current, Path.Combine(stage, boats[i].id));
                    string previous = Path.Combine(backup, boats[i].id);
                    if (Directory.Exists(previous)) Directory.Move(previous, current);
                }
                canDeleteStage = true;
                throw;
            }
            finally
            {
                if (canDeleteStage) Directory.Delete(stage, true);
            }
        }
    }
}
