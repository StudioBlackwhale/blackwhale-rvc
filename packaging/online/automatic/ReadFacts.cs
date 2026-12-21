// Producer-side .NET Framework tool. Reads managed resources without running
// the setup. Run once per image in a fresh process (both have the same name).
using System;
using System.Globalization;
using System.IO;
using System.Reflection;
using System.Text;

internal static class ReadFacts {
    static int Main(string[] args) {
        var bytes = File.ReadAllBytes(args[0]);
        Assembly image = Assembly.ReflectionOnlyLoad(bytes);
        Type facts = image.GetType("SetupPayloadInfo", true);
        string dir = args[1];
        File.WriteAllText(Path.Combine(dir, "version"), image.GetName().Version.ToString(), Encoding.ASCII);
        foreach (string key in new[] {"SliceBytes","PayloadBytes","RequiredBytes","TempGB","RequiredGB"}) {
            object value = facts.GetField(key).GetRawConstantValue();
            string text = Convert.ToString(value, CultureInfo.InvariantCulture);
            File.WriteAllText(Path.Combine(dir,key), text, Encoding.ASCII);
        }
        foreach (string name in new[] {"engine.sha256","slice.sha256","download.json","license.txt",
                                     "payload-manifest.sha256","pair-mode.txt",
                                     "vendor.sha256","vendor-files.json","character.png","app.ico",
                                     "audio_setup_messages.json","character-sad.png"}) {
            var info = image.GetManifestResourceInfo(name);
            if (info == null || info.FileName != null || info.ReferencedAssembly != null ||
                  (info.ResourceLocation & ResourceLocation.Embedded) == 0)
                throw new InvalidDataException("Invalid resource: " + name);
            using(var resource=image.GetManifestResourceStream(name))
            using(var dest=new FileStream(Path.Combine(dir,name),FileMode.CreateNew,FileAccess.Write,FileShare.None)) {
                resource.CopyTo(dest);
            }
        }
        return 0;
    }
}
