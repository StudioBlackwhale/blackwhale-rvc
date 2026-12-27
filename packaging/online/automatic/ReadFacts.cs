// Producer-side .NET Framework reader. Never invokes the installer or its code.
// Read each image in a fresh process because both variants have the same identity.
using System;
using System.Globalization;
using System.IO;
using System.Reflection;
using System.Text;

internal static class ReadFacts {
    static readonly string[] Shared = {
        "vendor.sha256", "vendor-files.json", "character.png", "character-sad.png",
        "audio_setup_messages.json", "app.ico"
    };
    static readonly string[] Selected = {"engine.sha256", "slice.sha256", "download.json", "license.txt"};
    static readonly string[] Fields = {"SliceBytes", "PayloadBytes", "RequiredBytes", "TempGB", "RequiredGB"};

    static void Constant(Type type, string key, string dir, string prefix) {
        var field = type.GetField(key, BindingFlags.Public | BindingFlags.NonPublic |
                                      BindingFlags.Static | BindingFlags.DeclaredOnly);
        if (field == null || !field.IsLiteral) throw new InvalidDataException("Invalid field: " + key);
        string text = Convert.ToString(field.GetRawConstantValue(), CultureInfo.InvariantCulture);
        File.WriteAllText(Path.Combine(dir, prefix + key), text, Encoding.ASCII);
    }

    static void Copy(Assembly image, string dir, string name) {
        var info = image.GetManifestResourceInfo(name);
        if (info == null || info.FileName != null || info.ReferencedAssembly != null ||
            (info.ResourceLocation & ResourceLocation.Embedded) == 0)
            throw new InvalidDataException("Invalid resource: " + name);
        using (var resource = image.GetManifestResourceStream(name))
        using (var dest = new FileStream(Path.Combine(dir, name), FileMode.CreateNew, FileAccess.Write, FileShare.None))
            resource.CopyTo(dest);
    }

    static int Main(string[] args) {
        bool outer = args.Length == 3 && args[2] == "--automatic";
        if (!outer && args.Length != 2) throw new ArgumentException("image folder [--automatic]");
        Assembly image = Assembly.ReflectionOnlyLoad(File.ReadAllBytes(args[0]));
        string dir = args[1];
        File.WriteAllText(Path.Combine(dir, "version"), image.GetName().Version.ToString(), Encoding.ASCII);
        foreach (string name in Shared) Copy(image, dir, name);
        if (outer) {
            foreach (string variant in new[] {"Cpu", "Cuda"}) {
                string prefix = variant.ToLowerInvariant() + ".";
                Type facts = image.GetType(variant + "Payload", true);
                foreach (string key in Fields) Constant(facts, key, dir, prefix);
                foreach (string key in new[] {"ImageHash", "SliceHash"}) Constant(facts, key, dir, prefix);
                foreach (string name in Selected) Copy(image, dir, prefix + name);
                Copy(image, dir, prefix + "image");
            }
        } else {
            Type facts = image.GetType("SetupPayloadInfo", true);
            foreach (string key in Fields) Constant(facts, key, dir, "");
            foreach (string name in Selected) Copy(image, dir, name);
            Copy(image, dir, "payload-manifest.sha256");
            Copy(image, dir, "pair-mode.txt");
        }
        int expected = Shared.Length + (outer ? 2 * (Selected.Length + 1) : Selected.Length + 2);
        if (image.GetManifestResourceNames().Length != expected)
            throw new InvalidDataException("Unexpected resource set");
        return 0;
    }
}
