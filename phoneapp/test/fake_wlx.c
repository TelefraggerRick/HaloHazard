/* Stands in for wlx in a test build (build.py --fake): eight made-up drones, no radio.
 * Raceband n crosses the gate every 6 + 0.7 n seconds, so lap times are known exactly. */
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

static long long us(void) { struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return t.tv_sec * 1000000LL + t.tv_nsec / 1000; }
static double noise(void) { return (rand() % 200 + rand() % 200 - 200) / 100.0; }

int main(int argc, char **argv) {
    static const int RB[8] = { 5658, 5695, 5732, 5769, 5806, 5843, 5880, 5917 };
    const char *c = argc > 1 ? argv[1] : "";
    if (!strcmp(c, "magic")) puts("0x14e46c77 (350514295)");
    else if (!strcmp(c, "getint") && argc > 2) puts(strcmp(argv[2], "chanspec") ? "0 (0x00000000)" : "57499 (0x0000e09b)");
    else if (!strcmp(c, "phyrd")) for (int i = 2; i < argc; i++) printf("%s da da\n", argv[i] + 2);
    else if (strcmp(c, "bands")) puts("ok");
    else for (srand((unsigned)us());;) for (int s = 6; s < argc; s++) {
        int centre, n = 0; if (sscanf(argv[s], "%*[^:]:%d:%*d:%n", &centre, &n) < 1 || !n) return 2;
        usleep(argc > 7 ? 16500 : 3000);
        long long t = us(); double p[8], top = -200;
        for (int i = 0; i < 8; i++) {
            double lap = 6 + .7 * (i + 1), dt = fmod(t / 1e6 + i * 1.3, lap); if (dt > lap / 2) dt -= lap;
            p[i] = -34 - 20 * log10(hypot(fmin(fabs(dt * 14), 60), 1)) + noise(); if (p[i] > top) top = p[i];
        }
        printf("%lld e09b@%d", t, centre);
        char f[128]; snprintf(f, sizeof f, "%s", argv[s] + n);
        for (char *q = strtok(f, ","); q; q = strtok(NULL, ",")) {
            double v = -200; for (int i = 0; i < 8; i++) if (RB[i] == atoi(q)) v = p[i];
            printf(" %.1f", 10 * log10(pow(10, v / 10) + 1e-8 + pow(10, (top - 30) / 10)) + 16);
        }
        printf(" 500 ok\n"); if (fflush(stdout)) return 0;
    }
    return 0;
}
