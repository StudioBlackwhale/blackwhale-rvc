# Blackwhale RVCv2 Client 4.0 · development

This branch contains the Windows x64 client for real-time and batch RVC conversion, offline Text to RVC, and the 3.1.3 upgrade code. The installer linked below is the previous 3.1.3 release. It does not contain these changes.

[**Download 3.1.3 for Windows**](https://huggingface.co/StudioBlackwhale/Blackwhale_RVCv2_Client/resolve/main/Blackwhale-RVCv2-Client-3.1.3-Setup.exe?download=true) · [All downloads and checksums](https://huggingface.co/StudioBlackwhale/Blackwhale_RVCv2_Client) · [License](LICENSE) · [Third-party notices](COPYRIGHT-NOTICE.txt)

## Changes in 4.0

- The client uses one Python 3.14 runtime. NVIDIA uses PyTorch CUDA. The beta AMD MIGraphX and Intel OpenVINO backends use ONNX Runtime for RVC v2 pitch models with RMVPE. CPU conversion remains available.
- Input noise reduction uses DPDFNet on the CPU by default. With CUDA selected, you can opt into GPU processing using the same weights.
- Chatterbox Multilingual can run in the shared runtime. Development builds can also use external speech engines.
- The Windows upgrade code checks the installed 3.1.3 files and keeps user data separate from obsolete program files.

## Source guide

| Directory | Contents |
| --- | --- |
| `rvc_ui_layout_prototype/` | PySide6 interface, audio routing, real-time processing and file conversion |
| `configs/`, `infer/`, `tools/` | Backend selection, RVC inference, audio utilities and developer tools |
| `packaging/` | Windows launcher, installer and uninstaller sources and build helpers |
| `tests/` | Regression tests for the client and installer |

### Running from source

1. Prepare a Windows x64 Python 3.14.11 environment. See the [runtime guide](packaging/runtime-314.md), [observed versions](environment-observed.txt), [base lock](packaging/runtime-314.lock) and [Chatterbox lock](packaging/runtime-314-chatterbox.lock). Pick one lock. The locks include build-specific packages. Reproducing the packaged runtime requires separately prepared wheels and native components. The integrated lock uses custom Chatterbox and s3tokenizer wheels. These wheels and the native GPU plugin archive are outside this repository.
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
- **Chatterbox Multilingual** supports expression strength, imported audio and recordings up to 10 seconds. Named presets live in `voice_presets` under `data_root`. Temporary references are cleared on replacement or normal exit.

Language detection runs per sentence. Override it for ambiguous text. Each RVC model uses its saved text conversion settings, then file conversion settings, then real-time settings in order of availability.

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

The repository omits model weights, runtime binaries, private measurement fixtures, sample artwork, branding and signing material. Some tests require external assets. The packaging scripts document the release process. Run `build_package.ps1` only in a prepared release workspace with `source/`, `records/`, `release/` and `vendor/` directories. Building the branded installer also requires a staged release workspace, build records, separately supplied vendor resources, the previous release manifest and Inno Setup.

## Licensing

Studio Blackwhale's original code is available under the [MIT License](LICENSE). Preserve the copyright and permission notices when redistributing it. Upstream RVC code, fonts, libraries and other components retain their respective licenses. The MIT grant does not cover the Studio Blackwhale logo, character artwork or voice model files. Read [COPYRIGHT-NOTICE.txt](COPYRIGHT-NOTICE.txt) for credits and component terms.

## 한국어 안내

이 브랜치는 **4.0 개발판 소스**입니다. 위의 Windows 다운로드 링크는 기존 3.1.3 설치 파일입니다.

4.0은 Python 3.14 환경을 공유합니다. NVIDIA는 CUDA를 사용하고 AMD와 Intel은 각각 MIGraphX와 OpenVINO를 사용합니다. AMD와 Intel은 베타이며 피치가 있는 RVC v2 모델과 RMVPE 조합을 지원합니다. 입력 잡음 제거는 기본적으로 CPU에서 실행하며 CUDA 사용자는 GPU 처리를 선택할 수 있습니다.

Text to RVC에서는 Chatterbox를 같은 환경에서 실행할 수 있습니다. 개발판의 외부 음성 합성 엔진 설정은 [엔진별 설정 방법](#local-engine-setup)을 참고하세요. 필요한 파일과 빌드 절차는 [통합 런타임 안내](packaging/runtime-314.md)에 정리했습니다. 모델과 런타임 바이너리는 별도로 준비해야 합니다.

Studio Blackwhale이 작성한 코드는 MIT 라이선스를 따릅니다. 로고, 캐릭터, 음성 모델과 외부 구성요소에는 각각 별도 조건이 적용됩니다. [저작권과 구성요소별 고지](COPYRIGHT-NOTICE.txt)를 확인해 주세요.
