using System;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Text;
using System.Windows.Forms;
[assembly: AssemblyTitle("Blackwhale RVCv2 Client")]
[assembly: AssemblyDescription("Blackwhale RVCv2 Client compatibility launcher")]
[assembly: AssemblyCompany("Studio Blackwhale")]
[assembly: AssemblyCopyright("© 2026 Studio Blackwhale · MIT-licensed code")]
[assembly: AssemblyProduct("Blackwhale RVCv2 Client")]
[assembly: AssemblyVersion("4.0.0.0")]
internal static class CompatibilityLauncher
{
    private static string Quote(string text)
    {
        var result = new StringBuilder("\"");
        int slashes = 0;
        foreach (char value in text)
        {
            if (value == '\\') { slashes++; continue; }
            result.Append('\\', value == '"' ? slashes * 2 + 1 : slashes);
            result.Append(value);
            slashes = 0;
        }
        result.Append('\\', slashes * 2);
        return result.Append('"').ToString();
    }
    [STAThread]
    private static int Main(string[] args)
    {
        try
        {
            string root = Path.GetDirectoryName(Assembly.GetExecutingAssembly().Location);
            var quoted = Array.ConvertAll(args, Quote);
            Process.Start(new ProcessStartInfo(Path.Combine(root, "BlackwhaleRVC.exe"), String.Join(" ", quoted))
                { UseShellExecute = false, WorkingDirectory = root });
            return 0;
        }
        catch (Exception error)
        {
            MessageBox.Show(LauncherText.Failure(error), "Blackwhale RVCv2 Client");
            return 1;
        }
    }
}
