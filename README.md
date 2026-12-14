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

### Text to RVC in development builds

The development client can synthesize text locally and convert the speech with the selected RVC model. The published 3.1.3 installer does not include this mode. Choose **Text to RVC** in the mode menu, select a model and a TTS engine, enter text, and select an output folder. The client saves the converted WAV there. To listen, select a monitor device separate from the main output in real-time mode first.

- **MeloTTS** supports Korean, English, Japanese and Chinese. Choose English manually to select one of five speakers.
- **Qwen3-TTS CustomVoice** supports speaker selection. The 1.7B variant also accepts delivery instructions.
- **Chatterbox Multilingual** supports expression strength, imported audio and recordings up to 10 seconds. Named presets live in `voice_presets` under `data_root`. Temporary references are cleared on replacement or normal exit.

Language detection runs per sentence. Override it for ambiguous text. Each RVC model uses its saved text conversion settings, then file conversion settings, then real-time settings in order of availability.

#### Local engine setup

Prepare the engines you plan to use separately. The client launches a local Python process for each synthesis job. The repository omits engine environments, dictionaries, model weights and caches. Add a `tts_runtime` object alongside `data_root` and `cache_root` in your local `rvc-build.json`. Replace these example paths with absolute paths to the runtime root and unpacked model directories.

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

The tested Windows setup uses Python 3.11 for the TTS environments. Under `tts_runtime.root`, each environment must provide `Scripts/python.exe`. Both Qwen variants share the same environment.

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

The source snapshot omits Windows runtime bundles, model weights, sample artwork, Studio Blackwhale branding, local signing configuration and private measurement fixtures. The sample manifest lists expected files only. Some tests require these external assets. Building the branded Windows installer also requires a staged runtime, installer resources, signing setup and Inno Setup. Use the Windows download above for a ready-to-run installation.

## Licensing

Studio Blackwhale's original code is available under the [MIT License](LICENSE). Preserve the copyright and permission notices when redistributing it. Upstream RVC code, fonts, libraries and other components retain their respective licenses. The MIT grant does not cover the Studio Blackwhale logo, character artwork or voice model files. Read [COPYRIGHT-NOTICE.txt](COPYRIGHT-NOTICE.txt) for credits and component terms.

## 한국어 안내

개발판의 **Text to RVC**는 MeloTTS, Qwen3-TTS, Chatterbox로 음성을 합성한 뒤 선택한 RVC 모델로 변환합니다. Chatterbox에서는 참조 음성을 녹음하거나 파일로 불러와 프리셋으로 저장할 수 있습니다. [엔진별 설정 방법](#local-engine-setup)을 참고하세요. 이 기능은 3.1.3 설치판에 포함되지 않습니다.

[Windows용 3.1.3 설치 파일](https://huggingface.co/StudioBlackwhale/Blackwhale_RVCv2_Client/resolve/main/Blackwhale-RVCv2-Client-3.1.3-Setup.exe?download=true)에는 CUDA와 DirectML(베타) 실행 환경이 함께 들어 있습니다. 실시간 음성 변환과 여러 오디오 파일의 일괄 변환을 지원합니다.

3.1.3에서 소스 코드를 공개하고 설치 프로그램과 앱의 라이선스 안내를 갱신했습니다. 음성 변환 엔진은 3.1.2와 같습니다. Studio Blackwhale이 작성한 코드에는 MIT 라이선스가 적용됩니다. 로고, 캐릭터, 일러스트, 음성 모델과 외부 구성요소는 각자의 조건을 따릅니다. [저작권과 구성요소별 고지](COPYRIGHT-NOTICE.txt)를 확인해 주세요.
