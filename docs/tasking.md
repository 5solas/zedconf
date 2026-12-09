# TASKING (TriCore) 지원 세부 사항

근거 문서: TASKING VX-toolset for TriCore User Guide v6.3r1 (MA160-800)
<https://www.tasking.com/support/tricore/ctc_user_guide_v6.3r1.pdf> — 1.9절(미리 정의된 매크로),
1.11절(언어 확장, 내장 함수), 컴파일러/제어 프로그램/amk 옵션 장.

## 1. 왜 그대로는 안 되나

clangd는 clang 컴파일러 엔진으로 코드를 분석합니다. TASKING 코드에는 clang이 모르는 것들이 있습니다.

| 문제 | 예 | 해결 |
|---|---|---|
| 전용 키워드/한정자 | `__far`, `__near`, `__a0`, `__sfrbit32`, `__interrupt(5)`, `__vector_table(0)`, `__enable_`, `__bisr_(4)`, `__at(0xA0001000)`, `__align(8)` | 호환 헤더에서 빈 매크로(또는 `__attribute__((aligned))`)로 정의 |
| 고정소수점 타입 | `__fract`, `__sfract`, `__accum`, `__laccum`, 리터럴 `0.5r` | clang `-ffixed-point`의 `_Fract`/`_Accum`으로 매핑 |
| 내장 함수 | `__nop()`, `__mfcr()`, `__mtcr()`, `__disable_and_save()`, `__restore()`, `__getbit()`, `__putbit()`, `__clz()` … | 호환 헤더에 가이드의 프로토타입대로 선언 |
| 미리 정의된 매크로 | `__TASKING__`, `__CTC__`, `__CORE_TC162__`, `__CPU__`, `__CPU_TC37X__` | 호환 헤더 + 빌드 옵션(`--core`, `-C`)에서 생성 |
| 컴파일러 차이 | clang은 `__GNUC__`를 정의, 64비트/MSVC 타깃이 기본 | `-fgnuc-version=0`, `--target=i686-unknown-none-elf`, `-ffreestanding` |
| `#pragma section ...` 등 | clang이 모르는 pragma 경고 | `-Wno-unknown-pragmas` |
| `cctc` 옵션 | `-H`, `-f 파일`, `--iso=99`, `-Ctc37x` | clang 옵션으로 변환(아래 표) |

`--query-driver`(clangd가 컴파일러에게 include 경로를 물어보는 기능)는 gcc 호환 드라이버에만 동작하므로 TASKING에는 쓸 수 없습니다.

## 2. cctc/ctc 옵션 변환표

| TASKING | clang | 비고 |
|---|---|---|
| `-Idir`, `-I dir`, `--include-directory=a,b` | `-I<절대경로>` | 상대경로는 명령이 실행된 폴더(makefile 폴더) 기준 |
| `-Dx`, `-D x`, `--define=x` | `-Dx` | |
| `-Ux`, `--undefine=x` | `-Ux` | |
| `-Hfile`, `--include-file=a,b` | `-include <절대경로>` | 미리 포함 파일 |
| `-Ccpu`, `--cpu=cpu` | `-D__CPU__=cpu -D__CPU_CPU__` | `-D__CPU__`가 이미 있으면 그것을 유지 |
| `--core=tc1.6.2` | `-D__CORE_TC162__` | 대문자, `.` 제거 |
| `--iso=90/99/11`, `-c90/99/11` | `-std=c90/c99/c11` | 없으면 `-std=c11`(TASKING 기본값) |
| `-u`, `--uchar` | `-funsigned-char` | TASKING 기본은 signed char |
| `-f file`, `--option-file=file` | 파일 내용을 펼쳐서 같은 규칙 적용 | 순환 참조 방지, 실행당 한 번만 읽음 |
| `-o file` | (버림) | |
| `*.c` | 소스 파일 | |
| 그 외(`-O`, `-g`, `--fp-model`, `--misrac-version`, `-cs` …) | (버림) | 분석에 영향 없음 |

명령줄 인식: 줄에 `ctc`가 들어 있고, 토큰의 파일 이름이 `cctc`, `cctc.exe`, `ctc`, `ctc.exe` 중 하나이면
그 뒤 토큰들을 변환합니다. 줄 앞의 `+ `(cctc `-v` 출력 형식)는 무시합니다.

## 3. 호환 헤더 `shared/tasking_clangd.h`

- `#if defined(__clang__) && !defined(__CTC__)`로 감싸서 **clangd에서만** 적용됩니다. 실제 TASKING 빌드에는 포함되지 않습니다
  (설정 블록의 `-include`로만 들어감).
- 코어 매크로 기본값은 `__CORE_TC162__`(AURIX TC3xx). 빌드 명령에 `--core`가 있으면 그 값이 우선합니다.
- 새 키워드나 내장 함수 때문에 clangd 에러가 나면 이 파일에 추가하세요. Rust는 빌드할 때 이 파일을 exe에 내장하므로
  **수정 후 Rust를 다시 빌드해야** 합니다(Python은 실행할 때 읽음).

## 4. 타깃 선택: `i686-unknown-none-elf`

TriCore와 같은 점: 32비트 int/long/포인터, 리틀엔디언, signed char(테스트 `_Static_assert`로 확인).
`arm-none-eabi`는 TASKING 인라인 어셈블리 제약 `"=d"`(데이터 레지스터)를 거부해서 에러가 났고, x86에서는 `d`·`a`가 유효한 제약 문자라 통과합니다.
`-ffreestanding`으로 `__STDC_HOSTED__ == 0`(TASKING과 동일).

## 5. include 순서: `-idirafter <ctc>/include`

clang 자체의 freestanding 헤더(`stdint.h`, `stddef.h`, `stdarg.h`, `stdbool.h`, `limits.h`, `float.h`)가 먼저 쓰이고,
그 밖의 헤더(`string.h`, `stdio.h`, `math.h`)는 TASKING 것이 쓰입니다. TASKING `stdarg.h`는 `__dotdotdot__()` 같은
내장 함수를 쓰므로 clang 헤더를 쓰는 편이 안전하다고 판단했습니다. **실제 TASKING 헤더로는 미검증입니다.**

## 6. 회사 PC에서 처음 확인할 것

1. `ctc\bin`을 PATH에 추가(→ `amk` 사용). 없으면 GNU make로 시도하는데 Eclipse 생성 makefile에서 실패할 수 있음.
   **SCons 프로젝트**는 makefile 대신 SCons dry run을 씁니다(README "SCons 프로젝트", design.md 6절).
   빌드할 때 쓰는 scons(예: `C:/Python27/Scripts/scons.bat`)를 `--scons` 또는 `CLANGD_GEN_SCONS`로 지정하고,
   평소 빌드에 넘기는 변수가 있으면 `--scons-args "BUILD=debug ..."`로 같이 넘기세요.
   잘 안 되면 명령줄에서 `<scons> -n -Q --site-dir=%LOCALAPPDATA%/Zed/clangd-gen/scons-site`를 직접 실행해
   `cctc ...` 줄이 나오는지 보세요(clangd-gen을 한 번 실행하면 그 폴더에 훅이 생김).
2. `clangd-gen <프로젝트>` 출력의 `source :`가 `dry run of ...` 또는 `scons dry run`이고 `entries`가 소스 파일 수와 비슷한지.
3. `tasking: yes, ctc ...`로 TASKING 폴더를 찾았는지(못 찾으면 `--ctc`).
4. Zed에서 `.c` 파일 몇 개를 열어 에러 표시 확인. 남는 에러가 있으면 메시지를 보고 `tasking_clangd.h`에 추가.
5. `amk -n`이 기대와 다르게 출력하면, IDE 빌드 콘솔 내용을 파일로 저장해서 `--log`로 넘기는 방법도 있음.
