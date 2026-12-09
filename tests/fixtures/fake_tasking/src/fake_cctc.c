/* Test helper: stands in for TASKING cctc.exe during a real SCons build.
   Creates the file named after -o, also when the options come from -f<file>. */
#include <stdio.h>
#include <string.h>

static int out_from(int n, char **v) {
    for (int i = 0; i < n; i++) {
        if (strcmp(v[i], "-o") == 0 && i + 1 < n) {
            FILE *f = fopen(v[i + 1], "w");
            if (!f) return 1;
            fputs("fake object\n", f);
            fclose(f);
            return 0;
        }
    }
    return -1;
}

int main(int argc, char **argv) {
    for (int i = 1; i < argc; i++) {
        if (strncmp(argv[i], "-f", 2) == 0) {
            char buf[65536], *tok[1024];
            int n = 0;
            FILE *f = fopen(argv[i] + 2, "r");
            if (!f) return 2;
            size_t len = fread(buf, 1, sizeof buf - 1, f);
            fclose(f);
            buf[len] = 0;
            for (char *t = strtok(buf, " \t\r\n"); t && n < 1024; t = strtok(NULL, " \t\r\n")) {
                if (*t == '"') { t++; t[strcspn(t, "\"")] = 0; }
                tok[n++] = t;
            }
            return out_from(n, tok) == 0 ? 0 : 3;
        }
    }
    return out_from(argc - 1, argv + 1) == 0 ? 0 : 4;
}
