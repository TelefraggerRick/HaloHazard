#include <sys/mman.h>
#include <fcntl.h>
/* wlx.c - minimal Broadcom dhd/wl ioctl helper for Android aarch64.
 * Talks to the dhd driver on wlan0 via SIOCDEVPRIVATE + wl_ioctl_t,
 * exactly like Broadcom's `wl` tool. Read-only unless you use set*.
 */
#include <stdio.h>
#include <math.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>
#include <unistd.h>
#include <errno.h>
#include <sys/socket.h>
#include <sys/ioctl.h>
#include <net/if.h>
#include <time.h>

#ifndef SIOCDEVPRIVATE
#define SIOCDEVPRIVATE 0x89F0
#endif

#define WLC_GET_MAGIC     0
#define WLC_GET_VERSION   1
#define WLC_UP            2
#define WLC_DOWN          3
#define WLC_GET_RSSI    127
#define WLC_GET_VAR     262
#define WLC_SET_VAR     263

/* Natural LP64 layout; must match the arm64 kernel's struct. Do not pack. */
typedef struct wl_ioctl {
    uint32_t cmd;
    void    *buf;
    uint32_t len;
    uint8_t  set;
    uint32_t used;
    uint32_t needed;
} wl_ioctl_t;

static char g_if[IFNAMSIZ] = "wlan0";

static int wl_ioctl(int cmd, void *buf, int len, int set) {
    struct ifreq ifr;
    wl_ioctl_t ioc;
    int s, ret, e;
    memset(&ifr, 0, sizeof(ifr));
    strncpy(ifr.ifr_name, g_if, IFNAMSIZ - 1);
    memset(&ioc, 0, sizeof(ioc));
    ioc.cmd = (uint32_t)cmd;
    ioc.buf = buf;
    ioc.len = (uint32_t)len;
    ioc.set = set ? 1 : 0;
    ifr.ifr_data = (void *)&ioc;
    s = socket(AF_INET, SOCK_DGRAM, 0);
    if (s < 0) { perror("socket"); return -1; }
    ret = ioctl(s, SIOCDEVPRIVATE, &ifr);
    e = errno;
    close(s);
    if (ret < 0) errno = e;
    return ret;
}

static int var_get(const char *name, void *out, int outlen) {
    char buf[8192];
    size_t n = strlen(name) + 1;
    if (n > sizeof(buf)) return -1;
    memset(buf, 0, sizeof(buf));
    memcpy(buf, name, n);
    if (outlen > (int)sizeof(buf)) outlen = sizeof(buf);
    /* GET_VAR: len is the buffer capacity (must hold name and result),
     * not the output size; driver writes the result at buf[0]. */
    int r = wl_ioctl(WLC_GET_VAR, buf, (int)sizeof(buf), 0);
    if (r < 0) return r;
    memcpy(out, buf, outlen);
    return 0;
}

static int var_set(const char *name, const void *val, int vlen) {
    char buf[8192];
    size_t n = strlen(name) + 1;
    if (n + vlen > sizeof(buf)) return -1;
    memset(buf, 0, sizeof(buf));
    memcpy(buf, name, n);
    if (vlen) memcpy(buf + n, val, vlen);
    return wl_ioctl(WLC_SET_VAR, buf, (int)(n + vlen), 1);
}

static void hexdump(const unsigned char *p, int n) {
    for (int i = 0; i < n; i++) printf("%02x", p[i]);
    printf("\n");
}

/* parse ascii hex ("-" or "" => empty) into out; returns byte count */
static int parsehex(const char *s, unsigned char *out, int maxlen) {
    int n = 0;
    if (!s || s[0] == '-' || s[0] == 0) return 0;
    while (s[0] && s[1] && n < maxlen) {
        char b[3] = { s[0], s[1], 0 };
        out[n++] = (unsigned char)strtol(b, NULL, 16);
        s += 2;
    }
    return n;
}

static long long mono_us(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (long long)ts.tv_sec * 1000000LL + ts.tv_nsec / 1000;
}

static void usage(void) {
    fprintf(stderr,
      "usage: wlx [-i iface] CMD ...\n"
      "  magic                     WLC_GET_MAGIC (expect 0x14e46c77)\n"
      "  ver                       WLC_GET_VERSION\n"
      "  up | down                 WLC_UP / WLC_DOWN\n"
      "  rssi                      WLC_GET_RSSI (int)\n"
      "  getint  <iovar>           GET_VAR, print int32\n"
      "  gethex  <iovar> <len>     GET_VAR, print <len> bytes hex\n"
      "  setint  <iovar> <int>     SET_VAR int32\n"
      "  setstr  <iovar> <string>  SET_VAR string\n"
      "  cmdgetint <cmd> <len>     raw GET ioctl, print int32\n"
      "  cmdsetint <cmd> <int>     raw SET ioctl, int32 buf\n"
      "  cmdvoid   <cmd>           raw SET ioctl, no buf (up/down/etc)\n"
      "  pollint <iovar> <count> <delay_us>        loop: 't_us val'\n"
      "  pollhex <iovar> <len> <count> <delay_us>  loop: 't_us hex'\n"
      "  setio   <iovar> <inhex>                   SET_VAR raw bytes\n"
      "  getio   <iovar> <inhex> <outlen>          GET_VAR with input, hex out\n"
      "  pollio  <iovar> <inhex> <outlen> <count> <delay_us>  loop GET_VAR w/input\n");
}

/* ---- bands: hop over chanspecs, capture IQ, print power per requested frequency ---- */
static void fft256(float *re, float *im) {
    enum { N = 256 };
    for (int i = 1, j = 0; i < N; i++) {
        int b = N >> 1; for (; j & b; b >>= 1) j ^= b; j ^= b;
        if (i < j) { float x = re[i]; re[i] = re[j]; re[j] = x; x = im[i]; im[i] = im[j]; im[j] = x; }
    }
    for (int l = 2; l <= N; l <<= 1) for (int k = 0; k < l / 2; k++) {
        double a = -2 * M_PI * k / l; float c = (float)cos(a), s = (float)sin(a);
        for (int i = k; i < N; i += l) {
            int j = i + l / 2; float x = re[j] * c - im[j] * s, y = re[j] * s + im[j] * c;
            re[j] = re[i] - x; im[j] = im[i] - y; re[i] += x; im[i] += y;
        }
    }
}
/* ---- moving the receive tuner off the Wi-Fi channel grid -------------------
 * The firmware only accepts Wi-Fi channels up to 5825 MHz, but the radio's
 * synthesizer goes further. These are the firmware's own synthesizer registers
 * and calibration steps (radio 20697), written through the core's radio
 * address/data pair at 0x3d8. Receive only. Never read radio addresses that
 * are not listed here: missing ones crash the firmware. */
static int rad_wr(unsigned reg, unsigned val) {
    uint32_t v[4] = { 0x3d8, val << 16 | reg, 4, 0 };
    return wl_ioctl(102, v, sizeof(v), 1);
}
static int rad_rd(unsigned reg) {
    uint32_t v[4] = { 0x3d8, reg, 2, 0 }, r[4] = { 0x3d8, 0, 4, 0 };
    if (wl_ioctl(102, v, sizeof(v), 1) < 0 || wl_ioctl(101, r, sizeof(r), 0) < 0) return -1;
    return (r[1] & 0xffff) == reg ? (int)(r[1] >> 16) : -1;
}
static struct { unsigned reg; int val; } RC[] = { {0x82f,0},{0x893,0},{0x90f,0},{0x997,0},{0x829,0},{0x859,0},
                                                  {0x840,0},{0x832,0},{0x876,0},{0x83f,0},{0x880,0} };
#define NRC (sizeof(RC) / sizeof(RC[0]))
static int *rc(unsigned reg) { size_t i = 0; while (RC[i].reg != reg) i++; return &RC[i].val; }
static int rmod(unsigned reg, int mask, int val) { int *c = rc(reg); *c = (*c & ~mask) | val; return rad_wr(reg, *c); }
/* Returns 0 once the synthesizer has locked on the new frequency. */
static int lo_state = 0;    /* last calibration status, 1 = locked */
static int lo_ready = 0;    /* cleared when the firmware has retuned and rewritten the registers */
static int set_lo(double mhz) {
    int ready = lo_ready, e = 0, ok = 0;
    if (mhz < 5500 || mhz > 5940) return -1;
    uint32_t n = (uint32_t)(mhz * 4 / 3 / 74.8 * 1048576 + 0.5);   /* synthesizer runs at 4/3 of the tuned frequency */
    double d = mhz - 5825;
    if (!ready) for (size_t i = 0; i < NRC; i++) if ((RC[i].val = rad_rd(RC[i].reg)) < 0) return -1;
    e |= rmod(0x82f, 0x1fff, (int)(mhz + 0.5)) | rad_wr(0x854, n & 0xffff) | rad_wr(0x855, n >> 16);
    if (!ready) {
        /* loop trims: they change by only 1-3 % over the whole band, so set them once */
        e |= rmod(0x893, 0xff, (int)(64.5 + d * .012));
        e |= rad_wr(0x88e, (unsigned)(239.5 - d * .0424) << 8 | (unsigned)(224.5 - d * .036));
        e |= rad_wr(0x88f, (unsigned)(224.5 - d * .036) << 8 | (unsigned)(229.5 - d * .0424));
        e |= rmod(0x90f, 1, 1) | rmod(0x997, 0x12, 0x12) | rmod(0x829, 0x10, 0x10) | rmod(0x859, 4, 4);
        e |= rmod(0x832, 0xf41, 0xf41) | rmod(0x876, 0x7ff, 0);
        if (*rc(0x880) & 0x100) e |= rmod(0x880, 0x80, 0x80);
        e |= rmod(0x840, 1, 1) | rmod(0x859, 1, 1);     /* calibration clock: stays on while hopping */
    }
    e |= rmod(0x832, 0x80, 0) | rmod(0x832, 0x80, 0x80) | rmod(0x83f, 1, 0) | rmod(0x83f, 1, 1);
    if (e) return -1;
    for (int i = 0; i < 5 && !ok; i++) { lo_state = rad_rd(0x851); ok = lo_state >= 0 && (lo_state & 1); }
    if (lo_state & 4) ok = 0;        /* calibration failed: not on frequency */
    lo_ready = 1;
    return ok ? 0 : -1;
}

static int s13(uint32_t v) { return (int)((v & 0x1fff) ^ 0x1000) - 0x1000; }

/* spec:centreMHz:rateMsps:f1,f2,...  -> lines "us spec dB dB ... peak" ; dB relative to full scale */
static int bands(int argc, char **argv, int us, double secs, int half, int deaf) {
    static unsigned char buf[8192]; static uint32_t w[65536]; float win[256];
    for (int i = 0; i < 256; i++) win[i] = 0.5f - 0.5f * (float)cos(2 * M_PI * i / 256);
    long long end = mono_us() + (long long)(secs * 1e6);
    int first = 1;
    while (mono_us() < end) for (int s = 0; s < argc; s++) {
        unsigned spec; double centre, fs; char fl[128];
        if (sscanf(argv[s], "%i:%lf:%lf:%127s", (int *)&spec, &centre, &fs, fl) != 4) return 2;
        static unsigned cur = 0; static double lo = 0;
        double grid = 5000 + 5 * (spec & 0xff);
        if (spec != cur || first) {
            memset(buf, 0, 64); memcpy(buf, "chanspec", 9); memcpy(buf + 9, &spec, 4);
            if (wl_ioctl(WLC_SET_VAR, buf, 13, 1) < 0) { printf("err tune %x %s\n", spec, strerror(errno)); return 1; }
        }
        if (spec != cur || first) {   /* setting the channel it is already on does not retune, so look */
            int m = first ? rad_rd(0x82f) : 0;
            cur = spec; lo = first ? (m < 0 ? 0 : m & 0x1fff) : grid; lo_ready = 0;
        }
        first = 0;
        long long t = mono_us();
        static long long fresh = 0;      /* in case the firmware retunes behind our back */
        if (t - fresh > 5000000) { fresh = t; lo_ready = 0; if (centre != grid) lo = 0; }
        if (centre != lo) {      /* tuner moved off the Wi-Fi channel */
            if (set_lo(centre) < 0) { printf("%lld %x err lo %g status %x\n", t, spec, centre, lo_state); fflush(stdout); lo = 0; usleep(2000); continue; }
            lo = centre; t = mono_us();
        }
        unsigned char in[48] = { 0 }; int32_t cores = 3; uint16_t ver = 2, len = 48, mode = 4, tmo = 1000; uint32_t pre = 1, post = us - 1;
        in[0] = 10; memcpy(in + 4, &cores, 4); memcpy(in + 8, &ver, 2); memcpy(in + 10, &len, 2);
        memcpy(in + 14, &tmo, 2); memcpy(in + 16, &mode, 2); memcpy(in + 20, &pre, 4); memcpy(in + 24, &post, 4);
        in[30] = (unsigned char)deaf;
        memset(buf, 0, 2048); memcpy(buf, "sample_collect", 15); memcpy(buf + 15, in, 48);
        if (wl_ioctl(WLC_GET_VAR, buf, 2048, 0) < 0) { printf("%lld %x err collect %s\n", t, spec, strerror(errno)); continue; }
        size_t n = 0;
        for (int r = 0; r < 200 && n < 65536 - 2048; r++) {
            uint16_t h[6] = { 1, 12, 0, 8000, 0, 0 };
            memset(buf, 0, 64); memcpy(buf, "sample_data", 12); memcpy(buf + 12, h, 12);
            if (wl_ioctl(WLC_GET_VAR, buf, 8192, 0) < 0) { printf("%lld %x err data %s\n", t, spec, strerror(errno)); n = 0; break; }
            uint16_t ln; uint32_t fg; memcpy(&ln, buf + 6, 2); memcpy(&fg, buf + 8, 4);
            if (ln > 8000) ln = 8000;
            memcpy(w + n, buf + 12, ln); n += ln / 4;
            if (!ln || !(fg & 0x100)) break;
        }
        if (n < 256) { printf("%lld %x short %zu\n", t, spec, n); continue; }
        static float P[256]; memset(P, 0, sizeof(P)); int k = 0, pk = 0, flat = 0;
        for (size_t o = 0; o + 256 <= n; o += 128, k++) {
            float re[256], im[256];
            for (int i = 0; i < 256; i++) {
                int a = s13(w[o + i]), b = s13(w[o + i] >> 16);
                if (abs(a) > pk) pk = abs(a);
                if (abs(b) > pk) pk = abs(b);
                re[i] = a * win[i]; im[i] = b * win[i];
            }
            fft256(re, im); for (int i = 0; i < 256; i++) P[i] += re[i] * re[i] + im[i] * im[i];
        }
        for (size_t i = 1; i < n; i++) flat += w[i] == w[i - 1];
        printf("%lld %x@%g", t, spec, centre);
        for (char *p = strtok(fl, ","); p; p = strtok(NULL, ",")) {
            double c = atof(p) - centre, sum = 0; int m = 0;
            for (int i = 0; i < 256; i++) {
                double q = (i < 128 ? i : i - 256) * fs / 256;
                if (fabs(q - c) <= half) { sum += P[i]; m++; }
            }
            /* mean square per sample in the band, 0 dB = full-scale 13-bit complex */
            printf(" %.1f", m ? 10 * log10(sum / k / 256 / 96 / (4096.0 * 4096.0) + 1e-12) : -99.0);
        }
        printf(" %d %s\n", pk, flat * 2 > (int)n ? "STALE" : "ok"); fflush(stdout);
    }
    return 0;
}
int main(int argc, char **argv) {
    int a = 1;
    if (argc >= 3 && strcmp(argv[1], "-i") == 0) {
        strncpy(g_if, argv[2], IFNAMSIZ - 1);
        a = 3;
    }
    if (a >= argc) { usage(); return 2; }
    const char *cmd = argv[a++];
    int rc;

    if (!strcmp(cmd, "magic") || !strcmp(cmd, "ver")) {
        int32_t v = 0;
        rc = wl_ioctl(!strcmp(cmd, "magic") ? WLC_GET_MAGIC : WLC_GET_VERSION,
                      &v, sizeof(v), 0);
        if (rc < 0) { fprintf(stderr, "ioctl err: %s\n", strerror(errno)); return 1; }
        printf("0x%08x (%d)\n", (uint32_t)v, v);
        return 0;
    }
    if (!strcmp(cmd, "up") || !strcmp(cmd, "down")) {
        rc = wl_ioctl(!strcmp(cmd, "up") ? WLC_UP : WLC_DOWN, NULL, 0, 1);
        if (rc < 0) { fprintf(stderr, "ioctl err: %s\n", strerror(errno)); return 1; }
        printf("ok\n"); return 0;
    }
    if (!strcmp(cmd, "rssi")) {
        int32_t sv[2] = {0, 0}; /* scb_val_t: val + ea (unused for self) */
        rc = wl_ioctl(WLC_GET_RSSI, sv, sizeof(sv), 0);
        if (rc < 0) { fprintf(stderr, "ioctl err: %s\n", strerror(errno)); return 1; }
        printf("%d\n", sv[0]);
        return 0;
    }
    if (!strcmp(cmd, "getint") && a < argc) {
        int32_t v = 0;
        if (var_get(argv[a], &v, sizeof(v)) < 0) { fprintf(stderr, "err: %s\n", strerror(errno)); return 1; }
        printf("%d (0x%08x)\n", v, (uint32_t)v); return 0;
    }
    if (!strcmp(cmd, "gethex") && a + 1 < argc) {
        int len = atoi(argv[a + 1]);
        unsigned char out[8192];
        if (len <= 0 || len > (int)sizeof(out)) { fprintf(stderr, "bad len\n"); return 2; }
        if (var_get(argv[a], out, len) < 0) { fprintf(stderr, "err: %s\n", strerror(errno)); return 1; }
        hexdump(out, len); return 0;
    }
    if (!strcmp(cmd, "setint") && a + 1 < argc) {
        int32_t v = (int32_t)strtol(argv[a + 1], NULL, 0);
        if (var_set(argv[a], &v, sizeof(v)) < 0) { fprintf(stderr, "err: %s\n", strerror(errno)); return 1; }
        printf("ok\n"); return 0;
    }
    if (!strcmp(cmd, "setstr") && a + 1 < argc) {
        if (var_set(argv[a], argv[a + 1], (int)strlen(argv[a + 1]) + 1) < 0) { fprintf(stderr, "err: %s\n", strerror(errno)); return 1; }
        printf("ok\n"); return 0;
    }
    if (!strcmp(cmd, "cmdgetint") && a + 1 < argc) {
        int c = (int)strtol(argv[a], NULL, 0), len = atoi(argv[a + 1]);
        unsigned char out[8192]; if (len <= 0 || len > (int)sizeof(out)) len = 4;
        memset(out, 0, len);
        if (wl_ioctl(c, out, len, 0) < 0) { fprintf(stderr, "err: %s\n", strerror(errno)); return 1; }
        printf("%d (0x%08x)\n", *(int32_t*)out, *(uint32_t*)out); return 0;
    }
    if (!strcmp(cmd, "cmdsetint") && a + 1 < argc) {
        int c = (int)strtol(argv[a], NULL, 0); int32_t v = (int32_t)strtol(argv[a + 1], NULL, 0);
        if (wl_ioctl(c, &v, sizeof(v), 1) < 0) { fprintf(stderr, "err: %s\n", strerror(errno)); return 1; }
        printf("ok\n"); return 0;
    }
    if (!strcmp(cmd, "cmdvoid") && a < argc) {
        int c = (int)strtol(argv[a], NULL, 0);
        if (wl_ioctl(c, NULL, 0, 1) < 0) { fprintf(stderr, "err: %s\n", strerror(errno)); return 1; }
        printf("ok\n"); return 0;
    }
    if (!strcmp(cmd, "pollint") && a + 2 < argc) {
        const char *iv = argv[a]; int count = atoi(argv[a + 1]); int du = atoi(argv[a + 2]);
        for (int i = 0; i < count; i++) {
            int32_t v = 0; long long t = mono_us();
            if (var_get(iv, &v, sizeof(v)) < 0) { fprintf(stderr, "err: %s\n", strerror(errno)); return 1; }
            printf("%lld %d\n", t, v);
            if (du > 0) usleep(du);
        }
        return 0;
    }
    if (!strcmp(cmd, "pollhex") && a + 3 < argc) {
        const char *iv = argv[a]; int len = atoi(argv[a + 1]);
        int count = atoi(argv[a + 2]); int du = atoi(argv[a + 3]);
        unsigned char out[2048]; if (len <= 0 || len > (int)sizeof(out)) return 2;
        for (int i = 0; i < count; i++) {
            long long t = mono_us();
            if (var_get(iv, out, len) < 0) { fprintf(stderr, "err: %s\n", strerror(errno)); return 1; }
            printf("%lld ", t); hexdump(out, len);
            if (du > 0) usleep(du);
        }
        return 0;
    }
    if (!strcmp(cmd, "setio") && a + 1 < argc) {
        unsigned char in[8192];
        int n = parsehex(argv[a + 1], in, sizeof(in));
        if (var_set(argv[a], in, n) < 0) { fprintf(stderr, "err: %s\n", strerror(errno)); return 1; }
        printf("ok\n"); return 0;
    }
    if (!strcmp(cmd, "getio") && a + 2 < argc) {
        const char *iv = argv[a]; unsigned char in[8192];
        int inlen = parsehex(argv[a + 1], in, sizeof(in));
        int outlen = atoi(argv[a + 2]);
        char buf[8192]; size_t nn = strlen(iv) + 1;
        if (nn + inlen > sizeof(buf)) { fprintf(stderr, "too big\n"); return 2; }
        if (outlen <= 0 || outlen > (int)sizeof(buf)) outlen = 256;
        memset(buf, 0, sizeof(buf));
        memcpy(buf, iv, nn);
        if (inlen) memcpy(buf + nn, in, inlen);
        if (wl_ioctl(WLC_GET_VAR, buf, (int)sizeof(buf), 0) < 0) { fprintf(stderr, "err: %s\n", strerror(errno)); return 1; }
        hexdump((unsigned char *)buf, outlen); return 0;
    }
    if (!strcmp(cmd, "pollio") && a + 4 < argc) {
        /* iovar inhex outlen count delay_us : re-sends input each read */
        const char *iv = argv[a]; unsigned char in[4096];
        int inlen = parsehex(argv[a + 1], in, sizeof(in));
        int outlen = atoi(argv[a + 2]);
        int count = atoi(argv[a + 3]); int du = atoi(argv[a + 4]);
        size_t nn = strlen(iv) + 1;
        unsigned char out[4096];
        if (outlen <= 0 || outlen > (int)sizeof(out)) return 2;
        for (int i = 0; i < count; i++) {
            char buf[8192];
            memset(buf, 0, sizeof(buf));
            memcpy(buf, iv, nn);
            if (inlen) memcpy(buf + nn, in, inlen);
            long long t = mono_us();
            if (wl_ioctl(WLC_GET_VAR, buf, (int)sizeof(buf), 0) < 0) { fprintf(stderr, "err: %s\n", strerror(errno)); return 1; }
            printf("%lld ", t);
            for (int k = 0; k < outlen; k++) printf("%02x", (unsigned char)buf[k]);
            printf("\n");
            if (fflush(stdout) != 0) return 1; /* reader went away */
            if (du > 0) usleep(du);
        }
        return 0;
    }
    if (!strcmp(cmd, "memrd") && a + 2 < argc) {
        /* addr len file : copy chip memory (read-only map of PCIe BAR1). An ioctl
         * before every 1 KB keeps the link awake; a read on a sleeping link can
         * crash the phone. */
        uint32_t ad = (uint32_t)strtoul(argv[a], NULL, 0), len = (uint32_t)strtoul(argv[a + 1], NULL, 0);
        if ((ad | len) & 3 || ad >= 0x400000 || len > 0x400000 - ad) { fprintf(stderr, "bad range\n"); return 2; }
        int fd = open("/sys/bus/pci/devices/0000:01:00.0/resource2", O_RDONLY | O_SYNC);
        if (fd < 0) { perror("open"); return 1; }
        volatile uint32_t *m = mmap(NULL, 0x400000, PROT_READ, MAP_SHARED, fd, 0);
        if (m == MAP_FAILED) { perror("mmap"); return 1; }
        FILE *o = fopen(argv[a + 2], "wb"); if (!o) { perror("out"); return 1; }
        for (uint32_t i = 0; i < len; i += 4) {
            int32_t v = 0;
            if (!(i & 1023) && wl_ioctl(WLC_GET_MAGIC, &v, sizeof(v), 0) < 0) { fprintf(stderr, "chip stopped at %x\n", ad + i); fclose(o); return 1; }
            uint32_t w = m[(ad + i) / 4]; fwrite(&w, 4, 1, o);
        }
        fclose(o); printf("ok %u\n", len); return 0;
    }
    if (!strcmp(cmd, "mac") && a < argc) {
        /* off/size[=val] ... : MAC core registers via WLC_R_REG (101) / WLC_W_REG (102) */
        for (; a < argc; a++) {
            char *e; uint32_t v[4] = { 0, 0, 4, 0 };
            v[0] = (uint32_t)strtoul(argv[a], &e, 0);
            if (*e == '/') v[2] = (uint32_t)strtoul(e + 1, &e, 0);
            int set = *e == '='; if (set) v[1] = (uint32_t)strtoul(e + 1, NULL, 0);
            if (wl_ioctl(set ? 102 : 101, v, sizeof(v), set) < 0) printf("%s err %s\n", argv[a], strerror(errno));
            else if (!set) printf("%x %x\n", (unsigned)strtoul(argv[a], NULL, 0), v[1]);
        }
        return 0;
    }
    if (!strcmp(cmd, "bands") && a + 4 < argc) {
        /* us secs halfwidthMHz deaf spec:centre:rate:f1,f2 ... */
        int us = atoi(argv[a]); if (us < 2 || us > 100) return 2;
        return bands(argc - a - 4, argv + a + 4, us, atof(argv[a + 1]), atoi(argv[a + 2]), atoi(argv[a + 3]) != 0);
    }
    if (!strcmp(cmd, "phyrd") && a < argc) {
        /* reg... : read PHY registers through WLC_GET_PHYREG (94) */
        for (; a < argc; a++) {
            int32_t v[2] = { (int32_t)strtol(argv[a], NULL, 0), 0 };
            int32_t reg = v[0];
            if (wl_ioctl(94, v, sizeof(v), 0) < 0) { printf("%x err %s\n", reg, strerror(errno)); continue; }
            printf("%x %x %x\n", reg, (unsigned)v[0], (unsigned)v[1]);
        }
        return 0;
    }
    if (!strcmp(cmd, "phywr") && a + 1 < argc) {
        /* reg val : write one PHY register through WLC_SET_PHYREG (95) */
        uint32_t v = (uint32_t)(strtoul(argv[a], NULL, 0) & 0xffff) | (uint32_t)(strtoul(argv[a + 1], NULL, 0) << 16);
        if (wl_ioctl(95, &v, sizeof(v), 1) < 0) { printf("err %s\n", strerror(errno)); return 1; }
        printf("ok\n"); return 0;
    }
    if (!strcmp(cmd, "iq") && a + 3 < argc) {
        /* argshex readlen maxreads captures : sample_collect, then sample_data
         * until the firmware says there is no more. Stops at the first error. */
        unsigned char in[256]; static unsigned char buf[8192];
        int inlen = parsehex(argv[a], in, sizeof(in));
        int rl = atoi(argv[a + 1]), maxr = atoi(argv[a + 2]), caps = atoi(argv[a + 3]);
        if (rl < 64 || rl > (int)sizeof(buf)) return 2;
        /* Bytes wanted per read, header included. Must not be 0: the firmware
         * subtracts the header size and would then write without any limit. */
        int req = a + 4 < argc ? atoi(argv[a + 4]) : rl - 64;
        if (req < 16 || req > rl - 64) return 2;
        /* Each read is limited by req above, so long captures come back in pieces.
         * Other core masks hang the firmware, and only modes 0,1,2,4 are known safe. */
        uint32_t pre = 0, post = 0; int32_t cores = 0; uint16_t mode = 0;
        if (inlen >= 48) {
            memcpy(&pre, in + 20, 4); memcpy(&post, in + 24, 4);
            memcpy(&cores, in + 4, 4); memcpy(&mode, in + 16, 2);
        }
        if (inlen < 48 || pre > 100 || post > 100 || pre + post == 0 || cores != 3 ||
            !(mode <= 2 || mode == 4)) {
            fprintf(stderr, "refused: unsafe capture settings\n"); return 2;
        }
        for (int c = 0; c < caps; c++) {
            long long t = mono_us();
            memset(buf, 0, sizeof(buf));
            memcpy(buf, "sample_collect", 15); memcpy(buf + 15, in, inlen);
            if (wl_ioctl(WLC_GET_VAR, buf, rl, 0) < 0) { printf("%lld C err %s\n", t, strerror(errno)); continue; }
            printf("%lld H ", t); hexdump(buf, 92);
            for (int r = 0; r < maxr; r++) {
                uint16_t h[6] = { 1, 12, 0, (uint16_t)req, 0, 0 };
                memset(buf, 0, sizeof(buf));
                memcpy(buf, "sample_data", 12); memcpy(buf + 12, h, 12);
                if (wl_ioctl(WLC_GET_VAR, buf, rl, 0) < 0) { printf("%lld D err %s\n", mono_us(), strerror(errno)); return 1; }
                uint16_t tag, ln; uint32_t fl;
                memcpy(&tag, buf + 4, 2); memcpy(&ln, buf + 6, 2); memcpy(&fl, buf + 8, 4);
                int n = 12 + ln; if (n > rl) n = rl;
                printf("%lld D ", mono_us()); hexdump(buf, n);
                if (ln == 0 || !(fl & 0x100)) break;
            }
        }
        return 0;
    }
    usage();
    return 2;
}
