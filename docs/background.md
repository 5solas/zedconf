# 조사 배경

## 출발점: 다른 LLM의 제안

"프로젝트의 `.c` 파일과 `.h` 폴더를 찾아 `compile_commands.json`을 만드는 Python 스크립트 + Zed 전역 task + 단축키".
방향(clangd + compile database + task 단축키)은 맞았지만 다음 문제가 있었습니다(모두 이 PC에서 재현).

| 문제 | 내용 |
|---|---|
| `stdio.h` 못 찾음 | Windows용 LLVM의 기본 타깃은 `x86_64-pc-windows-msvc`. Visual Studio가 없으면 표준 헤더가 없음. 해결: `--target=x86_64-w64-mingw32`(MinGW 헤더) 또는 `--query-driver`. |
| 하위 폴더 include 실패 | `include/util/util.h`만 있으면 `-Iinclude/util`만 추가되어 `#include "util/util.h"` 실패. 해결: 헤더 폴더의 상위 폴더도 루트까지 `-I`. |
| `%USERPROFILE%` | Zed task는 `$VAR` 문법만 지원(문서). `%VAR%`는 확장되지 않음. 해결: 절대경로. |
| CMake 무시 | 빌드 시스템이 있으면 그 정보가 정확함. MSVC 없는 PC에서는 CMake가 clang(MSVC 타깃)을 골라 실패 → `-DCMAKE_C_COMPILER=gcc`. |
| 프로젝트 폴더에 파일 생성 | `compile_commands.json`이 프로젝트 루트에 생기고 `.gitignore`가 필요. → 이 저장소는 외부 저장 방식(docs/design.md). |
| TASKING 미고려 | 사용자는 TASKING 임베디드 C를 씀 → docs/tasking.md. |

## 확인한 사실과 출처

- Zed는 C에 clangd를 사용하고, `compile_commands.json`이 필요할 수 있음, CMake는 `CMAKE_EXPORT_COMPILE_COMMANDS`.
  <https://zed.dev/docs/languages/c>, <https://zed.dev/docs/languages/cpp>
- Zed task: `$ZED_WORKTREE_ROOT`(현재 worktree 루트의 절대경로), `$VAR` 문법, `reveal`(always/no_focus/never),
  `hide`(never/always/on_success), 키맵 `["task::Spawn", {"task_name": ...}]`. 자동 실행 hook은 `create_worktree`
  (git worktree 생성 시) 하나뿐 → 프로젝트를 열 때 자동 실행은 불가. <https://zed.dev/docs/tasks>
- clangd 설정: 사용자 설정 위치(Windows `%LocalAppData%\clangd\config.yaml`), `If: PathMatch`(사용자 설정에서는 절대경로),
  `CompileFlags: Add/Remove/CompilationDatabase`. <https://clangd.llvm.org/config>
- `compile_flags.txt`는 모든 파일에 같은 플래그를 쓰는 간단한 방법이지만 **백그라운드 인덱싱이 안 됨**(프로젝트 전체 참조 찾기 약화),
  `compile_commands.json`이 있으면 무시됨. <https://clangd.llvm.org/installation>
- 헤더는 그 헤더를 포함하는 소스의 명령 또는 이름이 가장 비슷한 항목의 명령으로 추정. <https://clangd.llvm.org/design/compile-commands>
- MinGW 헤더: `--query-driver`로 gcc에게 include 경로를 받거나 `--target=x86_64-w64-mingw32`.
  <https://clangd.llvm.org/guides/system-headers>, <https://clangd.llvm.org/troubleshooting>
- TASKING 프로젝트를 clangd용으로 바꾸는 VS Code 확장(참고): Tasking Project to VSCode(`.cproject` 읽음),
  Kostal Compile Commands(`cctc` 명령 변환). 둘 다 VS Code 전용이고 프로젝트 안에 파일을 만듦.
  <https://marketplace.visualstudio.com/items?itemName=alexS.tasking-to-vscode>,
  <https://marketplace.visualstudio.com/items?itemName=wang934.kostal-compile-commands>

## 이 PC 환경 (검증 기준)

Windows 11, Scoop LLVM 23.1.6(clangd 포함, 기본 타깃 MSVC), Scoop MinGW gcc 16.2, Visual Studio 없음,
Rust 1.99(기본 툴체인 MSVC는 링커가 없어 실패, `stable-x86_64-pc-windows-gnu` 사용), Python 3, uv 0.13.9, CMake,
SCons 4.11(PATH)과 uvx로 받는 SCons 3.1.2(Python 3.8), Podman(Python 2.7 컨테이너로 SCons 2.5.1/3.1.2 확인). TASKING 없음, Python 2 없음.

## 이후 바뀐 요구사항

- 회사 빌드 시스템은 Python 2.x에서 도는 SCons(변경 불가) → SCons dry run + `--site-dir` 훅(docs/design.md 6절).
- Python 구현은 uv로 실행 → PEP 723 스크립트(`uv run --script`).
- 배포: GitHub Release의 zip(빌드 없이 설치) → README "릴리스에서 설치", AGENTS.md "배포".
