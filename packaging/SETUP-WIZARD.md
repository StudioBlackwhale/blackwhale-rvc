# Single-window setup

The public setup executable is a non-elevated .NET Framework WinForms frontend
(`SetupWizard.cs`) with a verified Inno Setup engine appended as an overlay.
The standard Windows 10/11 .NET Framework is used; no additional runtime download.
The signed setup executable contains both the wizard and the administrator worker.
If machine installation or either audio option is selected, the frontend requests
approval before protected operations. Online setup prepares the data first.
User preferences and audio-route migration stay in the original Windows account.

## Online installation and updates

The [automatic installer](online/automatic/README.md) combines two matching
online builds. It selects one complete package based on the presence of an
NVIDIA display adapter. The other package uses CPU PyTorch and retains the AMD
and Intel backends. The following steps describe each individual online build.

For a prepared release workspace, pass `-OnlineTag v4.0.0` to `build_package.ps1`
in addition to the normal release arguments. The default repository is
StudioBlackwhale/blackwhale-rvc. OnlineRepo accepts a GitHub owner/repository.
OnlineDir must be new and outside the stage. Omit all online parameters to
retain the existing offline build. Building never publishes anything.

- Each build produces a signed OnlineSetup.exe in the release
  folder. It contains the wizard, installation engine and fixed resource catalog.
  Place the exact filenames from the generated assets folder directly on the
  matching GitHub release. Keep the catalog with the build records. A local copy
  with the adjacent assets folder can run without a network connection.
- Install or Update retrieves the complete data in chunks of up to 1 GiB.
  The wizard automatically starts the hidden engine after verification. Each supported
  upgrade uses the existing migration and rollback path with the full payload.
  There is no download selection, manual joining or second launch.
- The original user session downloads and resumes into a hash-specific cache.
  Before starting the engine, setup checks available space, the installation
  state and whether the app was opened during the transfer. If approval is
  required, the worker receives bounded blocks over the existing private pipe.
  Reassembly checks the pinned length and SHA-256. Only the disposable download
  cache is removed on success. Adjacent media is retained.

## Previous versions

The 4.0 wizard accepts the Windows registrations of 1.1.0, 1.1.1, 1.1.2,
2.0.0 (final November 4 build), 3.0.0, 3.0.1, 3.1.1, 3.1.2 and 3.1.3.
It checks the version of the launcher and rechecks the registered location,
installation scope and version after downloading. The update pages display
the actual source version. Conflicting or unknown registrations stop setup.

The build uses the original 3.1.3 inventory and a digest-pinned table of
release differences in legacy-releases.json. The helper reconstructs and
checks the original file inventory for each version. Recovery after the 4.0
registration uses a known inventory hash from the journal. The older
single-runtime releases have no secondary DirectML folder. Versions starting
with 2.0.0 have a separate removal wizard with a release-specific digest.

Known release notes left by older upgrades are handled only if their original
path, size and SHA-256 agree. An edited document occupying a required path
stops the upgrade before moving any files. Preserve the fixed document list
for rollback of interrupted upgrades. Keep the supported version table,
wizard and Inno registration checks in sync when adding a release.

## Build

`build_package.ps1` → `compile_installer.ps1` → `build_setup_wizard.ps1`.
The existing Inno engine remains responsible for installation files, shortcuts,
uninstall registration, and installation rollback. The frontend never deletes
installed application folders to implement cancellation.

Before signing, the final 64 bytes are 16-byte ASCII `BWSETUP-PAYLOAD1`, little-endian Int64
engine offset, Int64 engine size, and 32 raw bytes of SHA-256. Use 64-bit offsets for large payloads. The online build
keeps its multi-gigabyte data outside the executable. The frontend extracts into a private
temporary folder, verifies the hash, and holds a read-only sharing lock while
starting the engine. Do not publish the engine alone as the public installer.

## Behavior

- One form: language/scope → agreement → options/destination → install → result.
  Tasks appear above the destination. The combined page starts installation
  directly; there is no separate ready/summary page. The result page is retained.
- The installer offers English, Korean, Japanese, simplified and traditional
  Chinese, Spanish, Brazilian Portuguese, Russian, French and German. Regional
  display languages use the matching translation, e.g. Spanish for es-MX
  and German for de-AT. Traditional Chinese is used for zh-Hant, TW, HK and MO.
  The original license and third-party notices keep their published wording.
- Default to the user's saved RVC language. For updates, try the existing
  install-language.json next. Otherwise use the Windows display language.
  Unsupported display languages fall back to English. Users can change the
  wizard language without changing their existing RVC settings on update.
- Both installation scopes pass the selected language to the hidden engine.
  The interactive wizard localizes audio and download errors. Raw technical
  details for unexpected setup failures are kept in the user's setup log.
- Current-user path: LocalAppData/Programs; all-users path: Program Files.
- All-users installation and privileged audio operations reuse one approved
  worker. It has the character icon and the description "Blackwhale RVCv2 Client
  Setup". Current-user file installation still runs without elevation, even if
  audio operations need the worker. UAC cancellation performs no extraction/install.
- The private named pipe permits only the initiating user, administrators and
  SYSTEM (network identities denied). Both sides check peer process IDs and the
  startup token. Configuration is immutable; the worker only accepts a verified
  engine, verified vendor driver, and bounded VB-CABLE name transactions. There
  is no generic shell, executable, Python-script or registry command endpoint.
- For administrator operations the same setup image starts again, using the system
  directory as its working directory. The worker verifies the connecting process
  path, the pipe peer PID and the progress window owner. Preview builds have no
  worker entry point.
- Machine installation extracts a single copy of the verified engine and optional
  BIN directly into a fresh directory under Program Files with access limited to
  administrators and SYSTEM. The worker sends progress and the engine log over
  the pipe. Only the original process writes into the original user's profile.
- The vendor package has a build-time SHA-256 inventory. Driver setup runs only
  after the worker has copied and checked every listed file inside its own private
  directory. Files added to the installed vendor folder do not enter that directory.
- Current-user installation keeps the existing per-user extraction path. The
  worker never runs an engine from that path.
- Native name transactions validate current names and VB-CABLE identity, verify
  readback, and roll back partial failure. Personal setting migration still runs
  after readback in the original account; it never uses an alternate admin profile.
- `audio_elevation.py` only relays name changes to the pre-approved wizard.
  Standalone repair cannot elevate Python or write device names. The relay and
  native worker each allow the three known aliases and exact restoration of
  previously observed names in the same session.
- Install-time language overrides only the installing user's language field,
  retaining other settings and a recovery snapshot. New Windows users inherit
  install-language.json; existing user preferences are not reset at every launch.
- VB-CABLE installation and device aliasing are independent explicit options.
  Preserve/restore Windows default audio endpoints around new driver installation.
  Audio pending markers and snapshots now live in the user's data folder.
- No default-button mouse snapping; no SetCursorPos or global mouse-setting edits.
- Agreement is right-aligned. Its disabled Next button has a blue-gray fill.
  The license text and native scrollbar sit inside one enclosing border, whose
  right edge aligns with the agreement control. Progress appears below the bar.
- The confirmation screen shows the installation path. Setup checks the
  space required on each drive and reports a shortage only when needed.
  The Windows approval prompt still appears for protected operations.
- The cancellation dialog shows the character and one question about the
  current operation. After success the launch option sits below the title.
- Cancellation is a named event. Inno's normal cancel handler is invoked briefly
  on its off-screen, non-activating tool window because Inno refuses cancellation
  on a hidden wizard. Abort exceptions in progress/file callbacks are swallowed
  by Inno and MUST NOT be substituted for this tested rollback path.
- Inference config precision changes stay in memory; Numba cache is per user,
  so standard users do not need write permission to Program Files.
