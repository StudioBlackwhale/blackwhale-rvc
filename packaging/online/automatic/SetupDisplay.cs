// Windows x64 only. Run once in each existing installer process. No WMI,
// command-line override, remote query, driver loading or persisted device ID.
using System;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;

internal static class SetupDisplay {
    const uint Present = 0x00000002;
    static readonly IntPtr Invalid = new IntPtr(-1);

    [StructLayout(LayoutKind.Sequential)]
    struct Device {
        public uint Size;
        public Guid ClassId;
        public uint DevInst;
        public UIntPtr Reserved;
    }

    [DllImport("setupapi.dll", ExactSpelling=true)]
    [DefaultDllImportSearchPaths(DllImportSearchPath.System32)]
    static extern IntPtr SetupDiGetClassDevsW(ref Guid classId, IntPtr enumerator, IntPtr parent, uint flags);

    [DllImport("setupapi.dll", ExactSpelling=true)]
    [DefaultDllImportSearchPaths(DllImportSearchPath.System32)]
    static extern bool SetupDiEnumDeviceInfo(IntPtr devices, uint index, ref Device device);

    [DllImport("setupapi.dll", ExactSpelling=true, CharSet=CharSet.Unicode)]
    [DefaultDllImportSearchPaths(DllImportSearchPath.System32)]
    static extern bool SetupDiGetDeviceInstanceIdW(
        IntPtr devices, ref Device device, StringBuilder id, uint count, out uint required);

    [DllImport("setupapi.dll", ExactSpelling=true)]
    [DefaultDllImportSearchPaths(DllImportSearchPath.System32)]
    static extern bool SetupDiDestroyDeviceInfoList(IntPtr devices);

    internal static bool IsNvidia(string id) {
        return !String.IsNullOrEmpty(id) && Regex.IsMatch(
            id, @"\APCI\\VEN_10DE&DEV_[0-9A-F]{4}(?:&[A-Z0-9_]+)*\\[A-Z0-9&_.-]+\z",
            RegexOptions.CultureInvariant | RegexOptions.IgnoreCase);
    }

    internal static bool HasNvidia() {
        // GUID_DEVCLASS_DISPLAY excludes unrelated NVIDIA audio and USB devices.
        var display = new Guid("4d36e968-e325-11ce-bfc1-08002be10318");
        try {
            var devices = SetupDiGetClassDevsW(ref display, IntPtr.Zero, IntPtr.Zero, Present);
            if (devices == Invalid || devices == IntPtr.Zero) return false;
            try {
                var id = new StringBuilder(1024);
                for (uint index=0; index<4096; ++index) {
                    var item = new Device { Size=(uint)Marshal.SizeOf(typeof(Device)) };
                    if (!SetupDiEnumDeviceInfo(devices, index, ref item)) break;
                    if (item.ClassId != display) continue;
                    id.Length=0;
                    uint required;
                    if (SetupDiGetDeviceInstanceIdW(devices, ref item, id, (uint)id.Capacity, out required)
                            && IsNvidia(id.ToString())) return true;
                }
            } finally { SetupDiDestroyDeviceInfoList(devices); }
        } catch (DllNotFoundException) {
        } catch (EntryPointNotFoundException) {
        } catch (BadImageFormatException) {
        } catch (System.Security.SecurityException) {
        } catch (UnauthorizedAccessException) {
        }
        return false;
    }
}

// A single choice binds the embedded engine, size calculations, online catalog,
// licensing text, worker handshake and final slice digest. Both frontends and
// the worker use the outer signed executable. Inner images are read as data.
internal static class SetupPayloadInfo {
    static readonly bool Cuda = SetupDisplay.HasNvidia();
    static readonly string Prefix = Cuda ? "cuda." : "cpu.";
    internal static readonly long SliceBytes = Cuda ? CudaPayload.SliceBytes : CpuPayload.SliceBytes;
    internal static readonly long PayloadBytes = Cuda ? CudaPayload.PayloadBytes : CpuPayload.PayloadBytes;
    internal static readonly long RequiredBytes = Cuda ? CudaPayload.RequiredBytes : CpuPayload.RequiredBytes;
    internal static readonly string TempGB = Cuda ? CudaPayload.TempGB : CpuPayload.TempGB;
    internal static readonly string RequiredGB = Cuda ? CudaPayload.RequiredGB : CpuPayload.RequiredGB;

    // Suppress beforefieldinit. The worker makes its own choice after PID checks.
    static SetupPayloadInfo() {}

    internal static void CheckDevice() {
        // If the positive device match disappears while a dialog is open,
        // do not fetch the previously selected CUDA installer.
        if (Cuda && !SetupDisplay.HasNvidia())
            throw new InvalidDataException("The NVIDIA device is no longer present");
    }

    internal static string Handshake(string token) {
        return token + "." + (Cuda ? CudaPayload.SliceHash : CpuPayload.SliceHash);
    }

    internal static Stream Resource(string name) {
        var value = Assembly.GetExecutingAssembly().GetManifestResourceStream(Prefix + name);
        if (value == null) throw new InvalidDataException("Missing packaged component");
        return value;
    }

    internal static Stream OpenWrapper() {
        var source = Resource("image");
        try {
            using (var sha=SHA256.Create()) {
                string actual = BitConverter.ToString(sha.ComputeHash(source)).Replace("-","");
                if (actual != (Cuda ? CudaPayload.ImageHash : CpuPayload.ImageHash))
                    throw new InvalidDataException("Setup image failed verification");
            }
            source.Position=0;
            return source;
        } catch { source.Dispose(); throw; }
    }
}
