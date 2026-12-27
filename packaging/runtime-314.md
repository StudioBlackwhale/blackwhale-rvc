# Windows x64 통합 후보 재현

개발판은 CPython 3.14.11 x64, 공식 onnxruntime 1.32.0과 dpdfnet 0.6.0을 한 런타임에 설치한다. CPU와 NVIDIA CUDA 음성 변환에는 PyTorch를 사용한다. 다른 ONNX Runtime 휠을 같은 폴더에 설치하지 않는다.

### 제조사별 GPU 가속

- NVIDIA GPU는 PyTorch CUDA, AMD와 Intel GPU는 각각 MIGraphX 또는 OpenVINO를 사용한다. AMD·Intel 경로는 베타이며 RVC v2 음높이 모델과 RMVPE 조합을 지원한다. 이 모드에서 Chatterbox 합성은 CPU를 쓴다.
- 입력 잡음 제거는 같은 DPDFNet ONNX 파일을 사용한다. 기본 CPU 처리는 공식 dpdfnet과 ONNX Runtime에 맡긴다. CUDA를 선택한 사용자가 잡음 제거 가속을 켜면 기존 PyTorch가 해당 GPU에서 처리한다. 별도 CUDA용 ONNX Runtime 휠이나 모델 파일을 설치하지 않는다.
- Intel은 `runtime/vendor-ep/intel`의 OpenVINO 1.9.0 GPU 플러그인을 사용한다. 선택한 GPU에 FP32를 요청한다. AUTO·CPU·NPU 장치에 위임하지 않는다. 라이선스와 제3자 고지는 `runtime/vendor-ep/intel/LICENSE`와 `runtime/vendor-ep/intel/third-party-programs.txt`에 있다.
- AMD는 `runtime/vendor-ep/amd`의 `amdgpu-ep.dll`과 `migraphx-backend.dll`을 사용한다. [AMDGPU 플러그인](https://github.com/onnxruntime/onnxruntime-ep-amdgpu/tree/b2782b98472dc1c01a68eefd4b61832146239eeb)을 빌드할 때 `USE_AMDGPU`와 `USE_MIGRAPHX`를 켜고 `USE_DML`과 `USE_HIP`를 끈다. MIGraphX가 쓰는 HIP 런타임과 HIP 추론 백엔드는 구분한다.
- AMD용 MIGraphX 2.18.0 코어는 7bb0654e 소스에서 MLSS를 끄고 빌드했다. 같은 버전의 rocMLIR·Triton 모듈과 HIPRTC·COMGR를 동봉한다. HIPRTC는 프로세스 내부에서 실행하며 별도 컴파일 실행 파일을 사용하지 않는다. amdhip64_7.dll은 Windows 시스템 폴더에 있는 AMD 그래픽 드라이버의 파일을 사용한다. 장치 식별자(LUID)와 HIP 번호를 대조하고 컴파일된 GPU 아키텍처만 허용한다. AMD 관련 고지와 소스 경로는 runtime/vendor-ep/amd/notices에 있다.
- AMD와 Intel 플러그인은 앱 폴더에서 직접 등록한다. AMD에는 `profile=migraphx`를 지정한다. 호환 GPU와 드라이버가 필요하다. AMD 외장 그래픽의 시험 대상은 Radeon RX 7000·9000 시리즈 일부이며 이번 MIGraphX 빌드에는 RX 6000 이하를 위한 GPU 코드가 없다.
- 선택한 하드웨어와 일치하는 GPU가 없거나 지정한 제공자를 열 수 없으면 중단하고 설정을 다시 선택하도록 안내한다. 모델 준비 중 실제 GPU 연산을 검사한다. 일부 보조 연산에는 CPU를 사용한다. 같은 이름의 GPU는 가능한 경우 Windows 장치 식별자(LUID)까지 대조한다.

## 준비

- [Python 3.14.11 내장판](https://www.python.org/ftp/python/3.14.11/python-3.14.11-embed-amd64.zip) SHA-256은 `52b9775fe08eb7344068fb2ea161482cd78fdccbbe921603271cd60aaaec5964`이다. 빈 runtime 디렉터리에 풀고 python314._pth에 python314.zip, 점 하나, Lib\site-packages, import site를 한 줄씩 둔다.
- CUDA용 PyTorch 구성은 [기본](runtime-314.lock) 또는 [Chatterbox 통합](runtime-314-chatterbox.lock) 파일을 사용한다. CPU용 PyTorch 구성은 [기본](runtime-314-cpu.lock) 또는 [Chatterbox 통합](runtime-314-chatterbox-cpu.lock) 파일을 사용한다. [자동 선택 설치기](online/automatic/README.md)는 장치에 맞는 구성 하나만 설치한다. 네 구성 모두 공식 DPDFNet과 ONNX Runtime 휠을 사용한다. 로컬에서 별도로 빌드한 Windows ML 의존 패키지는 사용하지 않는다.
- 첫 준비는 개발용 빌드 환경에서 한다. 이후 로컬 캐시로 설치하려면 같은 플랫폼용 휠과 빌드 의존성이 준비돼 있어야 한다. 모든 검사에 사용하는 임시 경로와 캐시를 별도 작업 폴더에 지정한다. 실행 중인 앱이나 기존 개발판의 폴더를 대상으로 쓰지 않는다.

## 네이티브 구성 요소

`$components`는 빌드용으로 보관한 `native-components.zip` 경로다. 앱이 실행 중에 다운로드하지 않는다.

- `onnxruntime.dll`, `onnxruntime_pybind11_state.pyd`, `onnxruntime_providers_shared.dll`은 공식 onnxruntime 휠에 포함돼 있다. 설치된 세 파일의 SHA-256과 크기를 잠금 목록 및 휠의 RECORD와 대조한다.
- `packaging/native-components.json`에는 AMD 72개와 Intel 15개 파일의 경로와 해시가 있다. ZIP 루트에 `amd/`와 `intel/`을 두고 고지문도 포함한다. AMD 소스를 다시 빌드하려면 보관된 MIGraphX 및 AMDGPU EP 소스와 패치, Windows 도구, SDK를 사용한다. 변경된 바이너리는 빌드 로그, 대상 아키텍처, 의존성, ABI, 교차 컴파일 결과와 고지를 대조한 뒤 식별자와 잠금 목록을 함께 갱신한다.
- `prepare`는 별도의 새 런타임에서 두 플러그인을 배치한다. uv가 만든 `bin/dpdfnet.exe`, `bin/onnxruntime_test.exe`와 두 패키지의 `uv_cache.json`은 빌드 경로를 가질 수 있어 RECORD와 해시 대조 후 해당 행과 함께 제외한다. 검증 실패 시 이전 상태로 되돌린다. 사용 중인 런타임은 읽기 전용 `verify`로 점검한다.

## 빌드 예시

PowerShell 변수 `$hostPython`, `$uv`, `$wheels`, `$stage`에 빌드용 Python 3.11 이상 실행 파일, uv 실행 파일, 준비한 휠 폴더와 새 runtime을 담은 격리 폴더를 지정한다. 아래 예시는 저장소 루트에서 실행한다. Chatterbox 통합판은 `$lock`만 바꾼다.

```powershell
$lock = 'packaging/runtime-314.lock'
$python = Join-Path $stage 'runtime\python.exe'
$site = Join-Path $stage 'runtime\Lib\site-packages'
& $uv pip install --python $python --target $site --link-mode copy --only-binary :all: --require-hashes --find-links $wheels -r $lock
if ($LASTEXITCODE) { throw 'Runtime installation failed' }
& $hostPython -I -B -X utf8 packaging/stage_native.py prepare --runtime "$stage\runtime" --bundle $components
if ($LASTEXITCODE) { throw 'Native staging failed' }
& $hostPython -I -B -X utf8 packaging/stage_native.py verify --runtime "$stage\runtime"
if ($LASTEXITCODE) { throw 'Native verification failed' }
& $uv pip check --python $python
if ($LASTEXITCODE) { throw 'Dependency check failed' }
& $python -I -B packaging/payload_manifest.py $stage --layout unified --check-only --lock $lock
if ($LASTEXITCODE) { throw 'Layout check failed' }
```

오프라인 검증에서는 빌드 전에 `$env:UV_OFFLINE='1'`을 설정하고 준비된 동일 캐시를 사용했다. 앱 내 다운로드 경로는 추가하지 않았다. 잠금 파일에는 버전과 해시만 있고 사용자 모델, 인증 정보, 개발 PC의 절대 경로는 없다. torch는 공급자 URL을 함께 지정한다. 환경 기록은 [environment-observed.txt](../environment-observed.txt)에서 확인할 수 있다.

## 엔진 검사

- `infer/lib/hubert.py`의 해시에 맞는 HuBERT 3종을 `assets/hubert/hubert_base`에 배치한다. 변환 전 Fairseq 파일은 비교용으로만 보관한다. 기존 등록 .pth와 .index는 CPU·CUDA에서 직접 읽는다.
- `tools/verify_onnx_export.py export tiny <새폴더>`와 별도 프로세스에서 `check tiny <같은폴더> --report <경로.json>`을 실행한다. 합성기 검사는 tiny 대신 synth를 사용하고 내보낼 때 `--model <허용된-v2.pth> --features <고정입력.npz> --winml`을 추가한다. 고정 입력 키는 phone, pitch, pitchf, sid이다. 16·48·96프레임의 기준 파형과 CPU 재로딩 결과를 비교한다. 제조사 GPU의 실제 배치는 별도 프로파일로 확인해야 한다.
- 합성기 단독 시험은 공유 잡음과 위상 입력을 사용한다. 전체 변환은 아래의 별도 개발용 명령으로 시험한다.
- 앱 모듈과 모델을 배치한 뒤 NVIDIA 빌드 PC에서 `& $python -I -B packaging/verify_dpdfnet_runtime.py --layout unified`를 실행한다. DPDFNet의 CPU 및 CUDA 출력, 실제 처리 장치, CPU RMVPE 추론과 HuBERT 자산을 검사한다.
- `stage_native.py verify`는 공용 브리지를 포함한 공식 휠의 네이티브 파일과 두 제조사의 플러그인 목록을 대조한다. 공유 라이브러리를 따로 빌드하거나 덮어쓰지 않는다.

## v2 F0 파일 합성기의 오프라인 캐시 시험

일반 CPU·CUDA 사용 흐름은 .pth와 .index를 직접 사용한다. 아래 명령은 개발자가 제조사별 GPU 제공자를 시험하는 경로다. 앱의 장치 등록이나 실시간 콜백에서 실행하지 않는다. 신뢰할 수 있는 원본 모델과 해당 사용자만 접근하는 로컬 캐시 디렉터리를 사용한다.

```powershell
& $python -I -B tools/prepare_onnx_cache.py $model $cache --device-id 0
```

- 어댑터 번호를 생략하면 CPU에서만 검증한다. 번호를 주면 해당 어댑터에서도 실행해 복사 외의 GPU 노드가 실제로 있었는지 프로파일을 확인한다. 두 경우 모두 내보내기 후 별도 프로세스에서 16·48·96프레임의 기준 출력과 대조한다. 예시의 0은 시험용 어댑터 번호다.
- 원본 SHA-256, 내보내기 코드, opset, 정밀도, 패키지 배포명·버전과 장치 번호로 캐시를 구분한다. 런타임이 변경되면 새 캐시를 준비한다. 재사용할 때마다 그래프 본체와 외부 가중치의 해시를 검사한다. 이 검사는 우발적인 손상을 감지한다. 신뢰하지 않는 캐시를 인증하는 수단으로 쓰지 않는다.
- 같은 키의 준비 요청은 직렬화한다. 검증을 마친 새 폴더를 가리키도록 current.json을 교체한다. 기존 세션이 읽고 있는 폴더는 지우지 않는다. --refresh 옵션으로 정상 캐시를 유지한 채 재생성을 시도할 수 있다. 이전 세대는 검증용 목록을 함께 보관한다.

- 이 명령은 파일용 합성기만 준비한다. 공통 인코더와 실시간 합성기 준비는 아래 엔진이 담당한다.

### ONNX 변환 캐시 관리

- AMD·Intel 변환 세션을 닫으면 사용량을 확인한다. 5 GiB를 넘으면 이전 세대를 먼저 정리하고, 이후 마지막 사용 시각이 오래된 그래프부터 정리한다. 하드링크로 공유하는 가중치는 한 번만 계산한다. CUDA와 CPU 변환은 이 캐시를 사용하지 않는다.
- 처리 장치 설정에서 현재 용량을 확인하거나 직접 정리할 수 있다. 직접 정리하면 용량과 관계없이 삭제 가능한 그래프를 정리한다. 두 방식 모두 최근에 사용한 공용 HuBERT 캐시 한 개를 유지한다. 다음 변환에서 필요한 그래프를 다시 만들 때 준비 시간이 늘어날 수 있다.
- 다른 프로세스를 포함해 그래프를 준비하거나 사용하는 동안 정리하지 않는다. 음성 모델 및 사용자 설정, 소유권과 무결성을 확인하지 못한 파일, 이전 버전에서 목록 없이 남긴 폴더와 중단된 작업의 임시 파일은 정리 대상에서 제외한다. 따라서 디스크상 전체 폴더 크기는 표시된 사용량보다 클 수 있다.


## AMD·Intel GPU 파일 변환과 모의 실시간 처리

아래 명령은 AMD 또는 Intel의 실제 장치 번호와 캐시 경로를 명시한다. 개발판은 장치 설정에 따라 GPU를 선택한다.

- `assets/rmvpe/rmvpe.pt`는 PyTorch 추론과 개인 음역 프로필 대조에 사용한다. `assets/rmvpe/rmvpe.onnx`는 AMD·Intel GPU용 ONNX 추론에서 사용한다.
- `WindowsML`과 `winml`은 기존 설정 및 호출부와 호환되는 내부 이름이다. 실제 장치는 ONNX Runtime에 앱이 직접 등록한 MIGraphX와 OpenVINO 플러그인으로 선택한다. 기본 제공자 목록만으로 가속 여부를 판단하지 않는다.

소스와 런타임, 모델 자산이 준비된 개발용 사본에서 실행한다. 아래 명령은 파일 모드 변환기의 WAV 출력을 시험한다. 기존 파일에 덮어쓰지 않는다. 피치와 장치 번호를 지정하고 Index 비율은 0과 1 사이의 값으로 준다. Index를 쓰지 않으면 두 Index 인자를 함께 생략한다. 출력 노이즈 제거는 별도 옵션이다.

```powershell
& $python -I -B tools/convert_winml_file.py $sourceAudio $model $newWave --cache $cache --device-id $adapter --pitch 14 --index $index --index-rate 0.25 --rms-mix 0.85 --input-denoise
```

- `WindowsML(cache_root, device_id)`를 명시해 `FileConversionEngine`과 `HeadlessRealtimeEngine`의 `windows_ml` 인자로 전달한다. CPU FP32 전처리와 Index 검색, HuBERT 특징 추출, RMVPE, 합성, 기존 후처리를 조합한다. 단계 표시는 `winml_progress` 콜백으로 받는다. 실시간에서는 CPU FP32 호스트로 초기화한 뒤 장치·세션 준비와 워밍업을 오디오 콜백 밖에서 마친다. 엔진을 사용한 후 `release()`를 호출한다.
- 어댑터를 찾을 수 없거나 초기화 중 장치가 바뀌면 준비를 중단한다. 요청한 제공자에 실패했을 때 전체 세션이 CPU로 바뀌는 것을 허용하지 않는다. 제공자가 일부 연산을 CPU로 배정하는 것은 정상이다. `device_id=None`은 명시적 CPU 진단용이다.
- HuBERT 캐시는 모델 간에 공유한다. 음성 모델의 파일 변환 캐시와 실시간 캐시를 분리한다. 실시간 블록 크기, 출력 길이, 포먼트에 따라 새 캐시가 필요할 수 있다. 사용자가 입력한 모델과 캐시는 신뢰 가능한 로컬 자료만 사용한다.
- AMD·Intel GPU의 장치 선택, 변환 품질과 속도, 재시작, 장시간 입출력을 별도 확인한다.

## 패키지 기동과 업데이트 전 검사

통합형의 빌드와 설치 엔진 컴파일은 같은 잠금 파일을 사용한다. 휠 다운로드와 설치 시에는 해시를 대조한다. 조립 이후에는 배포명과 버전, 중복이나 누락, 서로 다른 배포가 같은 모듈 경로를 차지하는지 검사한다. 파일별 무결성 확인에는 별도 배포 목록이 필요하다.

앱을 별도 경로에 준비한 뒤 새 사용자 설정과 작업 디렉터리를 사용한다. 실행기의 진단 보고서는 앱 폴더 밖에 쓴다. 아래 예시에서 `$stage`는 시험 앱, `$audit`는 비어 있는 결과 폴더다. `$manifest`와 `$previous`는 각각 새 버전과 이전 버전의 파일 목록이다. `$preserved`는 유지해야 할 설정과 모델의 상대 경로별 기존 SHA-256을 담은 JSON 파일이다. 첫 설치는 빈 객체를 쓴다.

```powershell
& $python -I -B packaging/verify_installed.py $stage $manifest "$audit/installed.json" $preserved --layout unified --previous-manifest $previous
if ($LASTEXITCODE) { throw 'Check installation inventory before running the app' }
$probe = (Resolve-Path packaging/verify_runtime_origin.py).Path
$proc = Start-Process -FilePath "$stage/BlackwhaleRVC.exe" -ArgumentList ('-B "' + $probe + '" --report "' + $audit + '/origins.json"') -WindowStyle Hidden -Wait -PassThru
if ($proc.ExitCode -or !(Test-Path "$audit/origins.json")) { throw 'Runtime origin check failed' }
```

- NVIDIA 장치에서는 진단 명령에 `--cuda`를 추가해 GPU 연산까지 확인한다. Windows 기본 경로만 둔 실행과 실제 사용자 PATH에서의 실행을 별도 결과 폴더로 비교한다.
- 기존 배포 목록과 일치하는 구형 파일, 변경된 파일, 목록에 없는 실행 파일은 분리해 보고한다. 검사 중 삭제는 하지 않는다. Inno가 설치 루트에 추가한 제거 실행기는 별도로 서명과 무결성을 확인한다. 설치 트리 내 임의의 개인 폴더 전체를 검사하는 도구는 아니다.
- `packaging/upgrade_clean_smoke.ps1`의 `-CheckInputsOnly`는 경로와 인자만 검사한다. 실제 시험은 기존 설치와 사용자 자료가 없는 폐기 가능한 Windows 계정에서만 진행한다. 이전·후속 버전의 신뢰한 Inno 설치 엔진과 각각의 목록, 화면 표시 버전, 새 실행 파일 버전, 검사용 Python, 배포 구성, 서로 다른 새 작업·기록 폴더가 필요하다. 실행 전 두 엔진의 출처와 서명을 확인한다.
- 시험은 앱이 쓰는 계정의 설정 경로에 임시 데이터를 만든다. 첫 설치와 업데이트 후 설치기가 기록한 위치와 데이터를 확인한다. 검사에 실패하면 자동 제거를 중단한다. 3.1.3에 단순히 새 파일을 덮으면 구형 환경이 남을 수 있다. 구버전의 보존·이관·복구와 중단 시험을 완료하기 전까지 일반 사용자 업데이트를 배포하지 않는다.

## 3.1.3에서 4.0으로 이전하는 시험 빌드

별도 설치 시험은 검증된 3.1.3 배포 목록과 통합판 스테이지를 사용한다. 일반 업데이트와 구분해 시험 계정에서만 실행한다. 설치용 프로젝트에 `source`와 `packaging`을 준비하고 새 통합형 실행기를 먼저 빌드한다. 다음 작업은 서명과 공개 배포를 하지 않는다.

```powershell
& .\packaging\build_launcher.ps1 -Target "$scratch\stage" -Layout unified
& .\packaging\compile_installer.ps1 -Layout unified -Scratch $scratch -EnableUpgradeTrial -PreviousManifest $previousManifest
```

- 실행 중인 앱을 닫은 상태에서 별도 시험 계정과 빈 작업 폴더를 사용한다. `upgrade_clean_smoke.ps1`의 `-EnableUpgradeTrial`로 만든 시험 폴더만 이전 대상으로 허용한다. `-CheckInputsOnly`로는 설치·이전·복구를 검증할 수 없다.
- 설치 전 두 배포 목록의 경로, 기존 파일, 설정과 남은 공간을 확인한다. 앱 폴더 옆의 `.upgrade-4.0` 폴더에 이전 파일, 보존 설정 사본과 진행 기록이 남는다. 실행기는 미완료 상태에서 앱 시작을 차단한다. 이전 버전과 복구 자료는 완료 후에도 자동 삭제하지 않는다.
- 설치 완료 전 취소 시에는 구버전 복구를 시도한다. 잘린 파일이나 사용자 변경이 발견되면 자동 덮어쓰기를 중단한다. 원래 시험 인자와 `-RecoverUpgradeTrial`로 등록 상태와 파일을 대조한다. 이미 4.0으로 등록된 경우 파일 검증과 완료 기록 재시도만 수행한다. Windows 등록과 제거기까지 포함한 검증을 마치기 전에는 일반 업데이트를 배포하지 않는다.

## 개발판 장치 선택과 공용 라이브러리 정리

개발판의 처리 장치 설정에서 AMD MIGraphX / Intel OpenVINO를 선택하고 어댑터를 확인한 뒤 재시작한다. 장치를 지정하지 않은 자동 선택은 NVIDIA CUDA를 우선한다. NVIDIA가 없고 AMD·Intel GPU가 있으면 제조사에 맞는 ONNX 실행기를 사용한다. GPU가 없으면 CPU를 선택한다. 명시한 장치를 사용할 수 없으면 CPU 전환 여부를 묻는다. 사용자의 모델과 피치 설정은 그대로 둔다. v2 F0 모델과 RMVPE를 사용하는 경우에만 변환할 수 있다. 첫 준비에는 HuBERT와 합성기 내보내기, 별도 프로세스의 CPU·GPU 검증이 포함된다. 그래프는 개발 프로필의 캐시 아래 winml에 저장한다. 개발 실행기는 시작할 때 현재 폴더를 앱 루트로 되돌리므로 작업 프로세스에는 검증용 폴더의 절대 경로를 전달한다.

### 런타임 정리 재현

다음 예시는 실행 중인 앱과 분리한 시험용 복사본에 사용한다. 외부 Python 3.14로 실행하고 백업과 기록은 런타임 바깥에 보존한다. setuptools 80.10.2와 공용 packaging 26.4, platformdirs 4.15.1의 원본 파일 목록이 일치할 때만 변환한다. 설치 목록을 생성하기 전에 적용한다.

```powershell
& $hostPython -I -B packaging/unify_vendored.py plan $stage
& $hostPython -I -B packaging/unify_vendored.py apply $stage --backup $backup
& $hostPython -I -B packaging/unify_vendored.py verify $stage
& $hostPython -I -B packaging/deduplicate_runtime.py apply --runtime "$stage\runtime" --journal $journal
& $hostPython -I -B packaging/deduplicate_runtime.py verify --runtime "$stage\runtime" --journal $journal
```

Chatterbox를 포함한 CPU·CUDA 구성은 위의 공용 모듈 정리가 끝난 다음 선택적으로 한 번 더 정리할 수 있다. importlib_metadata 10.2.0, zipp 4.1.2와 Python 3.14에 필요한 lazy_importer 0.1.0을 검사한다. 설치된 공용 버전을 사용하고 setuptools의 8.7.1, 3.23.0 예비 사본만 제거한다. 두 고지문은 보존한다. 두 번째 백업 경로는 첫 단계와 달라야 한다. 최종 검사는 --speech를 포함한다. 복구할 때도 두 번째 단계부터 --speech를 사용해 역순으로 복원한다.

```powershell
& $hostPython -I -B packaging/unify_vendored.py plan $stage --speech
& $hostPython -I -B packaging/unify_vendored.py apply $stage --speech --backup $speechBackup
& $hostPython -I -B packaging/unify_vendored.py verify $stage --speech
```

- setuptools의 예비 모듈과 메타데이터를 제거한다. 저작권 고지와 라이선스 4개를 유지하고 RECORD를 갱신한다. PyTorch가 내부 모듈을 직접 참조하는 packaging 23.2 일부는 유지한다.
- msvcp140의 동일 바이트 5개와 PyTorch 타입 선언 2개를 각각 하나의 파일로 공유한다. 설치 후 실제 디스크 사용량을 줄이는 방식이다. 일반 설치기로 압축하고 해제하면 하드링크 관계가 사라질 수 있다. 배포판의 자동 설치 단계에는 연결하지 않았다.
- 하드링크된 파일을 직접 수정하기 전에 프로그램을 닫고 같은 런타임과 기록으로 deduplicate_runtime.py restore를 실행한다. 백업한 복사본의 setuptools 원복은 같은 스테이지와 백업으로 unify_vendored.py restore를 실행한다. 패키지가 바뀌면 기존 해시를 무조건 교체하지 않고 새 의존성, 파일 목록, 실제 모듈 로드, 복구, 변환을 다시 검사한다.
- VC++ 버전이 다른 파일, OpenBLAS의 서로 다른 함수 이름과 정수 인터페이스는 서로 교체하지 않는다. 이 정리는 기존 빌드의 API와 장치별 변환 결과를 유지하는 범위에 한정한다.

## Chatterbox 오프라인 합성과 4.0 업데이트

- 지원하는 등록 버전은 1.1.0, 1.1.1, 1.1.2, 2.0.0(11월 4일 최종 빌드), 3.0.0, 3.0.1, 3.1.1, 3.1.2, 3.1.3이다. 실행기 버전, 경로 및 설치 범위가 일치하면 업데이트로 전환한다. 등록이 없으면 새 설치로 시작한다. 중복 등록이나 알 수 없는 버전, 파일 충돌이 있으면 자동 덮어쓰기를 중단한다. 사용자 설정과 개인 음성 모델은 보존한다.
- 빌드 시 원본 3.1.3 배포 목록을 `-PreviousManifest`로 제공한다. [버전별 차이](legacy-releases.json)를 적용한 후 해시를 확인한다. [온라인 설치기](SETUP-WIZARD.md)는 설치 데이터를 내려받아 검증한다. 함께 제공된 분할 자료가 모두 있으면 로컬 파일을 사용한다. 오프라인 ZIP은 압축을 모두 풀고 실행한다. Python은 설치 데이터에 포함된다. 기존 프로그램은 트레이에서 완전히 종료한다. 업데이트 시 VB-CABLE 설정과 언어 선택은 유지한다.
- 잠금 파일에 맞는 Chatterbox offline3와 S3Tokenizer inference2 휠은 [빌드 방법](speech-refresh/README.md)을 참고한다.
- 일반 설치 엔진은 새 파일을 확인하고 설치 등록과 완료 기록을 대조한 뒤 이전 배포 목록과 일치하는 구형 파일과 이전 모듈에 대응하는 3.9 바이트코드를 정리한다. 개인 자료와 출처 불명 파일은 건드리지 않는다. 설정 복구용 사본과 작업 기록은 별도 폴더에 남긴다. 정리 경고가 뜨면 복구 폴더를 유지하고 설치 로그를 확인한다. 설치가 중단됐을 때는 먼저 등록과 파일 상태를 확인한다.
- `runtime-314-chatterbox.lock`은 공용 92개와 추가 16개를 포함한다. 다국어 모델은 `assets/chatterbox`에 둔다. [원본 목록](chatterbox-weights.json)의 모델과 중국어 분절기 파일이 모두 있어야 한다. 실제 파일 목록을 만드는 단계에서 SHA-256을 검사한다. 모델에 사용되는 별도 프로세스는 같은 `runtime/python.exe`를 사용한다. Chatterbox 0.1.7 기반 로컬 패키지는 의존성 선언을 조정했고 중국어 토큰화에 번들 사전 두 종류를 사용한다. 일본어 한자 독음은 사용자 발음 사전을 먼저 적용한 뒤 SudachiPy 0.7.0과 SudachiDict Core 20261015로 처리한다. 사전은 런타임에 동봉하며 온라인 설치가 필요 없다. [일본어 파일 목록](chatterbox-japanese.json)으로 네이티브 모듈과 사전의 해시를 검사한다. 생성 모델과 워터마크는 유지한다.
- 설치된 앱의 텍스트 모드에는 Chatterbox만 표시한다. 개발판은 기존 외부 엔진 설정도 지원한다. Chatterbox가 없는 기존 개발판은 이전 외부 런타임 경로를 유지한다. 메인 앱의 CPU 또는 AMD·Intel GPU 선택은 합성 CPU로, 명시한 CUDA 선택은 동일 어댑터로 전달한다.

아래는 검증을 마친 스테이지에서 로컬 시험용 ZIP을 만드는 명령이다. `$scratch`는 새 `stage` 폴더의 상위 경로이며 `$previous`는 승인된 3.1.3 파일 목록이다.

```powershell
& .\packaging\compile_installer.ps1 -Layout unified -Scratch $scratch -PreviousManifest $previous -UnsignedLocal -SingleSlice
```

`local-setup`에 생성되는 ZIP은 한 번에 내려받아 모두 압축 해제한다. EXE 옆에 이름이 일치하는 BIN 파일이 있어야 한다. 마법사는 데이터 파일과 내장 설치 엔진의 무결성을 확인한다. 서명과 실제 Windows 설치·제거 시험, 배포 권리 확인은 로컬 빌드와 별도다.

## 배포용 미디어 및 런타임 준비

- FFmpeg 8.0.1과 PyAV 17.0.1의 Windows용 변경본을 사용한다. 네 잠금 파일의 PyAV 휠은 일반 PyPI 배포본과 다르다. 휠을 직접 복원해 해시가 바뀐 경우 원본·변경점·링크 대상과 변환 시험을 먼저 확인하고 잠금 파일과 검증 목록을 함께 갱신한다.
- [FFmpeg 구성](ffmpeg/build.sh)과 [호환성 변경](ffmpeg/patch_svt.py), [휠 생성 도구](pyav/build.py)를 참고한다. FFmpeg LGPL/GPL 전문과 의존성별 고지를 유지한다. 해당 릴리스에 맞는 바이너리의 대응 소스·수정 파일·빌드 입력을 배포자가 별도로 함께 제공한다.
- Qt와 CUDA는 잠긴 원본 휠을 설치한 뒤 빌드 사본에서만 아래 절차를 거친다. 전체 출력 경로는 절대 경로로, 백업 위치는 런타임과 같은 볼륨의 설치 대상 밖 새 폴더로 지정한다. Qt 도구·QML 및 사용하지 않는 두 NVIDIA DLL은 배포하지 않는다. NVIDIA용 파일의 재배포 범위는 별도로 확인한다.

```powershell
& $hostPython -I -B packaging/prepare_qt_runtime.py --runtime "$stage\runtime" --apply --backup "$scratch\qt-original"
& $hostPython -I -B packaging/trim_cuda_runtime.py $stage --apply --backup "$scratch\cuda-original"
```

고지가 들어 있는 licenses 폴더와 COPYRIGHT-NOTICE.txt를 스테이지에 반영한 뒤 아래 검사를 실행한다. 이 검사는 설치 엔진을 만들기 전에도 실행된다. 검사는 배포 준비 단계에서만 수행하며 사용자 실행 시 교체 라이브러리를 차단하지 않는다.

```powershell
& $hostPython -I -B packaging/verify_reviewed_runtime.py $stage
```

### 음성 런타임의 버전 고정

S3Tokenizer inference2는 긴 구간의 결과를 합치는 함수만 독립 구현으로 교체한다. Chatterbox offline3는 이 버전의 의존성을 고정한다. Chatterbox의 일본어 처리, 모델 및 추론 코드는 유지한다. 개발용 기존 offline2, inference 휠과 기존 licenses/chatterbox/sources.json을 packaging/speech-refresh/inputs에 따로 준비하고 Python 3.11 이상으로 packaging/speech-refresh/build.py와 새 출력 경로를 지정한다. 해시 검증된 원본만 사용한다. 두 새 휠 및 sources.json을 함께 적용한다. 로컬 입력은 공개 저장소에 추가하지 않는다.
