# Blackwhale RVCv2 Client 4.0 · development

This branch contains the Windows x64 client for real-time and batch RVC conversion, offline Text to RVC, and the 4.0 installer with in-place upgrades. The installer linked below is the previous 3.1.3 release. It does not contain these changes.

[**Download 3.1.3 for Windows**](https://huggingface.co/StudioBlackwhale/Blackwhale_RVCv2_Client/resolve/main/Blackwhale-RVCv2-Client-3.1.3-Setup.exe?download=true) · [All downloads and checksums](https://huggingface.co/StudioBlackwhale/Blackwhale_RVCv2_Client) · [License](LICENSE) · [Third-party notices](COPYRIGHT-NOTICE.txt)

In real-time mode, choose **ASIO®** under **Audio devices** if available. Set the sample rate in your audio interface’s driver control panel.

ASIO is a registered trademark of Steinberg Media Technologies GmbH.

## Changes in 4.0

The client and Windows setup support English, Korean, Japanese, Simplified Chinese, Traditional Chinese, Spanish, Brazilian Portuguese, Russian, French and German.

- The client uses one Python 3.14 runtime. NVIDIA uses PyTorch CUDA. The beta AMD MIGraphX and Intel OpenVINO backends use ONNX Runtime for RVC v2 pitch models with RMVPE. CPU conversion remains available.
- Input noise reduction uses DPDFNet on the CPU by default. With CUDA selected, you can opt into GPU processing using the same weights.
- Chatterbox Multilingual can run in the shared runtime. Development builds can also use external speech engines.
- [Windows setup](packaging/SETUP-WIZARD.md) can [select the CPU or CUDA package](packaging/online/automatic/README.md), verify its contents and install from a download or local media. It recognizes nine previous releases from 1.1.0 through 3.1.3 and keeps user settings and models. The [packaging guide](packaging/REVIEW-GUIDE.md) lists the inputs for a release build.
- The [offline3 Chatterbox build](packaging/speech-refresh/README.md) uses SudachiPy and SudachiDict Core for Japanese. In Text to RVC, you can listen to or save the synthesized speech before voice conversion and reuse the same take with different RVC settings.

## Source guide

| Directory | Contents |
| --- | --- |
| `rvc_ui_layout_prototype/` | PySide6 interface, audio routing, real-time processing and file conversion |
| `configs/`, `infer/`, `tools/` | Backend selection, RVC inference, audio utilities and developer tools |
| `packaging/` | Windows launcher, installer and uninstaller sources and build helpers |
| `tests/` | Regression tests for the client and installer |

### Running from source

1. Prepare a Windows x64 Python 3.14.11 environment. See the [runtime guide](packaging/runtime-314.md), [observed versions](environment-observed.txt), [CUDA base](packaging/runtime-314.lock), [CUDA with Chatterbox](packaging/runtime-314-chatterbox.lock), [CPU base](packaging/runtime-314-cpu.lock) and [CPU with Chatterbox](packaging/runtime-314-chatterbox-cpu.lock) dependency lists. Pick one lock. The locks include build-specific packages. Reproducing the packaged runtime requires separately prepared wheels and native components. The integrated lock uses custom Chatterbox and s3tokenizer wheels. These wheels and the native GPU plugin archive are outside this repository.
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

### Text to RVC in development builds

The development client can synthesize text locally and convert the speech with the selected RVC model. The published 3.1.3 installer does not include this mode. Choose **Text to RVC** in the mode menu, select a model and a TTS engine, enter text, and select an output folder. The client saves the converted WAV there. To listen, select a monitor device separate from the main output in real-time mode first.

- **MeloTTS** supports Korean, English, Japanese and Chinese. Choose English manually to select one of five speakers.
- **Qwen3-TTS CustomVoice** supports speaker selection. The 1.7B variant also accepts delivery instructions.
- **Chatterbox Multilingual** lets you choose from 23 languages. Automatic detection covers Korean, English, Japanese and Chinese. The engine supports expression strength, imported audio and recordings up to 10 seconds. Named presets live in `voice_presets` under `data_root`. Temporary references are cleared on replacement or normal exit.

With Chatterbox selected, use **Generate** to create a take you can listen to or save before conversion. **Apply RVC** uses the latest take with the current model and settings. **Generate TTS + apply RVC** reads the text again and converts the new take.

Automatic detection runs per sentence for the four supported languages. Select a language manually for ambiguous text or for any of the other 19 Chatterbox languages. Each RVC model uses its saved text conversion settings, then file conversion settings, then real-time settings in order of availability.

#### Shared Chatterbox runtime

For the integrated configuration, place the prepared Python environment under `runtime/` and the [listed Chatterbox files](packaging/chatterbox-weights.json) under `assets/chatterbox/`. The worker uses `runtime/python.exe`. The [runtime guide](packaging/runtime-314.md) describes the offline dependencies. The external settings below are optional for this configuration.

#### Local engine setup

For external development engines, prepare a separate environment for each engine. The client launches a local Python process for each synthesis job. The repository omits engine environments, dictionaries, model weights and caches. Add a `tts_runtime` object alongside `data_root` and `cache_root` in your local `rvc-build.json`. Replace these example paths with absolute paths to the runtime root and unpacked model directories.

```json
{
  "tts_runtime": {
    "root": "D:/RVC-Dev/tts",
    "models": {
      "melo": "D:/RVC-Dev/models/MeloTTS-Korean",
      "melo_en": "D:/RVC-Dev/models/MeloTTS-English",
      "melo_ja": "D:/RVC-Dev/models/MeloTTS-Japanese",
      "melo_zh": "D:/RVC-Dev/models/MeloTTS-Chinese",
      "qwen": "D:/RVC-Dev/models/Qwen3-TTS-12Hz-0.6B-CustomVoice",
      "qwen17": "D:/RVC-Dev/models/Qwen3-TTS-12Hz-1.7B-CustomVoice",
      "chatterbox": "D:/RVC-Dev/models/chatterbox"
    }
  }
}
```

The external TTS environments described here use Python 3.11. Under `tts_runtime.root`, each environment must provide `Scripts/python.exe`. Both Qwen variants share the same environment.

| Folder | Local requirements |
| --- | --- |
| `melo/` | MeloTTS 0.1.2, g2pkk, language dictionaries and tokenizer assets. Supply `config.json` and `checkpoint.pth` in each model directory. |
| `melo-korean-backend/` | Install `python-mecab-ko==1.3.7` with its dictionary in this separate target directory to avoid colliding with Japanese MeCab on Windows. |
| `qwen/` | `qwen-tts==0.1.1` and the selected CustomVoice checkpoint. |
| `chatterbox/` | Chatterbox Multilingual with support for `from_local(..., t3_model="v3")`, the v3 weights and the Chinese lookup dictionary for Chinese speech. |

Populate the offline caches under `tts_runtime.root/cache` before generating speech. See [the bridge](rvc_ui_layout_prototype/tts_bridge.py) for the cache locations and [the runner](rvc_ui_layout_prototype/tts_runner.py) for the model APIs. Check each engine and model's terms before use or redistribution.

### Testing and packaging

With the client dependencies installed, run a focused UI test in PowerShell from the repository root.

```powershell
python tools/run_isolated_tests.py --root . --scratch "$env:TEMP/rvc-test" --pattern test_info_terms.py --report "$env:TEMP/rvc-test/info.json"
```

The repository omits model weights, runtime binaries, private measurement fixtures, sample artwork, Studio Blackwhale branding and signing material. For integration tests, pass an external fixture tree to `tools/run_development_tests.ps1` using `-FixtureRoot` along with explicit runtime, asset, scratch and report directories. This supplies the missing icons, bundled sample and historical pitch measurements to the temporary test copy. Keep private assets and the test environment file outside the public checkout. The packaging scripts document the release process. Run `build_package.ps1` only in a prepared release workspace with `source/`, `records/`, `release/` and `vendor/` directories. Building the branded installer also requires a staged release workspace, build records, separately supplied vendor resources, the previous release manifest and Inno Setup.

## Licensing

Studio Blackwhale's original code uses the [MIT License](LICENSE) unless a file specifies separate terms. The standalone [Pitch CLI](infer/lib/pitch_cli.py) specifies GPL-3.0-or-later. Preserve the copyright and permission notices when redistributing it. Upstream RVC code, fonts, libraries and other components retain their respective licenses. The MIT grant does not cover the Studio Blackwhale logo, character artwork or voice model files. Read [COPYRIGHT-NOTICE.txt](COPYRIGHT-NOTICE.txt) for credits and component terms.

## 한국어 안내

이 브랜치는 **4.0 개발판 소스**입니다. 위의 Windows 다운로드 링크는 기존 3.1.3 설치 파일입니다.

[4.0 설치기](packaging/SETUP-WIZARD.md)는 [CPU용 또는 CUDA용 설치 데이터를 자동으로 선택](packaging/online/automatic/README.md)하며 온라인 설치와 로컬 설치를 지원합니다. 등록된 구버전 9종을 감지하며 설정과 모델을 유지합니다. [빌드 준비](packaging/REVIEW-GUIDE.md)에서 필요한 파일을 확인하세요.

- 실시간 변환 화면의 **오디오 장치**에서 **ASIO®**를 선택하면 오디오 인터페이스의 드라이버 설정에 따라 샘플레이트가 정해집니다.
- 실시간 또는 파일 변환 화면에서 **AI 입력 노이즈 제거**를 켭니다. NVIDIA CUDA를 사용할 때는 **프로그램 설정 → 일반 → 장치 설정(베타) → 변경**에서 **AI 입력 노이즈 제거에 CUDA 사용**을 선택하고 저장한 뒤 앱을 다시 시작하세요.
- 앱과 설치 프로그램은 한국어, 영어, 일본어, 중국어 간체·번체, 스페인어, 브라질 포르투갈어, 러시아어, 프랑스어, 독일어를 지원합니다.
- Chatterbox는 23개 언어를 직접 선택할 수 있습니다. 자동 감지는 한국어, 영어, 일본어, 중국어를 지원합니다.
- Text to RVC에서 Chatterbox를 선택하고 **생성**을 누르면 RVC 변환 전의 TTS 음성을 듣거나 저장할 수 있습니다. **RVC 변환**은 마지막으로 생성한 음성에 현재 모델과 설정을 적용합니다. **TTS 생성 + RVC 변환**은 문장을 새로 읽은 뒤 변환합니다.

4.0은 Python 3.14 환경을 공유합니다. NVIDIA는 CUDA를 사용하고 AMD와 Intel은 각각 MIGraphX와 OpenVINO를 사용합니다. AMD와 Intel은 베타이며 피치가 있는 RVC v2 모델과 RMVPE 조합을 지원합니다. 입력 잡음 제거는 기본적으로 CPU에서 실행하며 CUDA 사용자는 GPU 처리를 선택할 수 있습니다.

Text to RVC에서는 Chatterbox를 같은 환경에서 실행할 수 있습니다. 개발판의 외부 음성 합성 엔진 설정은 [엔진별 설정 방법](#local-engine-setup)을 참고하세요. 필요한 파일과 빌드 절차는 [통합 런타임 안내](packaging/runtime-314.md)에 정리했습니다. 모델과 런타임 바이너리는 별도로 준비해야 합니다.

별도 조건을 명시한 파일 외에 Studio Blackwhale이 작성한 코드에는 MIT 라이선스를 적용합니다. 독립 도구 [Pitch CLI](infer/lib/pitch_cli.py)에는 GPL-3.0-or-later를 명시했습니다. 로고, 캐릭터, 음성 모델과 외부 구성요소에는 각각 별도 조건이 적용됩니다. [저작권과 구성요소별 고지](COPYRIGHT-NOTICE.txt)를 확인해 주세요.
