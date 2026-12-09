# 설계

## 1. 프로젝트 폴더를 건드리지 않는 방법

clangd가 compile database를 찾는 방법은 세 가지입니다.

1. 열린 파일의 상위 폴더(및 그 `build/`)에서 `compile_commands.json` / `compile_flags.txt` 탐색 → 프로젝트 안에 파일이 있어야 함.
2. 실행 인자 `--compile-commands-dir=<dir>` → Zed 설정에 전역으로 하나만 지정 가능(프로젝트별 설정은 프로젝트 안 `.zed/`에 써야 함).
3. clangd 설정의 `CompileFlags: CompilationDatabase: <dir>` → **사용자 전역 설정 파일**에 `If: PathMatch`로 프로젝트별 조건을 붙일 수 있음.

3번을 씁니다. 사용자 전역 설정 파일(`%LOCALAPPDATA%\clangd\config.yaml`)은 YAML 문서(`---`) 여러 개를 담을 수 있고,
각 문서(fragment)는 `If` 조건이 맞을 때만 적용됩니다. 실험으로 확인한 사실:

- 외부 폴더의 DB를 사용함(`clangd --check` 로그 "Compile command from CDB is: ...").
- 경로 매칭은 `/` 구분자로, 드라이브 문자 대소문자(`C:`/`c:`)와 무관하게 동작.
- 같은 파일 안에서 나중 fragment의 `Add`가 뒤에 붙으므로, 앞의 `--target=x86_64-w64-mingw32`보다 뒤의 `--target=i686-...`이 이김.
- 백그라운드 인덱스(`.cache/clangd/index`)는 **DB가 있는 폴더**에 생김 → 프로젝트 폴더는 그대로.
  (표준 헤더 인덱스는 clangd 공용 폴더 `%LOCALAPPDATA%\clangd\index`.)
- 프로젝트 안에 `.clangd`가 있으면 사용자 설정보다 우선 → 도구가 `note`로 알려 줌.

## 2. 실행 흐름

```
인자 해석 → 루트 정규화 → 프로젝트 ID
--remove : 설정에서 블록 제거 + projects/<id> 삭제
--list   : 블록 첫 줄 출력
그 외:
  빌드 정보 = --log  ? 로그 파싱 (폴더 탐색 생략)
            : SConstruct ? scons -n -Q --site-dir=<데이터>/scons-site (6절), cctc 명령이 하나라도 있으면 사용
            : TASKING ? makefile 들을 얕은 것부터 dry run, 첫 번째로 결과가 있는 것
            : CMake   ? 외부 build 폴더에 configure 후 그 DB 그대로
            : 폴더 스캔
  응답 파일 분리 → compile_commands.json, flags-*.rsp, root.txt 쓰기(바뀐 경우만)
  TASKING이면 tasking_clangd.h 복사 + Add 플래그 구성
  설정 파일 블록 갱신(바뀐 경우만) → 요약 출력
```

TASKING 판단: `cctc`/`ctc`를 단어로 언급하는 `makefile`(대소문자 무시), 깊이 0~1의 `*.lsl`, `.cproject` 안의 "tasking".
폴더 탐색은 `.`으로 시작하는 폴더와 `build`, `out`, `dist`, `node_modules`를 건너뜁니다. 심볼릭 링크는 따라가지 않습니다.

## 3. 응답 파일

폴더 스캔에서는 모든 `.c`가 같은 `-I` 목록을 받습니다. 헤더 폴더 2,000개짜리 트리에서 이걸 항목마다 반복하면
`compile_commands.json`이 수백 MB가 되고 Python 구현이 66초 걸렸습니다. TASKING IDE 프로젝트도 보통 모든 파일이
같은 include 목록(수백 개)을 씁니다. 그래서:

- 같은 플래그 목록을 **2개 이상** 항목이 쓰고, 플래그가 **4개 이상**이고, 모든 플래그에 `"`·`\`가 없으면
  `flags-<FNV-1a(플래그를 \n으로 이음)>.rsp`로 빼고 항목에는 `@<절대경로>` 하나만 둡니다.
- 줄마다 플래그가 다르면(파일별 define 등) 그대로 둡니다. 파일 수만큼 응답 파일이 생기는 것을 막기 위해서입니다.
- 응답 파일 한 줄 = `"플래그"`. clang은 응답 파일을 Windows에서는 Windows 규칙, 그 외에서는 GNU 규칙으로 토큰화하는데,
  `"`와 `\`가 없으면 두 규칙의 결과가 같습니다.

## 4. Rust 병렬 처리

| 단계 | 방법 |
|---|---|
| 폴더 탐색 | CPU 수(최대 32)만큼 스레드. `Mutex<{작업 스택, 남은 폴더 수}>` + `Condvar`. 남은 수를 같은 락 안에서 바꿔서 깨우기 누락 없음. `DirEntry::file_type()`만 써서 추가 stat 없음. makefile 내용 검사도 탐색 스레드에서. |
| SCons / TASKING dry run | 루트에 SConstruct가 있으면 `scons -n`을, 없으면 깊이 0~1의 TASKING makefile을 빠르게 찾아 `amk -a -n`을 별도 스레드에서 시작하고 그동안 폴더를 탐색. dry run에서 컴파일 명령이 나오면 탐색을 취소(`AtomicBool`). |
| 로그 파싱 | 2,000줄 이상이면 줄을 CPU 수로 나눠 병렬 파싱, 줄 순서대로 병합("나중 줄이 이김" 유지). |
| 옵션 파일 | `-f file`은 한 번만 읽고 `Arc<Vec<String>>`으로 스레드 간 공유. |
| 메모리 | 같은 빌드 줄/폴더 스캔의 항목은 플래그 목록을 `Arc` 하나로 공유. |
| JSON | 직접 직렬화, 4,000항목 이상이면 조각별 병렬 생성 후 연결. |
| 쓰기 | 내용이 같으면 쓰지 않음(clangd 재로딩 방지). |
| 빌드 | `lto="fat"`, `codegen-units=1`, `panic="abort"`, `strip`, windows-gnu 정적 C 런타임. |

`--log` 모드는 폴더 탐색 결과를 쓰지 않으므로 Rust는 탐색을 생략합니다(Python은 탐색하지만 결과는 같음).

## 5. 측정 (tests/bench.py, 16 CPU)

| 시나리오 | Python | Rust |
|---|---|---|
| 스캔 40,000 파일 / 2,000 폴더 | 2.49초 | 0.083초 |
| 로그 20,000줄 | 7.16초 | 0.63초 |

Python은 `uv run --script`로 실행한 값입니다(uv가 고른 Python 3.14, uv 시작 비용 약 60ms 포함). 이전에 python 3.15를 직접 실행했을 때는 1.73초 / 4.80초였습니다.

응답 파일 도입 전: 스캔 Python 68초 / Rust 6.4초(출력 크기 때문).

## 6. SCons (Python 2.x SCons 포함)

SCons 프로젝트는 빌드 시스템을 바꿀 수 없다는 전제로, **프로젝트가 쓰는 scons 그대로** dry run합니다.

```
<scons 명령> -n -Q --site-dir=<데이터>/scons-site [--scons-args ...]     (cwd = 루트)
  환경: PYTHONDONTWRITEBYTECODE=1, CLANGD_GEN_SCONSIGN=<시스템 임시 폴더>/clangd-gen-scons-.../sconsign
```

- SCons 명령: `--scons` → `CLANGD_GEN_SCONS` → PATH의 `scons`(Windows는 PATHEXT로 `scons.bat`도 찾음).
  `"C:/Python27/python.exe C:/Python27/Scripts/scons.py"`처럼 여러 단어도 됨(`split_args`로 나눔).
- 출력(stdout + stderr)은 makefile dry run과 같은 파서(`entries_from_text`, cwd = 루트)로 읽습니다.
- `<데이터>/scons-site/site_init.py`는 `shared/scons_site_init.py`의 복사본입니다(Python은 파일에서 읽고, Rust는 `include_bytes!`로 내장).
  SCons는 SConstruct를 읽기 전에 이 파일을 실행합니다. 훅이 하는 일:

| 문제 | 훅이 하는 일 |
|---|---|
| 이미 빌드된 프로젝트에서 `-n`은 "up to date"만 출력 | `BuildTask.make_ready`를 감싸 대상마다 `always_build = 1` |
| `CCCOMSTR = "Compiling $SOURCE"`면 명령줄 대신 그 문구가 출력됨 | `CommandAction.strfunction`에서 `cmdstr`를 잠시 `SCons.Action._null`("COMSTR 없음")로. 프로젝트가 `None`(출력 안 함)으로 둔 것은 그대로 |
| `${TEMPFILE(...)}`이면 `cctc -f/tmp/xxx.lnk`만 보이고 임시 파일이 남음 | `TempFileMunge.__call__`이 원래 명령을 그대로 반환 |
| dry run에서도 서명 DB를 "c"(생성) 모드로 열어 빈 `.sconsign.dblite`가 생김 | `SCons.SConsign.File`을 감싸 DB 경로를 `$CLANGD_GEN_SCONSIGN`로 고정(SConstruct의 `SConsignFile()` 호출도 무시). 실행 후 clangd-gen이 임시 폴더 삭제. 모든 대상이 out-of-date라 서명은 필요 없음 |
| 프로젝트 `site_scons` 모듈 import 시 `__pycache__`/`.pyc` 생성 | `PYTHONDONTWRITEBYTECODE=1` + 훅에서 `sys.dont_write_bytecode = True` |
| `--site-dir`를 주면 SCons가 기본 `site_scons` 탐색을 하지 않음 | 훅 끝에서 `_load_all_site_scons_dirs(루트)`(없으면 `_load_site_scons_dir`) 호출 |

`-n`이면 SCons는 명령을 실행하지 않고 `.sconsign`도 저장하지 않습니다(`if not options.no_exec: SConsign.write()`).
훅은 SCons 내부 API를 쓰므로 버전마다 확인이 필요합니다. 확인한 버전은 Python 2.7.18 + SCons 2.5.1/3.1.2(podman `python:2.7-slim`),
Python 3.8 + SCons 3.1.2, SCons 4.11입니다. 테스트(`tests/run_tests.py`)는 PATH의 `scons`와 `CLANGD_GEN_TEST_SCONS`(`;` 구분)의 각 SCons로
"빌드 전"과 "실제 빌드 후" 두 상태를 모두 시험합니다. 실제 빌드는 `tests/fixtures/fake_tasking/src/fake_cctc.c`를 gcc로 컴파일한 가짜 cctc로 합니다.

한계: SConstruct를 읽는 도중 파일을 쓰는 코드(`vars.Save()` 등)는 막을 수 없습니다. 캐시되지 않은 `Configure()` 검사는
SCons가 dry run에서 거부할 수 있습니다. Python 함수 action은 명령줄이 없습니다. 이런 경우에는 `note :`가 출력되고 다음 방법(makefile, 폴더 스캔)으로 넘어갑니다.
