# Windows 설치기 소스 검토 안내

온라인 설치와 구버전 감지 절차는 [설치기 구조](SETUP-WIZARD.md)에 정리했습니다. 공개 저장소에는 소스와 검증 규칙이 들어 있습니다. 서명된 설치 파일을 만들려면 별도 빌드 작업 폴더가 필요합니다.

## 코드 위치

- [자동 구성 선택](online/automatic/README.md)에서 CPU용과 CUDA용 온라인 설치기를 하나로 묶는 과정과 설치 시 장치 판별 방식을 확인할 수 있습니다.
- 사용자 화면과 관리자 작업은 [SetupWizard.cs](SetupWizard.cs), [SetupAdmin.cs](SetupAdmin.cs)를 참고하세요.
- [OnlineSetup.cs](OnlineSetup.cs)와 [online/](online/)에서 설치 파일 목록, 이어받기, 검증, 관리자 전달을 처리합니다.
- [installer.iss](installer.iss)는 설치 엔진이며 [UninstallWizard.cs](UninstallWizard.cs)는 제거 화면입니다.
- [build_upgrade_inputs.py](build_upgrade_inputs.py)와 [legacy-releases.json](legacy-releases.json)은 지원 버전별 파일 목록을 복원합니다. [upgrade_migration.py](upgrade_migration.py)가 설치 중 보존 및 정리를 처리합니다.

## 빌드 작업 폴더

[build_package.ps1](../build_package.ps1)의 입력 검사를 먼저 확인하세요. 앱 소스는 배포 작업 폴더의 `source/`에 준비합니다. 같은 수준에 `packaging/`, `records/`, `vendor/`, `release/`와 빌드용 스크립트를 둡니다. 별도의 임시 작업 폴더에 스테이지와 드라이버를 준비합니다.

[통합 런타임](runtime-314.md), 추론 모델, 브랜드 리소스, 서명 도구, 원본 3.1.3 배포 목록, 승인 및 시험 기록은 별도로 준비하세요. Inno Setup 컴파일러는 환경 변수 `INNO_ISCC` 또는 PATH에서 찾습니다. 서명 키, 개인 설정, 앱 데이터는 저장소에 올리지 마세요.
