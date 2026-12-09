/*
 * tasking_clangd.h: shows TASKING VX-toolset for TriCore code to clangd.
 *
 * Only clangd reads this file: clangd-gen adds "-include <this file>" to the
 * project block in the clangd user config.yaml.
 * The real TASKING compiler never sees it, so it does not change the build.
 * Macros, qualifiers and intrinsics are taken from the
 * TASKING VX-toolset for TriCore User Guide (v6.3r1, sections 1.9 and 1.11).
 */
#ifndef TASKING_CLANGD_H
#define TASKING_CLANGD_H
#if defined(__clang__) && !defined(__CTC__)

/* ---- Predefined macros of ctc (section 1.9) --------------------------- */
#define __TASKING__ 1
#define __CTC__     1
#ifndef __CORE_TC162__      /* matches --core=tc1.6.2 (AURIX TC3xx). For TC2xx: -D__CORE_TC161__ */
#  if !defined(__CORE_TC16__) && !defined(__CORE_TC161__) && !defined(__CORE_TC16X__) && !defined(__CORE_TC18__)
#    define __CORE_TC162__ 1
#  endif
#endif
#define __FPU__ 1

/* ---- Memory and type qualifiers: meaning for codegen only ------------- */
#define __near
#define __far
#define __a0
#define __a1
#define __a8
#define __a9
#define __private0
#define __private1
#define __private2
#define __share
#define __clone
#define __noclone
#define __indirect
#define __circ
#define __sat
#define __unaligned
#define __packed__
#define __noinline
#define __stackparm
#define __sfrbit16
#define __sfrbit32
#define __enable_
#define __at(addr)
#define __align(n)            __attribute__((aligned(n)))
#define __bisr_(ccpn)
#define __interrupt(...)
#define __interrupt_fast(...)
#define __interrupt8(...)
#define __interrupt8_fast(...)
#define __trap(...)
#define __trap_fast(...)
#define __vector_table(...)
#define __syscallfunc(...)
#define __frame(...)
#define __bitsizeof(x)        (sizeof(x) * 8)

/* ---- Special types ------------------------------------------------------ */
#define __fract   _Fract           /* needs -ffixed-point */
#define __sfract  short _Fract
#define __accum   _Accum
#define __laccum  long _Accum
#define __packb   int
#define __packhw  int
typedef void (*__codeptr)(void);
typedef unsigned int __size_t;

/* ---- Intrinsic functions (section 1.11.5) ----------------------------- */
/* interrupts */
void __enable(void);
void __disable(void);
int  __disable_and_save(void);
void __restore(int);
void __bisr(const unsigned int);
void __syscall(int);
unsigned int __get_tin(void);
/* single instructions */
void __nop(void);
void __debug(void);
void __dsync(void);
void __isync(void);
void __svlcx(void);
void __rslcx(void);
void __wait(void);
void __ldmst(unsigned int *address, unsigned int mask, unsigned int value);
unsigned int __swap(unsigned int *place, unsigned int value);
unsigned int __swapmskw(unsigned int *memory, unsigned int value, unsigned int mask);
unsigned int __cmpswapw(unsigned int *memory, unsigned int value, unsigned int compare);
/* core registers, stack */
int  __mfcr(int csfr);
void __mtcr(int csfr, int value);
void *__get_sp(void);
void __set_sp(void *);
void *__alloc(__size_t size);
void __free(void *p);
/* bits */
unsigned int __getbit(int *address, int bitoffset);
void __putbit(int value, int *address, int bitoffset);
void __imaskldmst(int *address, int value, int bitoffset, int bits);
int  __extr(int value, int pos, int width);
unsigned int __extru(int value, int pos, int width);
int  __insert(int trg, int src, int pos, int width);
int  __ins(int trg, int trgbit, int src, int srcbit);
int  __insn(int trg, int trgbit, int src, int srcbit);
/* arithmetic */
int  __abs(int);
int  __abss(int);
int  __clo(int);
int  __cls(int);
int  __clz(int);
int  __parity(int);
int  __min(int, int);
int  __max(int, int);
short __mins(short, short);
short __maxs(short, short);
unsigned int __minu(unsigned int, unsigned int);
unsigned int __maxu(unsigned int, unsigned int);
short __sath(int);
unsigned short __sathu(int);
unsigned char __satbu(int);
int  __mulsc(int a, int b, int offset);
double __fabs(double);
float  __fabsf(float);
unsigned int __rol(unsigned int operand, unsigned int count);
unsigned int __ror(unsigned int operand, unsigned int count);
unsigned int __popcntw(unsigned int a);
unsigned int __crc32(unsigned int b, unsigned int a);
unsigned int __crc32b(unsigned int b, unsigned int a);
unsigned int __crc32bw(unsigned int b, unsigned int a);
unsigned int __crc32lw(unsigned int b, unsigned int a);
unsigned int __shuffle(unsigned int a, int const9);
/* cache */
void __cacheawi(unsigned char *p);
void __cacheiwi(unsigned char *p);
/* va_start helper used by TASKING <stdarg.h> */
void *__dotdotdot__(void);

#endif /* __clang__ */
#endif /* TASKING_CLANGD_H */
