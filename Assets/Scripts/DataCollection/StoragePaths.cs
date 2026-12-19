using System;
using System.Collections.Generic;
using System.IO;
using System.Text.RegularExpressions;
using UnityEngine;

namespace HmrUsv
{
    // Shared with Tools/hmr_storage.py. Only the selected config can choose a volume.
    [Serializable]
    public sealed class StoragePaths
    {
        public int schemaVersion;
        public string root, raw, datasets, roles, annotations, experiments, models;

        public string Raw => Path.Combine(root, raw);
        public string Experiments => Path.Combine(root, experiments);

        public static StoragePaths Load()
        {
            string file = Environment.GetEnvironmentVariable("HMR_USV_STORAGE");
            if (string.IsNullOrEmpty(file))
                file = Path.GetFullPath(Path.Combine(Application.dataPath, "..", "Configs", "storage.json"));
            if (!Path.IsPathFullyQualified(file)) throw new InvalidDataException("HMR_USV_STORAGE must be absolute");
            return Parse(File.ReadAllText(file));
        }

        public static StoragePaths Parse(string text)
        {
            var cfg = JsonUtility.FromJson<StoragePaths>(text);
            if (cfg == null || cfg.schemaVersion != 1 || string.IsNullOrWhiteSpace(cfg.root)
                || !Path.IsPathFullyQualified(cfg.root) || Array.IndexOf(cfg.root.Replace('\\','/').Split('/'), "..") >= 0)
                throw new InvalidDataException("Invalid storage root in Configs/storage.json");
            cfg.root = Path.GetFullPath(cfg.root);
            if (cfg.root == Path.GetPathRoot(cfg.root))
                throw new InvalidDataException("Use a dedicated directory as the storage root");
            cfg.root = cfg.root.TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar);
            var seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            foreach (string name in new[] { cfg.raw, cfg.datasets, cfg.roles, cfg.annotations, cfg.experiments, cfg.models })
            {
                ValidateName(name);
                if (!seen.Add(name)) throw new InvalidDataException("Storage areas must be separate");
                CheckFolder(Path.Combine(cfg.root, name));
            }
            return cfg;
        }

        static void ValidateName(string name)
        {
            if (string.IsNullOrEmpty(name) || !Regex.IsMatch(name, @"\A[A-Za-z0-9_][A-Za-z0-9_.-]*\z")
                || name.EndsWith(".",StringComparison.Ordinal)
                || Regex.IsMatch(name, @"\A(con|prn|aux|nul|com[1-9]|lpt[1-9])(\..*)?\z", RegexOptions.IgnoreCase))
                throw new InvalidDataException("Invalid storage path component: " + name);
        }

        static void CheckFolder(string path)
        {
            if (File.Exists(path) || (Directory.Exists(path) && (File.GetAttributes(path) & FileAttributes.ReparsePoint) != 0))
                throw new InvalidDataException("Use real directories for writes: " + path);
        }

        static string Resolve(string basis, string token, string input)
        {
            if (string.IsNullOrWhiteSpace(input)) throw new InvalidDataException("Storage path missing");
            string value = input.Replace('\\','/');
            if (value == token) return basis;
            if (value.StartsWith(token + "/", StringComparison.Ordinal)) value = value.Substring(token.Length + 1);
            else if (Path.IsPathFullyQualified(input))
            {
                if (Array.IndexOf(value.Split('/'), "..") >= 0) throw new InvalidDataException("Storage traversal");
                value = Path.GetRelativePath(basis, Path.GetFullPath(input)).Replace('\\','/');
                if (value == ".") return basis;
            }
            else throw new InvalidDataException("Use " + token + " or a path under its configured directory");
            string dest = basis;
            foreach (var item in value.Split('/'))
            {
                ValidateName(item);
                dest = Path.Combine(dest, item);
                CheckFolder(dest);
            }
            return dest;
        }

        public string Collection(string path) => Resolve(Raw, "@raw", path);
        public string Experiment(string path) => Resolve(Experiments, "@experiments", path);

        public string MissionPath(string folder, string id)
        {
            if (!Directory.Exists(Raw)) throw new DirectoryNotFoundException("Configured raw storage unavailable: " + Raw);
            ValidateName(id);
            string path = Path.Combine(Collection(folder), id);
            if (Directory.Exists(path) || File.Exists(path)) throw new IOException("Refusing to reuse a mission: " + path);
            return path;
        }
    }
}

