# 온라인 설치기의 자동 구성 선택

Windows x64용 Blackwhale RVCv2 Client 4.0에 사용한다. 사용자는 설치 프로그램 한 개를 실행한다. 현재 연결된 NVIDIA 디스플레이 장치가 확인되면 CUDA용 PyTorch가 포함된 구성만 받고, 그 외에는 CPU용 PyTorch와 기존 AMD·Intel 가속 구성만 받는다. 두 구성에서 사용 가능한 기능은 해당 하드웨어와 드라이버에 따라 달라진다. 설치 후 앱에는 다운로드 기능을 추가하지 않는다.

## 장치와 신뢰 경계

- [SetupDiGetClassDevsW](https://learn.microsoft.com/en-us/windows/win32/api/setupapi/nf-setupapi-setupdigetclassdevsw)와 DIGCF_PRESENT로 [디스플레이 장치 클래스](https://learn.microsoft.com/en-us/windows-hardware/drivers/install/system-defined-device-setup-classes-available-to-vendors)를 열거한다. [장치 인스턴스 ID](https://learn.microsoft.com/en-us/windows/win32/api/setupapi/nf-setupapi-setupdigetdeviceinstanceidw)에서 PCI 공급사 10DE가 확인되는 경우만 CUDA를 선택한다. 장치 이름, 오디오 장치, 구성 파일, 명령줄 및 환경 변수로 강제 선택할 수 없다.
- 디스플레이 장치가 인식되지 않거나 GPU 조회에 실패하면 CPU 구성으로 진행한다. 외장 GPU를 분리했거나 드라이버 문제로 장치가 표시되지 않으면 이 동작이 발생할 수 있다. GPU 존재 여부는 특정 CUDA 기능이 작동한다는 보장을 주지 않는다. 설치 전에 NVIDIA 장치가 사라지면 다운로드 준비를 중단한다.
- 일반 사용자와 관리자 작업 프로세스는 같은 서명 파일에서 실행된다. 두 프로세스에서 결정한 설치 데이터 해시가 다르면 기존 인증 절차에서 중단한다. 로컬 디렉터리에 관리자용 실행 파일을 추가로 풀지 않는다. 설치 데이터만 기존 엔진의 검증 절차를 따라 처리한다. 기기 ID를 기록하거나 전송하지 않는다.
- 두 원본 온라인 설치 프로그램을 실행하지 않고 내부 카탈로그, 라이선스, 용량, 엔진과 SHA-256을 읽는다. 서명된 입력의 엔진을 기존 추출기에서 그대로 읽도록 전체 입력 이미지를 데이터 리소스로 포함한다. 수 GB의 모델과 런타임은 두 입력 모두 별도 분할 데이터에 있어야 한다.
- 기존 설치 검색과 버전별 업그레이드 대상, 사용자 범위, 취소·복구, 설치 경로, 네트워크 및 권한 처리는 기존 설치 프로그램의 코드를 그대로 사용한다. 같은 4.0이 설치된 상태에서는 기존 정책대로 재설치를 차단한다. GPU를 바꾸어도 기존 설치 구성은 자동으로 바뀌지 않는다.

## 빌드 전 파일 대조

CPU와 CUDA 작업 폴더를 분리한다. 같은 폴더에서 차례로 빌드하면 두 번째 구성의 파일 목록과 검사 기록이 첫 번째 파일을 덮어쓴다.

- 각 작업 폴더의 `records/release-source-approved.json`에는 검토가 끝난 파일별 상대 경로 `path`와 SHA-256 값 `sha256`을 JSON 배열로 기록한다. 배포용 `.env`와 `LICENSE`를 포함하고, `configs`, `i18n`, `infer`, `rvc_ui_layout_prototype`, `licenses`, `tools` 아래 실제 설치 대상만 넣는다. 개발용 환경 설정은 제외한다.
- 서명 빌드 전에 각 항목을 `source/`와 스테이지 양쪽에서 대조한다. 최종 확인에서는 설치 데이터 목록도 대조한다. 목록이 비거나, 항목이 중복되거나, 설치 대상에 검토하지 않은 파일이 있으면 중단한다. 이전 작업 폴더에 남은 파일은 검토한 뒤 새 스테이지를 준비한다.
- 두 구성에 사용할 앱 소스 압축 파일에는 실행기, 설치·제거 화면, 다운로드 처리 및 이관 스크립트의 동일한 빌드 입력을 담는다. `packaging/source_delivery.py`에서 두 설치 데이터 목록과 대응 소스를 대조한다. 로컬 테스트 결과는 최종 서명 및 설치 엔진 시험과 구분한다.

## 빌드 절차

1. 같은 커밋에서 기존 패키지 빌드를 CPU와 CUDA용 작업 공간으로 나누어 실행한다. 각 결과의 서명된 온라인 설치 프로그램, 같은 빌드의 payload-manifest.json, GitHub Release용 assets 디렉터리를 각각 보관한다. 각 설치기에 해당 목록의 SHA-256과 업그레이드 모드가 포함되어야 한다. 이 기능이 추가되기 전의 설치 프로그램은 사용할 수 없다.
2. 각 스테이지에서 별도로 모델 및 고지 파일, 런타임, 배포 조건, 대응 소스, 빌드 기록을 확인한다. 파일 목록을 입력 설치기에 직접 연결하지만 Inno 데이터 압축을 다시 풀어 검사하는 도구는 별도로 실행한다.
3. Windows PowerShell 또는 PowerShell 7, Python 3.11 이상, x64 .NET Framework 컴파일러 및 기존 릴리스 서명 환경을 사용한다. 다음 명령의 변수에 절대 경로를 지정한다. 작업 공간은 쓰기 가능한 비공개 로컬 디렉터리여야 하며 경로에 쉼표가 없어야 한다. 출력은 기존에 없는 파일이어야 한다.

```powershell
$inputs = @{
    CpuWrapper  = $cpuSetup
    CpuManifest = $cpuManifest
    CpuAssets   = $cpuAssets
    CudaWrapper = $cudaSetup
    CudaManifest = $cudaManifest
    CudaAssets = $cudaAssets
    Scratch = $scratch
    Output = $finalSetup
    Python = $python
}
& .\packaging\online\automatic\build_auto_setup.ps1 @inputs
```

4. 일반 빌드는 두 입력 및 최종 파일에 같은 유효한 서명 인증서를 요구한다. 진단용 -UnsignedLocal 스위치는 작업 폴더 내부의 로컬 검증에만 쓴다. pair.json에 두 설치 프로그램, 압축 데이터, 설치 목록의 SHA-256과 원본 태그가 기록된다. 자동 빌드 시 생성된 임시 소스나 입력 프로그램은 공개 배포 목록에 넣지 않는다.
5. 사용자에게는 최종 서명된 설치 프로그램 하나를 제공한다. 각 카탈로그의 고정 GitHub Release 주소에 해당 분할 자료를 모두 게시해야 한다. 해시 기반 파일명이라 같은 릴리스에 함께 올릴 수 있다. 경로가 다른 태그를 쓴다면 각 카탈로그의 태그에 올린다. 라이선스와 소스 자료 제공 의무도 함께 확인한다. 이 도구는 외부에 게시하지 않는다.
6. 오프라인 제공이 필요하면 대상 기기에 맞는 한 구성의 분할 자료만 설치기 옆 assets 폴더에 둔다. 일치하는 로컬 자료가 없으면 기존 온라인 설치기가 다운로드를 시도한다. NVIDIA가 없는 시스템에서 CUDA 자료를 제공하는 형태의 오프라인 묶음을 만들지 않는다.

## 자동 검사

```powershell
& $python -I -B .\packaging\online\automatic\check.py $scratch
```

기존 UI·업데이트 및 관리자 코드를 라이브러리로 컴파일해 실제 장치 감지, 두 구성의 모의 장치 선택, 카탈로그, 크기, 데이터와 해시 검증, 가상 엔진과 비실행 조각 추출, 잘못된 입력 거부를 시험한다. 실제 설치기 빌드, 서명, 업로드, 네트워크, 권한 상승 및 설치·업데이트 절차를 실행하지 않는다. 자동 선택 결합 지점에서 원본 코드가 달라지면 빌드가 중단되므로 변경한 위치와 테스트를 같이 검토한다.

## 완성된 자동 설치기 검사

관리자 권한이나 네트워크 없이 빌드 결과를 대조하려면 신뢰할 수 있는 빌드 기록의 최종 EXE 해시와 pair.json, 두 payload-manifest.json을 준비한다. 두 카탈로그의 모든 .part 파일을 검사 전용 폴더 하나에 둔다. 두 구성의 태그가 다를 수 있으며, 각 구성의 조각은 해당 기록의 같은 태그를 사용해야 한다.

```powershell
$verify = @{
    Installer = $finalSetup
    ExpectedSha256 = $approvedHash
    PairRecord = $pairRecord
    CpuManifest = $cpuManifest
    CudaManifest = $cudaManifest
    Assets = $allParts
    Scratch = $scratch
    Python = $python
}
& .\packaging\verify_updated_release.ps1 @verify -ArtifactsOnly
```

이 명령은 설치기의 코드를 실행하지 않는다. 임시 폴더에서 .NET Framework로 메타데이터 판독기만 컴파일한다. 외부 실행 파일과 그 안의 두 구성, 설치 엔진, 전송 조각, 조합한 데이터의 크기와 해시, 드라이버 및 고지문을 대조한다. 압축한 설치 데이터의 내부 파일을 직접 풀지는 않는다. 결과의 release_verified 값은 false다.

정식 검사는 두 설치 준비 폴더를 지정한다. 서명된 최종 파일과 대응 소스 모음, 각 구성의 매니페스트 옆에 기존 회귀·설정 보존·호스트·UI·엔진·추출 시험과 승인 목록 기록이 필요하다. 준비 폴더와 매니페스트의 모든 파일을 대조한다. 기존 단일 내장형 검사도 매개변수를 생략하면 사용할 수 있다. 설치·삭제 및 권한 상승 시험은 별도다.

회귀 시험은 `tools/run_isolated_tests.py`가 남긴 전체 실행 기록을 사용한다. `pattern`은 `test*.py`여야 하며 건너뛴 검사 수를 제외한 실행 건수에 기존 하한을 적용한다. 실패한 검사나 일부 파일만 지정한 실행 기록은 사용할 수 없다.

```powershell
& .\packaging\verify_updated_release.ps1 @verify -CpuStage $cpuStage -CudaStage $cudaStage
```

## Release inputs

Keep both single-variant wrappers private. Only distribute the signed automatic setup with the reviewed parts, notices and source attachments. Place the six corresponding source archives and their SHA256SUMS file next to the intended output before signing. Use the matching release project and run the offline source checker before publication. Publish the corresponding materials on the same release page, at no additional charge.

The reviewed Windows PortAudio build without ASIO® remains supported. The GPLv3 build using ASIO SDK 2.3.5 requires the matching `licenses/audio/PortAudio-ASIO-GPL.txt` and the complete `portaudio/` source set inside `Blackwhale-RVC-4.0-Audio-sources.zip`. The automatic installer build checks both payload manifests and verifies each PortAudio source against the pinned index. This build needs no confirmation switch.

`-AsioRedistributionConfirmed` applies only to the legacy ASIO build. Confirm the distributor’s rights and the requirements for that exact build before using the switch. It cannot override an unknown DLL, a missing GPLv3 notice or a source mismatch.

ASIO is a registered trademark of Steinberg Media Technologies GmbH.
