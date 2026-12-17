// Stage C.1 filesystem guard. Windows-only; compiled into the Stage B fixture launcher.
using System;
using System.Collections.Generic;
using System.IO;
using System.Runtime.InteropServices;
using System.Security;
using System.Security.Cryptography;
using System.Text;
using Microsoft.Win32.SafeHandles;

namespace ForgeAISandboxStageC1
{
    public sealed class PathIntegrity : IDisposable
    {
        const uint GENERIC_READ = 0x80000000, FILE_READ_ATTRIBUTES = 0x80, DELETE = 0x00010000;
        const uint FILE_SHARE_READ = 1, OPEN_EXISTING = 3;
        const uint FILE_FLAG_BACKUP_SEMANTICS = 0x02000000, FILE_FLAG_OPEN_REPARSE_POINT = 0x00200000;
        const uint FILE_ATTRIBUTE_DIRECTORY = 0x10, FILE_ATTRIBUTE_REPARSE_POINT = 0x400;
        [StructLayout(LayoutKind.Sequential)] struct BY_HANDLE_FILE_INFORMATION
        {
            public uint attributes, creationLow, creationHigh, accessLow, accessHigh, writeLow, writeHigh, volume;
            public uint sizeHigh, sizeLow, links, indexHigh, indexLow;
        }
        [StructLayout(LayoutKind.Sequential)] struct FILE_ATTRIBUTE_TAG_INFO { public uint attributes, reparseTag; }
        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true, EntryPoint = "CreateFileW")]
        static extern SafeFileHandle CreateFile(string name, uint access, uint share, IntPtr security, uint creation, uint flags, IntPtr template);
        [DllImport("kernel32.dll", SetLastError = true)] static extern bool GetFileInformationByHandle(SafeFileHandle handle, out BY_HANDLE_FILE_INFORMATION info);
        [DllImport("kernel32.dll", SetLastError = true)] static extern bool GetFileInformationByHandleEx(SafeFileHandle handle, int infoClass, out FILE_ATTRIBUTE_TAG_INFO info, uint size);
        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true, EntryPoint = "GetFinalPathNameByHandleW")]
        static extern uint GetFinalPathNameByHandle(SafeFileHandle handle, StringBuilder path, uint size, uint flags);
        [StructLayout(LayoutKind.Sequential)] struct FILE_DISPOSITION_INFO { [MarshalAs(UnmanagedType.Bool)] public bool DeleteFile; }
        [DllImport("kernel32.dll", SetLastError = true)] static extern bool SetFileInformationByHandle(SafeFileHandle handle, int infoClass, ref FILE_DISPOSITION_INFO info, uint size);

        public sealed class FileRecord
        {
            public string RelativePath { get; internal set; }
            public string Identity { get; internal set; }
            public string Sha256 { get; internal set; }
        }
        readonly List<SafeFileHandle> handles = new List<SafeFileHandle>();
        readonly Dictionary<string, FileRecord> files = new Dictionary<string, FileRecord>(StringComparer.OrdinalIgnoreCase);
        readonly Dictionary<string, string> directories = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
        string root;
        string rootIdentity;
        bool disposed;

        public static string ResolveUnderRoot(string assignedRoot, string candidate)
        {
            if (String.IsNullOrWhiteSpace(assignedRoot) || String.IsNullOrWhiteSpace(candidate)) throw new SecurityException("Empty path rejected");
            RejectRawPath(candidate);
            string basePath = Normalize(Path.GetFullPath(assignedRoot));
            string full = Normalize(Path.GetFullPath(Path.IsPathRooted(candidate) ? candidate : Path.Combine(basePath, candidate)));
            string prefix = basePath.TrimEnd('\\') + "\\";
            if (!full.Equals(basePath, StringComparison.OrdinalIgnoreCase) && !full.StartsWith(prefix, StringComparison.OrdinalIgnoreCase))
                throw new SecurityException("Path escapes its assigned root: " + candidate);
            return full;
        }

        static void RejectRawPath(string path)
        {
            if (path.IndexOf('\0') >= 0) throw new SecurityException("NUL path component rejected");
            string p = path.Replace('/', '\\');
            if (p.StartsWith("\\\\", StringComparison.Ordinal) || p.StartsWith("\\Device\\", StringComparison.OrdinalIgnoreCase) ||
                p.StartsWith("\\??\\", StringComparison.OrdinalIgnoreCase) || p.StartsWith("\\.\\", StringComparison.Ordinal) ||
                p.StartsWith("\\?\\", StringComparison.Ordinal)) throw new SecurityException("UNC/device/extended path rejected");
            for (int i = 0; i < p.Length; i++) if (p[i] == ':' && !(i == 1 && Char.IsLetter(p[0]))) throw new SecurityException("Alternate data stream rejected");
            string[] parts = p.Split('\\');
            foreach (string part in parts)
            {
                if (part == "..") throw new SecurityException("Parent traversal component rejected");
                if (part.Length == 0) continue;
                if (part == ".") throw new SecurityException("Current-directory component rejected");
                foreach (char c in part) if (c < 32 || c == '<' || c == '>' || c == '"' || c == '|' || c == '?' || c == '*') throw new SecurityException("Invalid Windows path character rejected");
                if (part.EndsWith(".", StringComparison.Ordinal) || part.EndsWith(" ", StringComparison.Ordinal)) throw new SecurityException("Ambiguous trailing dot/space component rejected");
                string stem = part.Split('.')[0].ToUpperInvariant();
                if (stem == "CON" || stem == "PRN" || stem == "AUX" || stem == "NUL" ||
                    (stem.Length == 4 && (stem.StartsWith("COM", StringComparison.Ordinal) || stem.StartsWith("LPT", StringComparison.Ordinal)) && stem[3] >= '1' && stem[3] <= '9'))
                    throw new SecurityException("Reserved DOS device component rejected");
            }
        }
        static string Normalize(string path)
        {
            string p = Path.GetFullPath(path).TrimEnd('\\');
            return p.Length == 2 && p[1] == ':' ? p + "\\" : p;
        }
        static string FinalPath(SafeFileHandle handle)
        {
            StringBuilder b = new StringBuilder(32768);
            uint n = GetFinalPathNameByHandle(handle, b, (uint)b.Capacity, 0);
            if (n == 0 || n >= b.Capacity) throw new IOException("GetFinalPathNameByHandleW failed or exceeded bounded buffer; Win32=" + Marshal.GetLastWin32Error());
            string p = b.ToString();
            if (p.StartsWith("\\\\?\\UNC\\", StringComparison.OrdinalIgnoreCase)) p = "\\\\" + p.Substring(8);
            else if (p.StartsWith("\\\\?\\", StringComparison.Ordinal)) p = p.Substring(4);
            return Normalize(p);
        }
        static string Id(BY_HANDLE_FILE_INFORMATION i)
        { return i.volume.ToString("X8") + ":" + i.indexHigh.ToString("X8") + i.indexLow.ToString("X8"); }

        SafeFileHandle OpenOne(string path, bool directory, string expectedPath)
        {
            uint flags = FILE_FLAG_OPEN_REPARSE_POINT | (directory ? FILE_FLAG_BACKUP_SEMANTICS : 0);
            SafeFileHandle h = CreateFile(path, GENERIC_READ | FILE_READ_ATTRIBUTES, FILE_SHARE_READ, IntPtr.Zero, OPEN_EXISTING, flags, IntPtr.Zero);
            if (h == null || h.IsInvalid) { int e = Marshal.GetLastWin32Error(); if (h != null) h.Dispose(); throw new IOException("CreateFileW path validation failed: " + path + "; Win32=" + e, new System.ComponentModel.Win32Exception(e)); }
            try
            {
                BY_HANDLE_FILE_INFORMATION info;
                if (!GetFileInformationByHandle(h, out info)) throw new IOException("GetFileInformationByHandle failed; Win32=" + Marshal.GetLastWin32Error());
                FILE_ATTRIBUTE_TAG_INFO tag;
                if (!GetFileInformationByHandleEx(h, 9, out tag, (uint)Marshal.SizeOf(typeof(FILE_ATTRIBUTE_TAG_INFO)))) throw new IOException("FileAttributeTagInfo query failed; Win32=" + Marshal.GetLastWin32Error());
                if ((info.attributes & FILE_ATTRIBUTE_REPARSE_POINT) != 0 || (tag.attributes & FILE_ATTRIBUTE_REPARSE_POINT) != 0 || tag.reparseTag != 0) throw new SecurityException("Reparse point rejected: " + path + " tag=0x" + tag.reparseTag.ToString("X8"));
                if (((info.attributes & FILE_ATTRIBUTE_DIRECTORY) != 0) != directory) throw new SecurityException("Unexpected file/directory type: " + path);
                string final = FinalPath(h);
                string expected = Normalize(expectedPath);
                if (!final.Equals(expected, StringComparison.OrdinalIgnoreCase)) throw new SecurityException("Handle final path differs from requested component: " + path + " => " + final);
                handles.Add(h); return h;
            }
            catch { h.Dispose(); throw; }
        }

        void OpenComponents(string full, string allowedRoot, bool finalDirectory)
        {
            string rootFull = Normalize(allowedRoot);
            string prefix = rootFull.TrimEnd('\\') + "\\";
            if (!full.Equals(rootFull, StringComparison.OrdinalIgnoreCase) && !full.StartsWith(prefix, StringComparison.OrdinalIgnoreCase)) throw new SecurityException("Path is outside assigned root");
            string drive = Path.GetPathRoot(full);
            string current = drive;
            string remainder = full.Substring(drive.Length);
            string[] components = remainder.Split(new[] { '\\' }, StringSplitOptions.RemoveEmptyEntries);
            for (int i = 0; i < components.Length; i++)
            {
                current = Path.Combine(current, components[i]);
                bool isFinal = i == components.Length - 1;
                bool isDir = !isFinal || finalDirectory;
                // Inspect every path component with OPEN_REPARSE_POINT and keep its handle open.
                OpenOne(current, isDir, current);
            }
            if (components.Length == 0) OpenOne(full, true, allowedRoot);
        }

        public static PathIntegrity CaptureTree(string assignedRoot)
        {
            PathIntegrity g = new PathIntegrity();
            try
            {
                g.root = Normalize(Path.GetFullPath(assignedRoot));
                RejectRawPath(g.root);
                g.OpenComponents(g.root, g.root, true);
                BY_HANDLE_FILE_INFORMATION rootInfo;
                if (!GetFileInformationByHandle(g.handles[g.handles.Count - 1], out rootInfo)) throw new IOException("Root identity query failed; Win32=" + Marshal.GetLastWin32Error());
                g.rootIdentity = Id(rootInfo); g.directories.Add("", g.rootIdentity);
                g.CaptureDirectory(g.root, "");
                return g;
            }
            catch { g.Dispose(); throw; }
        }
        public static PathIntegrity CaptureDirectoryRoot(string assignedRoot)
        {
            PathIntegrity g = new PathIntegrity();
            try
            {
                g.root = Normalize(Path.GetFullPath(assignedRoot));
                RejectRawPath(g.root);
                g.OpenComponents(g.root, g.root, true);
                BY_HANDLE_FILE_INFORMATION info;
                if (!GetFileInformationByHandle(g.handles[g.handles.Count - 1], out info)) throw new IOException("Directory identity query failed; Win32=" + Marshal.GetLastWin32Error());
                g.rootIdentity = Id(info);
                return g;
            }
            catch { g.Dispose(); throw; }
        }
        void CaptureDirectory(string dir, string relative)
        {
            string[] entries = Directory.GetFileSystemEntries(dir);
            Array.Sort(entries, StringComparer.OrdinalIgnoreCase);
            foreach (string entry in entries)
            {
                string rel = relative.Length == 0 ? Path.GetFileName(entry) : Path.Combine(relative, Path.GetFileName(entry));
                string full = ResolveUnderRoot(root, entry);
                bool isDir = Directory.Exists(full);
                if (!isDir && !File.Exists(full)) throw new SecurityException("Staging entry disappeared or has unsupported type: " + rel);
                OpenComponents(full, root, isDir);
                if (isDir)
                {
                    BY_HANDLE_FILE_INFORMATION dirInfo;
                    if (!GetFileInformationByHandle(handles[handles.Count - 1], out dirInfo)) throw new IOException("Directory identity query failed; Win32=" + Marshal.GetLastWin32Error());
                    directories.Add(rel, Id(dirInfo)); CaptureDirectory(full, rel);
                }
                else
                {
                    SafeFileHandle h = handles[handles.Count - 1];
                    BY_HANDLE_FILE_INFORMATION info;
                    if (!GetFileInformationByHandle(h, out info)) throw new IOException("Identity query failed; Win32=" + Marshal.GetLastWin32Error());
                    if (info.links > 1) throw new SecurityException("Hard-linked staging file rejected: " + rel);
                    string hash = HashFromSameObject(h, info);
                    FileRecord rec = new FileRecord { RelativePath = rel, Identity = Id(info), Sha256 = hash };
                    if (files.ContainsKey(rel)) throw new SecurityException("Duplicate manifest path: " + rel);
                    files.Add(rel, rec);
                }
            }
        }
        static string HashFromSameObject(SafeFileHandle handle, BY_HANDLE_FILE_INFORMATION expected)
        {
            // Open a second read handle while the first pins identity; compare IDs before hashing.
            string path = FinalPath(handle);
            using (SafeFileHandle second = CreateFile(path, GENERIC_READ, FILE_SHARE_READ, IntPtr.Zero, OPEN_EXISTING, FILE_FLAG_OPEN_REPARSE_POINT, IntPtr.Zero))
            {
                if (second == null || second.IsInvalid) throw new IOException("Unable to open pinned file for hashing; Win32=" + Marshal.GetLastWin32Error());
                BY_HANDLE_FILE_INFORMATION actual;
                if (!GetFileInformationByHandle(second, out actual) || Id(actual) != Id(expected) || (actual.attributes & FILE_ATTRIBUTE_REPARSE_POINT) != 0)
                    throw new SecurityException("File identity changed before hashing");
                using (FileStream stream = new FileStream(second, FileAccess.Read, 65536, false))
                using (SHA256 sha = SHA256.Create()) return BitConverter.ToString(sha.ComputeHash(stream)).Replace("-", "");
            }
        }
        public IList<FileRecord> Files { get { return new List<FileRecord>(files.Values).AsReadOnly(); } }
        public string RootIdentity { get { return rootIdentity; } }
        public void VerifyUnchanged()
        {
            if (disposed) throw new ObjectDisposedException("PathIntegrity");
            PathIntegrity now = CaptureTree(root);
            try
            {
                if (now.files.Count != files.Count) throw new SecurityException("Staging manifest file count changed");
                if (now.directories.Count != directories.Count) throw new SecurityException("Staging manifest directory count changed");
                foreach (KeyValuePair<string, string> dir in directories)
                {
                    string id; if (!now.directories.TryGetValue(dir.Key, out id) || id != dir.Value) throw new SecurityException("Staging directory identity changed: " + dir.Key);
                }
                foreach (KeyValuePair<string, FileRecord> pair in files)
                {
                    FileRecord other;
                    if (!now.files.TryGetValue(pair.Key, out other) || other.Identity != pair.Value.Identity || other.Sha256 != pair.Value.Sha256)
                        throw new SecurityException("Staging manifest identity/hash changed: " + pair.Key);
                }
            }
            finally { now.Dispose(); }
        }
        public void VerifyRootIdentity()
        {
            if (disposed) throw new ObjectDisposedException("PathIntegrity");
            if (String.IsNullOrEmpty(rootIdentity) || CaptureIdentity(root, true) != rootIdentity) throw new SecurityException("Staging directory identity changed: " + root);
        }
        public static string CaptureIdentity(string path, bool directory)
        {
            string full = Normalize(Path.GetFullPath(path));
            using (PathIntegrity g = new PathIntegrity())
            {
                string drive = Path.GetPathRoot(full), current = drive;
                string[] pieces = full.Substring(drive.Length).Split(new[] { '\\' }, StringSplitOptions.RemoveEmptyEntries);
                SafeFileHandle last = null;
                for (int i = 0; i < pieces.Length; i++) { current = Path.Combine(current, pieces[i]); last = g.OpenOne(current, i < pieces.Length - 1 || directory, current); }
                if (last == null) last = g.OpenOne(full, true, full);
                BY_HANDLE_FILE_INFORMATION info; if (!GetFileInformationByHandle(last, out info)) throw new IOException("Identity query failed; Win32=" + Marshal.GetLastWin32Error());
                return Id(info);
            }
        }
        public static void VerifyCleanupTarget(string path, string expectedIdentity)
        {
            using (PathIntegrity snapshot = CaptureTree(path))
            {
                if (!String.Equals(snapshot.RootIdentity, expectedIdentity, StringComparison.OrdinalIgnoreCase)) throw new SecurityException("Cleanup root identity changed; preserving tree");
                snapshot.VerifyUnchanged();
            }
        }
        public static bool DeleteFileIfIdentityMatches(string path, string expectedIdentity)
        {
            string full = Normalize(Path.GetFullPath(path));
            RejectRawPath(full);
            if (!String.Equals(CaptureIdentity(full, false), expectedIdentity, StringComparison.OrdinalIgnoreCase)) return false;
            SafeFileHandle h = CreateFile(full, DELETE | FILE_READ_ATTRIBUTES, FILE_SHARE_READ, IntPtr.Zero, OPEN_EXISTING, FILE_FLAG_OPEN_REPARSE_POINT, IntPtr.Zero);
            if (h == null || h.IsInvalid) { if (h != null) h.Dispose(); return false; }
            using (h)
            {
                BY_HANDLE_FILE_INFORMATION info;
                if (!GetFileInformationByHandle(h, out info) || (info.attributes & FILE_ATTRIBUTE_REPARSE_POINT) != 0 || info.links != 1 || Id(info) != expectedIdentity || !String.Equals(FinalPath(h), full, StringComparison.OrdinalIgnoreCase)) return false;
                FILE_DISPOSITION_INFO disposition = new FILE_DISPOSITION_INFO { DeleteFile = true };
                if (!SetFileInformationByHandle(h, 4, ref disposition, (uint)Marshal.SizeOf(typeof(FILE_DISPOSITION_INFO)))) return false;
                return true;
            }
        }
        public void Dispose()
        {
            if (disposed) return; disposed = true;
            for (int i = handles.Count - 1; i >= 0; i--) handles[i].Dispose();
            handles.Clear();
        }
    }
}
