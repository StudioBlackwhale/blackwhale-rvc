# Application sources for Blackwhale RVCv2 Client 4.0

This snapshot contains application sources for the Windows x64 client, Windows launcher and setup, along with tests, dependency locks, notice files and build tools. Each separately built source archive includes SOURCE-MANIFEST.json with its base revision and file hashes. Use the source archive that matches the release you are checking.

## Rebuild and modify

1. Use a clean checkout or unpack the matching release source archive in a fresh folder. Review LICENSE and COPYRIGHT-NOTICE.txt. Each dependency, model, font and asset retains its own terms.
2. See [the runtime guide](packaging/runtime-314.md). Prepare a Python 3.14 Windows x64 runtime using the lock for your distribution. The [FFmpeg build notes](packaging/ffmpeg/BUILDING.md) describe how to build the shared libraries and configure PyAV. For Chatterbox, see [the two-stage offline recipe](packaging/speech-refresh/README.md). The corresponding third-party source companions contain upstream inputs and additional notices.
3. To run from source with the licensed resources you have obtained, see [the project guide](README.md). Launcher resources, sample voice models, application artwork, runtime wheels, model weights, recorded audio, and private credentials are outside this archive. Use the resource paths in the launcher and wizard build scripts to supply your own appropriate icons and artwork. The branded installer also uses product-specific approvals, earlier release records, third-party driver inputs and signing infrastructure. Those private build inputs are supplied by the distributor.
4. [build_launcher.ps1](packaging/build_launcher.ps1) uses the Windows .NET Framework C# compiler. [The release guide](packaging/REVIEW-GUIDE.md) describes the prepared workspace layout for [build_package.ps1](build_package.ps1), the installation engine and the application staging scripts. The original signing operation is external. Use a signing provider under your control for your own distribution.
5. The source-stage check below works offline with a Python 3.11+ interpreter. It checks the archived source inventory and compares the copied application code, dependency notices and public fonts against a prepared stage. It does not examine operating-system libraries, model correctness, runtime internals, or private signing tools.

```powershell
python -I -B packaging/verify_source_archive.py --archive <archive.zip> --sha256 <digest> --stage <prepared-stage>
```

Use --source instead of --stage for a development checkout that contains unshipped test and developer tools. Omit both to verify only archive contents. The release manifest should provide the expected archive digest separately.

