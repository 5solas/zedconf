# clangd-gen — Zed에서 C 코드 IntelliSense (TASKING 임베디드 지원)

Zed 에디터에서 VS Code IntelliSense처럼 C 코드의 정의 이동(F12), 참조 찾기, 자동완성, 진단을
쓰기 위한 도구입니다. Zed는 C 언어 서버로 **clangd**를 쓰는데, clangd가 프로젝트를 이해하려면
"파일마다 어떤 옵션으로 컴파일되는지"(compile database)가 필요합니다. `clangd-gen`이 그것을 만들어 줍니다.

- **프로젝트 폴더를 전혀 건드리지 않습니다.** 생성물은 모두 `%LOCALAPPDATA%\Zed\clangd-gen\`에
  저장되고, clangd 전역 설정에 "이 폴더는 저 DB를 써라"는 블록만 추가됩니다. clangd 인덱스 캐시도 그쪽에 생깁니다.
- **TASKING 컴파일러(TriCore/AURIX)** 프로젝트를 이해합니다. `cctc` 빌드 명령을 clang 옵션으로 바꾸고,
  `__interrupt()`, `__far`, `__mfcr()` 같은 TASKING 전용 문법은 호환 헤더로 clangd에 알려 줍니다.
- **구현이 두 가지**입니다. Rust(`rust/`, 병렬 처리·단일 exe)와 Python(`python/`, **uv로 실행**: `uv run --script`, 표준 라이브러리만 사용).
  둘은 바이트 단위로 같은 결과를 냅니다(테스트로 확인).

> 처음 보는 사람/에이전트는 [AGENTS.md](AGENTS.md)부터 읽으세요. 설계는 [docs/design.md](docs/design.md),
> TASKING 세부 사항은 [docs/tasking.md](docs/tasking.md), 조사 배경은 [docs/background.md](docs/background.md).

## 동작 방식 요약

```
Zed에서 단축키 (task)
  └─ clangd-gen <프로젝트 루트>
       1. 빌드 정보 찾기:  --log 빌드로그 → SConstruct 'scons -n' (훅 사용) → TASKING makefile 'amk -a -n'
                           → CMake → 폴더 스캔
       2. %LOCALAPPDATA%\Zed\clangd-gen\projects\<이름>-<해시>\compile_commands.json  (+ flags-*.rsp)
       3. %LOCALAPPDATA%\clangd\config.yaml 에 관리 블록 추가:
            If: PathMatch '<루트>/.*'  →  CompilationDatabase: <위 폴더>
            (TASKING이면 Add: --target=i686..., -include tasking_clangd.h, -idirafter <ctc>/include ...)
clangd(Zed가 실행) → 전역 config.yaml을 읽고 외부 DB 사용 → 인덱스는 <위 폴더>\.cache\
```

## 설치 (Windows)

필요한 것: Zed, clangd(Zed가 자동 설치하거나 PATH의 LLVM). Python 버전을 쓰려면 [uv](https://docs.astral.sh/uv/)도 필요합니다.

### 릴리스에서 설치 (권장, 빌드 필요 없음)

1. [Releases](https://github.com/5solas/zedconf/releases)에서 `clangd-gen-v<버전>-windows-x64.zip`과 `SHA256SUMS.txt`를 받습니다.
   사내망 PC라면 다른 PC에서 받아 옮겨도 됩니다(exe는 Windows 기본 DLL만 씀).
2. (선택) 무결성 확인: `Get-FileHash .\clangd-gen-v<버전>-windows-x64.zip -Algorithm SHA256`의 값이 `SHA256SUMS.txt`와 같은지 봅니다.
3. 압축을 풀고 그 폴더에서 실행합니다. 인터넷에서 받은 스크립트는 실행이 막힐 수 있어서 `-ExecutionPolicy Bypass`를 붙입니다.
   ```powershell
   powershell -NoProfile -ExecutionPolicy Bypass -File .\install.ps1
   ```
   `%LOCALAPPDATA%\Zed\clangd-gen\bin\`에 exe, Python 스크립트, 호환 헤더, SCons 훅을 복사하고 붙여 넣을 Zed task를 출력합니다.
   Windows PowerShell 5.1과 PowerShell 7 모두에서 동작합니다.
4. 아래 "소스에서 설치"의 3~5단계(Zed task, 단축키, 선택 설정)를 따릅니다.
5. 설치된 버전 확인: `%LOCALAPPDATA%\Zed\clangd-gen\bin\clangd-gen.exe --version`.

### 소스에서 설치

1. **Rust 버전 빌드** (이 PC는 Visual Studio가 없어 MSVC 툴체인으로는 링크가 안 됩니다. GNU 툴체인 사용):
   ```powershell
   cd rust
   cargo +stable-x86_64-pc-windows-gnu build --release
   ```
   결과물 `rust\target\release\clangd-gen.exe`는 Windows 기본 DLL만 씁니다(MinGW DLL 불필요, 정적 링크).
   Visual Studio Build Tools가 있는 PC라면 그냥 `cargo build --release`.
2. **복사**: `./install.ps1` → `%LOCALAPPDATA%\Zed\clangd-gen\bin\`에 exe, Python 스크립트, 호환 헤더, SCons 훅을 복사하고
   붙여 넣을 Zed task 설정을 출력합니다(설정 파일을 직접 고치지는 않습니다).
3. **Zed task 등록**: 명령 팔레트 `zed: open tasks` → 출력된 블록(또는 [config/zed/tasks.json](config/zed/tasks.json))을 추가.
4. **단축키(선택)**: `zed: open keymap file` → [config/zed/keymap.json](config/zed/keymap.json) 내용 추가.
5. **PC용 C 코드도 편집한다면(선택)**: [config/clangd/config.yaml](config/clangd/config.yaml)의 내용을
   `%LOCALAPPDATA%\clangd\config.yaml` 맨 위에 넣습니다. MinGW 헤더(`stdio.h`)를 찾게 해 줍니다.

## 사용

- C 프로젝트 폴더를 Zed로 열고, 파일 하나를 연 상태에서 단축키(예: `Ctrl+Alt+C`) 또는
  `task: spawn` → `clangd-gen: set up this project`.
- 처음 한 번은 명령 팔레트에서 `editor: restart language server`를 실행하면 바로 반영됩니다.
- 빌드 구성이 바뀌면(파일/폴더 추가, include 경로 변경) 다시 실행하세요. 바뀐 것이 없으면 아무 파일도 다시 쓰지 않습니다.

### Python 버전은 uv로 실행

`python/clangd_gen.py`는 PEP 723 인라인 메타데이터(`requires-python = ">=3.8"`, 의존성 없음)를 가진 uv 스크립트입니다.

- `uv run --script <경로>/clangd_gen.py <루트>`: uv가 조건에 맞는 Python을 찾아(없으면 내려받아) 바로 실행합니다.
  의존성이 없어서 가상 환경을 따로 만들지 않습니다.
- **프로젝트 폴더에 `.venv`나 `uv.lock`을 만들지 않습니다.** `--script` 실행은 현재 폴더의 프로젝트를 찾지 않습니다.
  테스트가 프로젝트 폴더를 작업 폴더로 두고 실행해서 이를 확인합니다.
- Zed task는 `"command": "uv", "args": ["run", "-q", "--script", ".../clangd_gen.py", "$ZED_WORKTREE_ROOT"]` 형태입니다
  ([config/zed/tasks.json](config/zed/tasks.json), `install.ps1` 출력). exe를 빌드하지 않았으면 `install.ps1`이 이 형태를 기본으로 출력합니다.
- `python clangd_gen.py ...`(3.8 이상)로 직접 실행해도 동작은 같습니다.

명령줄:

```text
clangd-gen [ROOT] [--log BUILD_LOG] [--ctc TASKING_CTC_DIR] [--std STD]
           [--scons SCONS_COMMAND] [--scons-args ARGS]
clangd-gen [ROOT] --remove      # 이 프로젝트의 블록과 데이터 폴더 삭제
clangd-gen --list               # 관리 중인 프로젝트 목록
clangd-gen --version            # 버전 (두 구현이 같은 값)
uv run --script python/clangd_gen.py ...   # Python 버전, 인자 동일 (uv가 Python 3.8 이상을 골라 실행)
```

| 상황 | 하는 일 |
|---|---|
| `--log build.log` | 로그 속 `cctc`/`ctc` 명령줄을 변환 (`cctc -v` 출력, IDE 빌드 콘솔 복사본 등) |
| 루트에 `SConstruct` 있음 | `scons -n -Q --site-dir=<훅>`으로 실제 빌드 없이 모든 컴파일 명령을 받아 변환 (아래 "SCons 프로젝트") |
| TASKING makefile 있음 (`cctc`를 언급하는 `makefile`) | `amk -a -n` (없으면 `make -B -n`)으로 실제 빌드 없이 명령만 받아 변환 |
| `CMakeLists.txt` (TASKING 아님) | 외부 폴더에 CMake configure, 그 `compile_commands.json` 사용 |
| 그 외 | 폴더 스캔: 모든 `.c`, `.h`가 있는 폴더와 그 상위 폴더를 `-I`로 |

TASKING 판단: TASKING makefile, 루트 또는 한 단계 아래의 `*.lsl`, 또는 `.cproject`에 "tasking" 문자열.
TASKING 설치 폴더(`ctc\include`)는 빌드 명령의 도구 경로 → `TASKING_CTC` 환경 변수 →
`C:\Program Files*\TASKING\*\ctc` 순으로 찾고, 못 찾으면 `--ctc`로 지정합니다.

## SCons 프로젝트 (Python 2.x SCons 포함)

빌드 시스템이 SCons이고 바꿀 수 없어도 됩니다. 프로젝트의 SConstruct는 그대로 두고, **회사에서 쓰는 그 scons를**
dry run(`-n`)으로 실행해 컴파일 명령을 얻습니다.

```text
clangd-gen <루트> --scons "C:/Python27/Scripts/scons.bat"          # scons가 PATH에 있으면 --scons 생략
clangd-gen <루트> --scons "C:/Python27/python.exe C:/Python27/Scripts/scons.py" --scons-args "BUILD=debug"
```

- SCons 명령: `--scons` → 환경 변수 `CLANGD_GEN_SCONS` → PATH의 `scons`. 빌드 변수·타깃은 `--scons-args`.
- clangd-gen 자체는 uv가 실행하는 Python 3.8+(또는 Rust exe)이고, SCons는 그 SCons의 Python(2.7이어도 됨)으로 따로 실행됩니다.
  uv는 Python 2를 관리하지 않으므로, Python 2.7 SCons는 지금처럼 설치된 것을 `--scons`로 가리킵니다.
  SCons 3.1.2를 Python 3에서 쓰는 경우라면 `--scons "uvx --python 3.8 --from scons==3.1.2 scons"`처럼 uv로 실행할 수도 있습니다.
- `--site-dir`로 끼워 넣는 훅 `shared/scons_site_init.py`(Python 2.7/3 겸용)가 하는 일:
  - 모든 대상을 out-of-date로 취급합니다. 이미 빌드된 프로젝트에서도 모든 명령이 나옵니다.
  - `CCCOMSTR = "Compiling $SOURCE"` 같은 짧은 표시 대신 실제 명령줄을 출력합니다.
  - `${TEMPFILE(...)}`(긴 명령줄을 `-f@tmp` 파일로 넘기는 것)을 풀어서 플래그가 모두 보이게 합니다.
  - `.sconsign.dblite`는 프로젝트 밖 임시 폴더로 보냅니다. SCons가 dry run에서도 빈 파일을 만들기 때문입니다.
  - `.pyc`/`__pycache__`를 만들지 않습니다.
  - 프로젝트 자신의 `site_scons`(사내 TASKING tool 등)는 평소처럼 불러옵니다.
- 확인한 것: Python 2.7.18 + SCons 2.5.1/3.1.2(컨테이너), Python 3.8 + SCons 3.1.2, SCons 4.11(Windows).
  빌드 전·빌드 후 모두 프로젝트 폴더가 바뀌지 않았습니다.
- 한계:
  - SConstruct 자체가 읽는 시점에 파일을 쓰는 코드(예: `vars.Save()`)는 막지 못합니다.
  - `Configure()` 검사 결과가 캐시에 없으면 SCons가 dry run을 거부할 수 있습니다.
  - Python 함수로 된 action은 명령줄이 없어 나오지 않습니다.
  - SCons가 명령을 하나도 출력하지 않으면 `note :`를 보여 주고 폴더 스캔으로 넘어갑니다.

## 테스트와 벤치마크

```powershell
cargo +stable-x86_64-pc-windows-gnu test --release --manifest-path rust/Cargo.toml   # 단위 테스트
uv run tests/run_tests.py    # 두 구현의 결과 동일성, 프로젝트 폴더 무변경, clangd 진단 0개
uv run tests/bench.py        # 속도 비교
```

`run_tests.py`의 B 단계는 clangd가 실제 전역 설정만 읽기 때문에 `%LOCALAPPDATA%\clangd\config.yaml`을
잠시 바꿨다가 **끝나면(실패해도) 원래 내용으로 되돌립니다.**

벤치마크 (Windows 11, 16 CPU, 파일 캐시가 데워진 상태, 3회 중 최고, Python은 `uv run --script`로 실행(uv가 고른 3.14),
uv 자체 시작 비용은 약 60ms):

| 시나리오 | Python | Rust | 배율 |
|---|---|---|---|
| 폴더 스캔: 파일 40,000개 / 폴더 2,000개 | 2.49초 | 0.083초 | 30배 |
| 빌드 로그: 컴파일 명령 20,000줄 (`-f` 옵션 파일 사용) | 7.16초 | 0.63초 | 11배 |

실제 프로젝트에서는 빌드 시스템의 dry run(`scons -n`, `amk -n`) 자체가 가장 오래 걸리고, Rust 버전은 그동안 폴더 탐색을 동시에 진행합니다.

## 알려진 한계 (자세한 것은 AGENTS.md "검증 상태")

- **실제 TASKING 설치/헤더, 실제 Eclipse·ADS makefile과 `amk`로는 아직 검증하지 않았습니다**(이 PC에 TASKING 없음, 가짜 TASKING 폴더와 GNU make로 테스트).
- Zed GUI에서 task를 실행하는 부분은 문서 기준으로 구성했고 이 저장소의 자동 테스트 범위 밖입니다.
- 프로젝트 안에 `.clangd` 파일이 있으면 그것이 전역 설정보다 우선합니다(도구가 알려 줌).
- 빌드 출력에 한글 등 비ASCII 경로가 있고 그 출력이 CP949라면 경로가 깨질 수 있습니다(UTF-8로 읽음).
- TriCore용 TASKING만 다룹니다. ARM/C166용 TASKING은 키워드가 달라 호환 헤더를 따로 만들어야 합니다.
