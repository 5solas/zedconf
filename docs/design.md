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
| TASKING dry run | 탐색 전에 깊이 0~1의 TASKING makefile을 빠르게 찾아 별도 스레드에서 `amk -a -n` 시작. 결과가 있으면 탐색을 취소(`AtomicBool`). |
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
| 스캔 40,000 파일 / 2,000 폴더 | 1.73초 | 0.083초 |
| 로그 20,000줄 | 4.80초 | 0.71초 |

응답 파일 도입 전: 스캔 Python 68초 / Rust 6.4초(출력 크기 때문).
