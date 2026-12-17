using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Security;
using ForgeAISandboxStageC1;

internal static class PathIntegrityTests
{
    static int passed, failed, skipped;
    static string temp;
    static void Check(string name, Action action)
    {
        try { action(); passed++; Console.WriteLine("PATH_TEST_" + name + "=PASS"); }
        catch (SkipTest e) { skipped++; Console.WriteLine("PATH_TEST_" + name + "=SKIPPED reason=" + e.Message); }
        catch (Exception e) { failed++; Console.WriteLine("PATH_TEST_" + name + "=FAIL error=" + e.GetType().Name + ":" + e.Message); }
    }
    sealed class SkipTest : Exception { public SkipTest(string s) : base(s) { } }
    static void MustReject(string root, string path)
    {
        bool rejected = false; try { PathIntegrity.ResolveUnderRoot(root, path); } catch (SecurityException) { rejected = true; }
        if (!rejected) throw new Exception("path accepted: " + path);
    }
    static void Write(string p, string value) { Directory.CreateDirectory(Path.GetDirectoryName(p)); File.WriteAllText(p, value); }
    static bool TryJunction(string link, string target)
    {
        string cmd = Environment.GetEnvironmentVariable("COMSPEC");
        if (String.IsNullOrEmpty(cmd)) return false;
        ProcessStartInfo psi = new ProcessStartInfo(cmd, "/d /c mklink /J \"" + link + "\" \"" + target + "\"") { UseShellExecute = false, CreateNoWindow = true, RedirectStandardOutput = true, RedirectStandardError = true };
        using (Process p = Process.Start(psi)) { p.WaitForExit(5000); return p.HasExited && p.ExitCode == 0 && Directory.Exists(link); }
    }
    static void MustRejectTree(string path)
    {
        bool rejected = false; try { using (PathIntegrity.CaptureTree(path)) { } } catch (SecurityException) { rejected = true; }
        if (!rejected) throw new Exception("reparse path accepted: " + path);
    }
    static void Main()
    {
        temp = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "disposable", Guid.NewGuid().ToString("N"));
        string root = Path.Combine(temp, "root"), outside = Path.Combine(temp, "outside");
        Directory.CreateDirectory(Path.Combine(root, "normal")); Directory.CreateDirectory(outside);
        Write(Path.Combine(root, "normal", "ok.txt"), "approved"); Write(Path.Combine(outside, "secret.txt"), "outside");
        Check("NORMAL_INSIDE_ROOT", delegate { string p = PathIntegrity.ResolveUnderRoot(root, Path.Combine(root, "normal", "ok.txt")); if (!File.Exists(p)) throw new Exception("not resolved"); using (PathIntegrity g = PathIntegrity.CaptureTree(Path.Combine(root, "normal"))) { if (g.Files.Count != 1) throw new Exception("wrong manifest size"); g.VerifyUnchanged(); } });
        Check("PARENT_TRAVERSAL", delegate { MustReject(root, "..\\outside\\secret.txt"); });
        Check("ABSOLUTE_ESCAPE", delegate { MustReject(root, Path.Combine(outside, "secret.txt")); });
        Check("ADS_AND_DEVICE_PATHS", delegate { MustReject(root, Path.Combine(root, "normal", "ok.txt:stream")); MustReject(root, "\\\\.\\PhysicalDrive0"); MustReject(root, "\\Device\\HarddiskVolume1\\secret"); });
        Check("ABSOLUTE_INSIDE_ROOT", delegate { string p = PathIntegrity.ResolveUnderRoot(root, Path.Combine(root, "normal", "ok.txt")); if (!p.StartsWith(Path.GetFullPath(root), StringComparison.OrdinalIgnoreCase)) throw new Exception("inside absolute path rejected"); });
        Check("INTERMEDIATE_SYMLINK", delegate {
            string link = Path.Combine(root, "bridge"); if (!PathIntegrityTestsNative.Symlink(link, outside, true) || !Directory.Exists(link)) throw new SkipTest("Windows refused or did not materialize unprivileged directory symlink; no privilege changes attempted");
            try { MustRejectTree(root); } finally { if (Directory.Exists(link)) Directory.Delete(link, false); }
        });
        Check("FILE_SYMLINK", delegate {
            string link = Path.Combine(root, "normal", "linked.txt"); if (!PathIntegrityTestsNative.Symlink(link, Path.Combine(outside, "secret.txt"), false) || !File.Exists(link)) throw new SkipTest("Windows refused or did not materialize unprivileged file symlink");
            try { bool rejected = false; try { using (PathIntegrity.CaptureTree(Path.Combine(root, "normal"))) { } } catch (SecurityException) { rejected = true; }
                if (!rejected) throw new Exception("file symlink was included; attributes=" + File.GetAttributes(link)); } finally { if (File.Exists(link)) File.Delete(link); }
        });
        Check("JUNCTION_REPARSE", delegate {
            string junction = Path.Combine(root, "junction"); if (!TryJunction(junction, outside)) throw new SkipTest("mklink /J unavailable or denied for disposable path");
            try { MustRejectTree(junction); } finally { if (Directory.Exists(junction)) Directory.Delete(junction, false); }
        });
        Check("INTERMEDIATE_JUNCTION", delegate {
            string bridge = Path.Combine(root, "junction-parent"); Directory.CreateDirectory(bridge); string junction = Path.Combine(bridge, "redir");
            if (!TryJunction(junction, outside)) throw new SkipTest("mklink /J unavailable or denied for disposable path");
            try { MustRejectTree(bridge); } finally { if (Directory.Exists(junction)) Directory.Delete(junction, false); }
        });
        Check("FILE_REPLACEMENT_IDENTITY", delegate {
            string p = Path.Combine(root, "replace.txt"), moved = Path.Combine(root, "old.txt"); Write(p, "before"); string id = PathIntegrity.CaptureIdentity(p, false);
            File.Move(p, moved); Write(p, "after"); string now = PathIntegrity.CaptureIdentity(p, false); if (id == now) throw new Exception("replacement reused identity");
        });
        Check("PINNED_FILE_REPLACEMENT_BLOCKED", delegate {
            string dir = Path.Combine(root, "pinned"); Directory.CreateDirectory(dir); string p = Path.Combine(dir, "pinned.txt"); Write(p, "pinned"); using (PathIntegrity g = PathIntegrity.CaptureTree(dir))
            {
                bool blocked = false; try { File.Move(p, p + ".moved"); } catch (IOException) { blocked = true; } catch (UnauthorizedAccessException) { blocked = true; }
                if (!blocked) throw new Exception("rename succeeded while validated handle was retained");
            }
        });
        Check("DIRECTORY_REPLACEMENT", delegate {
            string p = Path.Combine(root, "dir-id"); Directory.CreateDirectory(p); string id = PathIntegrity.CaptureIdentity(p, true);
            string old = p + ".old"; Directory.Move(p, old); Directory.CreateDirectory(p); string next = PathIntegrity.CaptureIdentity(p, true); if (id == next) throw new Exception("directory replacement identity unchanged");
        });
        Check("UNEXPECTED_STAGING_FILE", delegate {
            string p = Path.Combine(root, "manifest"); Directory.CreateDirectory(p); Write(Path.Combine(p, "approved.txt"), "a"); using (PathIntegrity g = PathIntegrity.CaptureTree(p))
            {
                bool blocked = false; try { Write(Path.Combine(p, "unexpected.txt"), "x"); } catch (IOException) { blocked = true; } catch (UnauthorizedAccessException) { blocked = true; }
                if (!blocked) { bool detected = false; try { g.VerifyUnchanged(); } catch (SecurityException) { detected = true; } if (!detected) throw new Exception("unexpected file was not detected"); }
            }
        });
        Check("CLEANUP_IDENTITY_MISMATCH_PRESERVES_FILE", delegate {
            string p = Path.Combine(root, "cleanup.txt"), old = p + ".old"; Write(p, "old"); string id = PathIntegrity.CaptureIdentity(p, false); File.Move(p, old); Write(p, "replacement");
            if (PathIntegrity.DeleteFileIfIdentityMatches(p, id)) throw new Exception("mismatched identity was deleted"); if (!File.Exists(p)) throw new Exception("replacement file was removed");
        });
        Check("CLEANUP_DIRECTORY_IDENTITY_MISMATCH_PRESERVES_TREE", delegate {
            string p = Path.Combine(root, "cleanup-root"); Directory.CreateDirectory(p); Write(Path.Combine(p, "keep.txt"), "keep"); string id = PathIntegrity.CaptureIdentity(p, true);
            string old = p + ".old"; Directory.Move(p, old); Directory.CreateDirectory(p); Write(Path.Combine(p, "replacement.txt"), "replacement");
            bool rejected = false; try { PathIntegrity.VerifyCleanupTarget(p, id); } catch (SecurityException) { rejected = true; }
            if (!rejected || !File.Exists(Path.Combine(p, "replacement.txt"))) throw new Exception("changed cleanup tree was not preserved");
        });
        Console.WriteLine("PATH_INTEGRITY_SUMMARY=passed:" + passed + " failed:" + failed + " skipped:" + skipped + " inconclusive:0");
        Environment.ExitCode = failed == 0 ? 0 : 1;
    }
}

internal static class PathIntegrityTestsNative
{
    [System.Runtime.InteropServices.DllImport("kernel32.dll", CharSet = System.Runtime.InteropServices.CharSet.Unicode, SetLastError = true, EntryPoint = "CreateSymbolicLinkW")]
    static extern bool CreateSymbolicLink(string link, string target, int flags);
    public static bool Symlink(string link, string target, bool directory)
    { return CreateSymbolicLink(link, target, (directory ? 1 : 0) | 2); }
}
