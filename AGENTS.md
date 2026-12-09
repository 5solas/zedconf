# AGENTS.md — 이 저장소에서 일하는 에이전트를 위한 안내

사람용 개요는 [README.md](README.md). 이 문서는 **코드를 바꾸기 전에 알아야 할 규칙, 결정 이유, 검증 방법**입니다.

## 목적과 사용자

- 사용자는 **TASKING 컴파일러(TriCore/AURIX 가정)로 빌드하는 임베디드 C**를 주로 편집하고, Windows에서 Zed + clangd를 씁니다.
- 요구사항(사용자가 명시):
  1. VS Code IntelliSense 같은 코드 탐색을 Zed에서.
  2. **대상 프로젝트 폴더에 아무 파일도 만들거나 바꾸지 않는다.** 필요한 파일은 Zed 관리 폴더(`%LOCALAPPDATA%\Zed\clangd-gen`)에.
  3. **Python 구현과 Rust 구현 둘 다** 유지. Rust는 병렬 처리로 최대한 빠르게.
  4. 문서는 다른 에이전트가 읽어도 이해할 수 있게.
  5. **Python 구현은 uv로 동작**(`uv run --script`).
  6. 회사 빌드 시스템은 **Python 2.x에서 도는 SCons**이고 바꿀 수 없음(그 SCons를 그대로 실행해서 명령을 얻음).
  7. **작업이 끝나면 테스트 후 커밋하고 `origin/main`에 푸시**. 배포 요청 시 GitHub Release(아래 "배포").

## 저장소 구조

```
python/clangd_gen.py       Python 구현 (표준 라이브러리만, PEP 723 uv 스크립트: `uv run --script`)
rust/src/main.rs           Rust 구현 (표준 라이브러리만, 외부 crate 없음 - 사내망 오프라인 빌드 고려)
rust/Cargo.toml            release 프로필: lto=fat, codegen-units=1, panic=abort, strip
rust/.cargo/config.toml    windows-gnu 타깃에서 C 런타임 정적 링크
shared/tasking_clangd.h    TASKING 문법 호환 헤더 (Python은 파일로 읽고, Rust는 include_bytes!로 내장)
shared/scons_site_init.py  SCons dry run 훅 (Python 2.7/3 겸용, SCons 프로세스 안에서 실행됨. 위와 같은 방식으로 복사/내장)
tests/run_tests.py         E2E 테스트: 두 구현의 출력 동일성 + 프로젝트 무변경 + clangd 진단 0
tests/bench.py             속도 비교
tests/fixtures/            테스트용 샘플 프로젝트 (*.in 은 테스트가 경로를 채워 넣는 템플릿,
                           scons_tasking/ 은 COMSTR·TEMPFILE·site_scons tool을 쓰는 SCons 프로젝트)
config/                    Zed tasks/keymap 예시, 사용자용 clangd config.yaml 예시
docs/design.md             설계: 외부 저장 방식, 데이터 형식, 병렬 처리
docs/tasking.md            TASKING 옵션 변환표, 호환 헤더, 타깃 선택 근거
docs/background.md         조사 내용과 출처, 처음 제안(다른 LLM)의 문제점
install.ps1                exe/스크립트/헤더/SCons 훅을 %LOCALAPPDATA%\Zed\clangd-gen\bin 에 복사 (저장소 구조와 릴리스 zip의 평평한 구조 모두 지원)
tools/make_release.py      릴리스 zip 생성 (uv 스크립트, 결과는 dist/ - git에 넣지 않음)
```

## 반드시 지킬 규칙

1. **두 구현은 바이트 단위로 같은 파일을 써야 합니다.** 한쪽을 고치면 다른 쪽도 같이 고치고 `uv run tests/run_tests.py`를 돌리세요.
   같은 결과를 위해 맞춰 둔 세부 사항(바꿀 때 양쪽 모두):
   - 경로: `norm()` — 절대경로, `/` 구분자, `.`/`..` 문자 단위 정리, 심볼릭 링크 해석 안 함, 드라이브 문자(`C:`) 유지.
   - 대소문자 변환은 ASCII만(`alower`/`to_ascii_lowercase`). Windows에서 프로젝트 ID 해시는 소문자 경로 기준.
   - 프로젝트 ID: `<폴더 이름(ASCII 영숫자·._- 외에는 _)>-<FNV-1a 64비트 16진수 16자리>`.
   - 토크나이저 `split_args`: ASCII 공백으로 나눔, `'`/`"`로 묶고 제거, 백슬래시는 그대로, 따옴표가 안 닫히면 그 줄 무시.
   - 줄 나누기는 `\n`만, 끝의 `\r` 하나 제거. 파일은 UTF-8로 읽고 깨진 바이트는 U+FFFD(clangd 설정 파일만 엄격하게 읽고, 실패하면 수정하지 않고 중단).
   - JSON은 직접 생성: 들여쓰기 2칸, 키 순서 `directory, file, arguments`, `file` 기준 정렬, 끝에 `\n`, `"`·`\`·`\n`·`\r`·`\t` 이스케이프, 그 외 제어문자는 `\u00XX`, 비ASCII는 그대로.
   - 응답 파일 규칙(아래 "응답 파일") 동일.
   - 출력 요약 문구(`clangd-gen: ...`, `source :` 등)도 동일 — 테스트가 일부를 확인합니다.
2. **프로젝트 폴더에 쓰지 않습니다.** CMake도 `-B <데이터 폴더>/projects/<id>/cmake-build`로 외부에 configure합니다. 테스트가 실행 전후 파일 목록·크기·mtime을 비교합니다.
3. **사용자의 clangd 설정은 관리 블록 바깥을 바이트 그대로 유지**합니다. 관리 블록은 항상 파일 끝에 둡니다(앞쪽 사용자 설정보다 나중에 적용되어야 TASKING `--target`이 MinGW 타깃을 이김).
4. 외부 crate를 추가하지 마세요(오프라인 빌드). 병렬화는 `std::thread::scope`로.
   Python 구현도 표준 라이브러리만 씁니다. **uv로 실행합니다**(사용자 요구): 파일 맨 앞 PEP 723 블록(`requires-python = ">=3.8"`, `dependencies = []`)을 유지하고, Zed task·테스트·문서에서 Python 버전은 `uv run -q --script python/clangd_gen.py`로 실행합니다. 3.8에서 안 되는 문법(`match`, `X | Y` 타입, `str.removeprefix` 등)은 쓰지 마세요(`uvx vermin` 으로 확인 가능, 현재 최소 3.7).
5. `shared/scons_site_init.py`는 **Python 2.7 문법**을 유지합니다(f-string, 타입 힌트, `nonlocal` 금지). 사용자의 빌드는 Python 2.x SCons이고 바꿀 수 없습니다. 훅은 SCons 내부 API(`BuildTask`, `CommandAction.strfunction`, `Action._null`, `TempFileMunge`, `SConsign.File`, `_load_all_site_scons_dirs`)에 기대므로, 고치면 SCons 2.5.1/3.1.2 + Python 2.7에서도 확인하세요(아래 "검증 방법").

## 데이터 형식 (자세한 것은 docs/design.md)

- 데이터 폴더: `$CLANGD_GEN_HOME` 또는 Windows `%LOCALAPPDATA%/Zed/clangd-gen`, Linux `$XDG_DATA_HOME/zed/clangd-gen`.
  - `projects/<id>/compile_commands.json`, `projects/<id>/root.txt`, `projects/<id>/flags-<해시>.rsp`, `projects/<id>/cmake-build/`, `projects/<id>/.cache/clangd/index/`(clangd가 생성)
  - `tasking_clangd.h` (TASKING 프로젝트가 있을 때)
  - `scons-site/site_init.py` (SConstruct가 있는 프로젝트를 처리했을 때)
- clangd 사용자 설정: `$CLANGD_GEN_CONFIG` 또는 `%LOCALAPPDATA%/clangd/config.yaml`(Linux `~/.config/clangd/config.yaml`, macOS `~/Library/Preferences/clangd/config.yaml`).
  관리 블록:
  ```yaml
  # >>> clangd-gen <id> <루트>
  ---
  If:
    PathMatch: '<정규식 이스케이프한 루트>/.*'
  CompileFlags:
    CompilationDatabase: '<데이터 폴더>/projects/<id>'
    Add:            # TASKING일 때만
      - '--target=i686-unknown-none-elf'
      ...
  # <<< clangd-gen <id>
  ```
- **응답 파일**: 같은 플래그 목록을 2개 이상의 항목이 쓰고, 플래그가 4개 이상이며, 모든 플래그에 `"`와 `\`가 없으면
  `flags-<FNV(플래그를 \n으로 이은 것)>.rsp`(한 줄에 `"플래그"` 하나)로 빼고 항목에는 `@<절대경로>`만 둡니다.
  이유: 폴더 스캔은 모든 파일이 같은 `-I` 수천 개를 반복해 출력이 수백 MB가 됐음. `\`·`"` 제외 이유: clang이 응답 파일을 Windows와 Linux에서 다르게 토큰화함.
  사용하지 않게 된 `flags-*.rsp`는 삭제합니다.

## 검증 방법

```powershell
cargo +stable-x86_64-pc-windows-gnu build --release --manifest-path rust/Cargo.toml
cargo +stable-x86_64-pc-windows-gnu test --release --manifest-path rust/Cargo.toml
uv run tests/run_tests.py      # 기대: 47/47 passed (PATH의 scons + uvx SCons 3.1.2일 때)
CLANGD_GEN_TEST_PYTHON=3.8 uv run tests/run_tests.py   # 지원하는 가장 낮은 Python으로
uv run tests/bench.py          # 선택
```

- 이 PC의 기본 Rust 툴체인은 MSVC인데 Visual Studio 링커가 없어 빌드가 실패합니다. **`+stable-x86_64-pc-windows-gnu`를 붙이세요.**
- SCons 테스트는 PATH의 `scons`와 `CLANGD_GEN_TEST_SCONS`(`;` 구분, 여러 단어 명령 가능)의 각 SCons로 돕니다. `CLANGD_GEN_TEST_SCONS`가 없고 uv가 있으면 기본값은 `uvx --python 3.8 --from scons==3.1.2 scons`입니다(처음 한 번 내려받음, 빈 문자열이면 사용 안 함). 하나도 없으면 건너뜁니다. gcc가 있으면 가짜 cctc(`tests/fixtures/fake_tasking/src/fake_cctc.c`)로 픽스처를 실제 빌드한 뒤에도 시험합니다.
- Python 2.7 확인(자동 테스트에 없음, 수동): `podman run --rm -v <폴더>:/w python:2.7-slim sh -c "pip install scons==3.1.2 && cd /w/proj && PYTHONDONTWRITEBYTECODE=1 CLANGD_GEN_SCONSIGN=/tmp/s scons -n -Q --site-dir=/w/hook"` (`/w/hook/site_init.py` = 훅, `/w/proj` = `tests/fixtures/scons_tasking` 복사본). 실행 전후 파일 목록도 비교하세요.
- `run_tests.py`는 Python 구현을 `uv run -q --script`로, 프로젝트 폴더를 작업 폴더로 두고 실행합니다(uv가 `.venv`/`uv.lock`을 만들면 "project unchanged" 검사가 실패). uv가 없으면 `python implementation runs through uv` 항목이 실패하고 나머지는 현재 인터프리터로 돕니다. `CLANGD_GEN_TEST_PYTHON=3.8`이면 uv에 `--python 3.8`을 넘깁니다.
- `run_tests.py` B 단계는 **실제** `%LOCALAPPDATA%\clangd\config.yaml`을 잠시 덮어쓰고 `finally`에서 복원합니다(clangd에 사용자 설정 경로를 바꾸는 옵션이 없음). 테스트를 강제 종료하면 복원되지 않을 수 있으니 확인하세요.
- `clangd --check` 출력의 `E[...] tweak: ... FAIL`은 clangd가 자기 리팩터링 기능을 점검한 결과이지 코드 진단이 아닙니다. 진단은 `E[시각] [코드] 메시지` 형식만 셉니다.

## 배포 (GitHub Release)

버전은 `rust/Cargo.toml`의 `version`과 `python/clangd_gen.py`의 `__version__` 두 곳에 있고 **항상 같아야 합니다**
(`--version` 출력, 테스트와 `tools/make_release.py`가 확인).

```powershell
# 1. 버전 올리기(필요하면 두 곳 모두), 테스트
uv run tests/run_tests.py
# 2. zip 만들기: dist/clangd-gen-v<버전>-windows-x64.zip, dist/SHA256SUMS.txt
uv run tools/make_release.py
# 3. 커밋·푸시 후 태그와 릴리스
git tag v<버전>; git push origin v<버전>
gh release create v<버전> dist/clangd-gen-v<버전>-windows-x64.zip dist/SHA256SUMS.txt --title "clangd-gen v<버전>" --notes-file <노트>
```

zip은 평평한 구조(`clangd-gen.exe`, `clangd_gen.py`, `tasking_clangd.h`, `scons_site_init.py`, `install.ps1`, 문서, `config/`)입니다.
`install.ps1`은 자기 옆의 파일을 먼저 찾고, 없으면 저장소 경로(`rust/target/release`, `python/`, `shared/`)를 찾습니다.
릴리스 exe는 `--remap-path-prefix`로 빌드합니다. 그렇지 않으면 패닉 위치 정보에 툴체인 경로(사용자 홈 폴더 아래)가 들어가 공개 배포물에
사용자 이름이 남습니다. `make_release.py`가 홈·툴체인·저장소 경로가 exe에 남아 있으면 중단합니다. 개발용 `cargo build`에는 적용하지 않습니다.
이 PC에서 git push는 SSH 호스트 키 문제로 실패하므로 `git -c credential.helper= -c credential.helper='!gh auth git-credential' push`를 씁니다.

## 검증 상태

이 PC(Windows 11, Scoop LLVM/clangd 23.1.6, MinGW gcc 16.2, Visual Studio 없음, TASKING 없음)에서 **확인함**:
- 외부 `compile_commands.json` + 전역 설정 `If/PathMatch` + `CompilationDatabase` 방식으로 clangd가 동작(드라이브 문자 대소문자 무관).
- clangd 백그라운드 인덱스가 프로젝트가 아니라 DB 폴더의 `.cache/`에 생성됨(LSP 세션으로 확인).
- 같은 파일 안 나중 블록의 `--target`이 앞쪽 사용자 설정의 `--target`을 이김.
- 응답 파일(`@file`, 공백 있는 경로 포함)을 clangd가 펼쳐서 사용하고, 헤더에도 플래그가 전달됨.
- 가짜 TASKING 폴더 + GNU `make -B -n` / `cctc -v` 형식 로그로 TASKING 문법 샘플 코드의 진단 0개.
- 타입 크기(int/long/포인터 4바이트, char signed), `__GNUC__` 미정의, `__STDC_HOSTED__ == 0`.
- Rust exe가 Windows 시스템 DLL만 사용.
- 릴리스 zip을 풀어 `install.ps1` 실행(Windows PowerShell 5.1, PowerShell 7) → 설치된 exe `--version` 정상.
- Python 구현을 `uv run -q --script`로 실행(uv 0.13.9, 기본 Python과 3.8 모두 46/46). 프로젝트 폴더에 `.venv`/`uv.lock` 생성 없음.
- SCons dry run 훅: Python 2.7.18 + SCons 2.5.1/3.1.2(podman, Linux), Python 3.8 + SCons 3.1.2, SCons 4.11(Windows). `CCCOMSTR`·`TEMPFILE`·프로젝트 `site_scons/site_tools` tool을 쓰는 픽스처에서 모든 명령과 플래그가 나오고, 빌드 전/후 모두 프로젝트 폴더 무변경(`.sconsign.dblite`, `__pycache__` 포함).

**확인하지 못함** (회사 PC에서 확인 필요):
- 실제 TASKING 헤더(`ctc/include`)와 호환 헤더의 조합, 실제 SFR/iLLD 헤더.
- 실제 Eclipse/ADS가 만든 makefile과 `amk -a -n` 출력 형식(GNU make로만 테스트).
- Zed GUI에서 task 실행(`$ZED_WORKTREE_ROOT` 전달)과 Zed가 띄우는 clangd(버전이 PATH의 것과 다를 수 있음).
- Linux/WSL, macOS 동작. `ctrl-alt-c` 단축키 충돌 여부.
- 실제 회사 SConstruct/SConscript: `Configure()` 검사(캐시가 없으면 SCons가 dry run을 거부할 수 있음), Python 함수 action, `VariantDir`/`Repository`, 읽는 시점에 파일을 쓰는 SConstruct 코드(`vars.Save()` 등, 막을 수 없음), 사내 tool이 TEMPFILE 외의 방식으로 명령을 감추는 경우.
- Windows에서의 Python 2.7 + SCons(컨테이너 Linux에서만 확인).
- Windows 정션(junction) 폴더: Python은 따라 들어가고 Rust는 건너뛸 수 있음(차이 가능).

## 결정 기록 (왜 이렇게 했나)

| 결정 | 이유 / 근거 |
|---|---|
| clangd 전역 설정에 프로젝트별 블록 | clangd는 프로젝트 밖 DB를 `--compile-commands-dir`(전역 1개) 또는 설정의 `CompilationDatabase`로만 찾음. Zed 프로젝트별 설정은 `.zed/`(프로젝트 안)에 써야 하므로 제외. |
| `.clangd` 파일 대신 `Add:` 를 블록에 | 프로젝트 안 `.clangd`를 만들지 않기 위해. |
| `--target=i686-unknown-none-elf` | TriCore처럼 32비트 리틀엔디언·signed char. ARM 타깃은 TASKING 인라인 어셈블리 제약 `"=d"`에서 에러(실험). |
| `-fgnuc-version=0` | clang이 `__GNUC__`를 정의하면 헤더가 GCC 분기를 탐. |
| `-idirafter <ctc>/include` | clang 자체 freestanding 헤더(stdint/stddef/stdarg)를 먼저 쓰고, 나머지(string.h 등)만 TASKING 것을 씀. TASKING `stdarg.h`가 내부 내장 함수를 쓸 가능성 때문(미검증). |
| `amk -a -n` | TASKING 가이드: `-n` dry run, `-a` 전체 재빌드 → 실제 빌드 없이 모든 컴파일 명령 출력. |
| 기본 C 표준: TASKING `c11`, 그 외 `c17` | TASKING v6.3 가이드: `--iso` 기본값 11. |
| SCons: `<scons> -n -Q --site-dir=<훅>` | 사용자의 빌드는 Python 2.x SCons이고 바꿀 수 없음. 프로젝트를 고치지 않고 SCons 동작을 바꾸는 공식 진입점이 `--site-dir`(SConstruct보다 먼저 `site_init.py` 실행). `-n`은 명령 실행과 `.sconsign` 저장을 하지 않음. 남는 문제(up to date, COMSTR, TEMPFILE, dblite 생성, pyc)는 훅이 해결(design.md 6절). |
| Python 구현을 uv 스크립트로 | 사용자 요구. PEP 723 메타데이터로 `uv run --script` 한 줄 실행, Python 버전 선택·설치를 uv가 담당. 의존성이 없어 오프라인에서도 설치된 Python으로 동작. `--script`는 작업 폴더(=프로젝트)에 아무것도 만들지 않음(테스트로 확인). |
| SCons는 별도 프로세스, 명령은 사용자 지정 | clangd-gen(Python 3/Rust)과 SCons(Python 2.7)의 Python이 다를 수 있음. `--scons` → `CLANGD_GEN_SCONS` → PATH. |
| Rust: dry run(SCons 또는 `amk -n`)을 폴더 탐색과 동시에 시작, 결과가 나오면 탐색 취소 | 실제 프로젝트에서 가장 느린 단계가 외부 프로세스(SCons는 SConstruct를 읽는 데만 수 초 걸릴 수 있음). |
| 외부 crate 없음 | 사내망 오프라인 빌드. 병렬 탐색은 Mutex+Condvar 작업 큐로 직접 구현. |
