using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Runtime.Serialization;
using System.Runtime.Serialization.Json;
using System.Windows.Forms;
using System.Threading;

[assembly: AssemblyTitle("Blackwhale RVCv2 Client")]
[assembly: AssemblyDescription("Blackwhale RVCv2 Client")]
[assembly: AssemblyCompany("Studio Blackwhale")]
[assembly: AssemblyProduct("Blackwhale RVCv2 Client")]
[assembly: AssemblyCopyright("© 2026 Studio Blackwhale · MIT-licensed code")]
[assembly: AssemblyVersion("4.0.0.0")]
[assembly: AssemblyFileVersion("4.0.0.0")]

internal static class Launcher
{
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern IntPtr LoadLibraryEx(string path, IntPtr file, uint flags);
    [DllImport("kernel32.dll", CharSet = CharSet.Ansi, ExactSpelling = true)]
    private static extern IntPtr GetProcAddress(IntPtr library, string name);
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern bool SetDllDirectory(string path);
    [UnmanagedFunctionPointer(CallingConvention.Cdecl)]
    private delegate int PythonMain(int count, IntPtr arguments);
    [UnmanagedFunctionPointer(CallingConvention.Cdecl)]
    private delegate void PythonSetString(IntPtr text);

    private static T Function<T>(IntPtr library, string name) where T : class
    {
        IntPtr address = GetProcAddress(library, name);
        if (address == IntPtr.Zero) throw new EntryPointNotFoundException(name);
        return Marshal.GetDelegateForFunctionPointer(address, typeof(T)) as T;
    }

    [DataContract]
    private sealed class UpgradeState
    {
        [DataMember(Name = "root", IsRequired = true)]
        public string Root { get; set; }

        [DataMember(Name = "phase", IsRequired = true)]
        public string Phase { get; set; }
    }

    private static bool UpgradeReady(string root)
    {
        // The installer moves the old launcher away before copying this one.
        // Neither a shortcut nor a worker may load a partially copied runtime.
        string folder = root + ".upgrade-4.0";
        try
        {
            FileAttributes attributes;
            try { attributes = File.GetAttributes(folder); }
            catch (FileNotFoundException) { return true; }
            catch (DirectoryNotFoundException) { return true; }

            const FileAttributes mask = FileAttributes.Directory | FileAttributes.ReparsePoint;
            if ((attributes & mask) != FileAttributes.Directory) return false;
            string path = Path.Combine(folder, "state.json");
            if ((File.GetAttributes(path) & mask) != 0) return false;
            // The helper atomically replaces this journal. Never block that rename.
            using (var input = new FileStream(path, FileMode.Open, FileAccess.Read,
                                             FileShare.Read | FileShare.Delete))
            {
                if (input.Length == 0 || input.Length > 16384) return false;
                var serializer = new DataContractJsonSerializer(typeof(UpgradeState));
                var state = (UpgradeState)serializer.ReadObject(input);
                return state != null && String.Equals(state.Root, root, StringComparison.OrdinalIgnoreCase)
                    && (state.Phase == "committed" || state.Phase == "rolled_back");
            }
        }
        catch (IOException) { return false; }
        catch (UnauthorizedAccessException) { return false; }
        catch (SerializationException) { return false; }
        catch (System.Xml.XmlException) { return false; }
    }

    [STAThread]
    private static int Main(string[] args)
    {
        var allocations = new List<IntPtr>();
        Mutex running = null;
        try
        {
            string executable = Assembly.GetExecutingAssembly().Location;
            string root = Path.GetDirectoryName(executable);
            if (args.Length == 0) running = new Mutex(false, "BlackwhaleRVCv2Client");
            if (!UpgradeReady(root))
            {
                string message = System.Globalization.CultureInfo.CurrentUICulture.TwoLetterISOLanguageName == "ko"
                    ? "4.0 업데이트 완료를 확인할 수 없습니다. 설치가 끝난 뒤 다시 실행하세요. 설치가 중단됐다면 복구 폴더를 보존하세요."
                    : "The 4.0 upgrade is incomplete or cannot be verified. Wait for setup to finish. If interrupted, keep the recovery folder.";
                message += Environment.NewLine + root + ".upgrade-4.0";
                if (args.Length == 0) MessageBox.Show(message, "Blackwhale RVCv2 Client", MessageBoxButtons.OK, MessageBoxIcon.Warning);
                else { try { Console.Error.WriteLine(message); } catch {} }
                return 31;
            }
            string runtime = Path.Combine(root, "runtime");
            string dll = Path.Combine(runtime, "python314.dll");
#if !BLACKWHALE_UNIFIED
#error Only the unified runtime layout is supported.
#endif
            // Never inherit a previous client's alternate interpreter selection.
            Environment.SetEnvironmentVariable("BLACKWHALE_RUNTIME_LAYOUT", "unified");
            Environment.SetEnvironmentVariable("BLACKWHALE_RUNTIME", null);
            if (!File.Exists(dll)) throw new FileNotFoundException("The bundled runtime is missing. Please reinstall the client.", dll);
            Directory.SetCurrentDirectory(root);
            if (!SetDllDirectory(runtime)) throw new Win32Exception(Marshal.GetLastWin32Error());
            IntPtr library = LoadLibraryEx(dll, IntPtr.Zero, 0x00000100 | 0x00001000);
            if (library == IntPtr.Zero) throw new Win32Exception(Marshal.GetLastWin32Error());
            foreach (string value in new[] { executable, runtime }) allocations.Add(Marshal.StringToHGlobalUni(value));
            Function<PythonSetString>(library, "Py_SetProgramName")(allocations[0]);
            Function<PythonSetString>(library, "Py_SetPythonHome")(allocations[1]);
            // Keep the bundled interpreter independent of PYTHONPATH and user site packages.
            var command = new List<string> { executable, "-E", "-s", "-B" };
            // Preserve Python's command-line protocol for multiprocessing spawn.
            if (args.Length > 0) command.AddRange(args);
            else command.Add(Path.Combine(root, "rvc_ui_layout_prototype", "app.py"));
            IntPtr argv = Marshal.AllocHGlobal(IntPtr.Size * (command.Count + 1));
            allocations.Add(argv);
            for (int i = 0; i < command.Count; i++)
            {
                IntPtr value = Marshal.StringToHGlobalUni(command[i]);
                allocations.Add(value);
                Marshal.WriteIntPtr(argv, i * IntPtr.Size, value);
            }
            Marshal.WriteIntPtr(argv, command.Count * IntPtr.Size, IntPtr.Zero);
            return Function<PythonMain>(library, "Py_Main")(command.Count, argv);
        }
        catch (Exception error)
        {
            if(args.Length==0)MessageBox.Show(error.Message, "Blackwhale RVCv2 Client", MessageBoxButtons.OK, MessageBoxIcon.Error);
            else { try { Console.Error.WriteLine(error.ToString()); } catch {} }
            return 1;
        }
        finally
        {
            foreach (IntPtr allocation in allocations) Marshal.FreeHGlobal(allocation);
            if (running != null) running.Dispose();
        }
    }
}
