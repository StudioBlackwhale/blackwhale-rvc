# Blackwhale RVCv2 Client 3.1.3

A Windows desktop client for real-time voice conversion and batch conversion of audio files with RVC models. The installer includes CUDA and DirectML (beta).

[**Download 3.1.3 for Windows**](https://huggingface.co/StudioBlackwhale/Blackwhale_RVCv2_Client/resolve/main/Blackwhale-RVCv2-Client-3.1.3-Setup.exe?download=true) · [All downloads and checksums](https://huggingface.co/StudioBlackwhale/Blackwhale_RVCv2_Client) · [License](LICENSE) · [Third-party notices](COPYRIGHT-NOTICE.txt)

3.1.3 publishes the client source and updates the license shown in the installer and the app. The audio engine is unchanged from 3.1.2. The Windows installer is self-signed by Studio Blackwhale.

## Source guide

| Directory | Contents |
| --- | --- |
| `rvc_ui_layout_prototype/` | PySide6 interface, audio routing, real-time processing and file conversion |
| `configs/`, `infer/`, `tools/` | Backend selection, RVC inference, audio utilities and developer tools |
| `packaging/` | Windows launcher, installer and uninstaller sources and build helpers |
| `tests/` | Regression tests for the client and installer |

### Running from source

1. Use Windows x64 with a dedicated Python 3.9 environment. [environment-observed.txt](environment-observed.txt) lists the packages observed in the CUDA environment. Some builds are platform-specific. The [DirectML package list](packaging/requirements-dml.txt) describes the differences for a second environment with a different PyTorch version. Keep the two environments separate.
2. Before launching the client, create a local `rvc-build.json` at the repository root so the development client uses separate settings. Replace the example paths with two absolute, non-overlapping folders outside the checkout.
3. Supply the inference weights and voice models for your intended workflow under their respective terms. From the repository root, run `python rvc_ui_layout_prototype/app.py`.

```json
{
  "version": 1,
  "channel": "development",
  "data_root": "D:/RVC-Dev/data",
  "cache_root": "D:/RVC-Dev/cache"
}
```

### Testing and packaging

With the client dependencies installed, run a focused UI test in PowerShell from the repository root.

```powershell
python tools/run_isolated_tests.py --root . --scratch "$env:TEMP/rvc-test" --pattern test_info_terms.py --report "$env:TEMP/rvc-test/info.json"
```

The source snapshot omits Windows runtime bundles, model weights, sample artwork, Studio Blackwhale branding, local signing configuration and private measurement fixtures. The sample manifest lists expected files only. Some tests require these external assets. Building the branded Windows installer also requires a staged runtime, installer resources, signing setup and Inno Setup. Use the Windows download above for a ready-to-run installation.

## Licensing

Studio Blackwhale's original code is available under the [MIT License](LICENSE). Preserve the copyright and permission notices when redistributing it. Upstream RVC code, fonts, libraries and other components retain their respective licenses. The MIT grant does not cover the Studio Blackwhale logo, character artwork or voice model files. Read [COPYRIGHT-NOTICE.txt](COPYRIGHT-NOTICE.txt) for credits and component terms.

## 한국어 안내

[Windows용 3.1.3 설치 파일](https://huggingface.co/StudioBlackwhale/Blackwhale_RVCv2_Client/resolve/main/Blackwhale-RVCv2-Client-3.1.3-Setup.exe?download=true)에는 CUDA와 DirectML(베타) 실행 환경이 함께 들어 있습니다. 실시간 음성 변환과 여러 오디오 파일의 일괄 변환을 지원합니다.

3.1.3에서 소스 코드를 공개하고 설치 프로그램과 앱의 라이선스 안내를 갱신했습니다. 음성 변환 엔진은 3.1.2와 같습니다. Studio Blackwhale이 작성한 코드에는 MIT 라이선스가 적용됩니다. 로고, 캐릭터, 일러스트, 음성 모델과 외부 구성요소는 각자의 조건을 따릅니다. [저작권과 구성요소별 고지](COPYRIGHT-NOTICE.txt)를 확인해 주세요.
