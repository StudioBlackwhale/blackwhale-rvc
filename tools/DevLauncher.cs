using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Windows.Forms;
using System.Threading;

[assembly: AssemblyTitle("Blackwhale RVCv2 Client [DEV]")]
[assembly: AssemblyDescription("Blackwhale RVCv2 Client [DEV]")]
[assembly: AssemblyCompany("Studio Blackwhale")]
[assembly: AssemblyProduct("Blackwhale RVCv2 Client [DEV]")]
[assembly: AssemblyCopyright("© 2026 Studio Blackwhale · MIT-licensed code")]
[assembly: AssemblyVersion("3.1.3.0")]
[assembly: AssemblyFileVersion("3.1.3.0")]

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

    [STAThread]
    private static int Main(string[] args)
    {
        var allocations = new List<IntPtr>();
        Mutex running = null;
        try
        {
            string executable = Assembly.GetExecutingAssembly().Location;
            string root = Path.GetDirectoryName(executable);
            // Separate from the release installer's AppMutex. Never block an
            // unrelated release installation, or silently launch its profile.
            if (!File.Exists(Path.Combine(root, "rvc-build.json")))
                throw new FileNotFoundException("Development profile rvc-build.json is missing. Release settings will not be opened.");
            if (args.Length == 0) running = new Mutex(false, "BlackwhaleRVCv2Client-Development");
            string runtime = Path.Combine(root, "runtime");
            // [BETA] DirectML lives in its own runtime. The app decides (configs/compute_backend.py)
            // and restarts with this variable; child processes inherit it and load the same runtime.
            if (string.Equals(Environment.GetEnvironmentVariable("BLACKWHALE_RUNTIME"), "dml", StringComparison.OrdinalIgnoreCase))
            {
                string alternate = Path.Combine(root, "runtime-dml");
                if (File.Exists(Path.Combine(alternate, "python39.dll"))) runtime = alternate;
                else Environment.SetEnvironmentVariable("BLACKWHALE_RUNTIME", null);
            }
            string dll = Path.Combine(runtime, "python39.dll");
            if (!File.Exists(dll)) throw new FileNotFoundException("The bundled runtime is missing. Please reinstall the client.", dll);
            Directory.SetCurrentDirectory(root);
            if (!SetDllDirectory(runtime)) throw new Win32Exception(Marshal.GetLastWin32Error());
            IntPtr library = LoadLibraryEx(dll, IntPtr.Zero, 0x00000100 | 0x00001000);
            if (library == IntPtr.Zero) throw new Win32Exception(Marshal.GetLastWin32Error());
            foreach (string value in new[] { executable, runtime }) allocations.Add(Marshal.StringToHGlobalUni(value));
            Function<PythonSetString>(library, "Py_SetProgramName")(allocations[0]);
            Function<PythonSetString>(library, "Py_SetPythonHome")(allocations[1]);
            var command = new List<string> { executable };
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
            int result = Function<PythonMain>(library, "Py_Main")(command.Count, argv);
            if (result != 0 && args.Length == 0)
                MessageBox.Show("The development client could not start. Check rvc-build.json and access to its data/cache folders. Release settings were not used.", "Blackwhale RVCv2 Client [DEV]", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return result;
        }
        catch (Exception error)
        {
            if (args.Length > 0) Console.Error.WriteLine(error);
            else MessageBox.Show(error.Message, "Blackwhale RVCv2 Client [DEV]", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
        finally
        {
            foreach (IntPtr allocation in allocations) Marshal.FreeHGlobal(allocation);
            if (running != null) running.Dispose();
        }
    }
}
