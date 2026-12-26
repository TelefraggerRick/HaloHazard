// SPDX-License-Identifier: GPL-2.0-only
// HaloHazard C ABI for single-card RTL8812BU / RTL8822BU / RTL8812CU / RTL8812EU analog FPV RF timing.
#pragma once

#include <stdint.h>

#ifdef _WIN32
#define HALOSDR_API __declspec(dllexport)
#else
#define HALOSDR_API __attribute__((visibility("default")))
#endif

#ifdef __cplusplus
extern "C" {
#endif

typedef struct HaloEngine HaloEngine;

// Antenna combination modes across dual RX chains (Path A & Path B)
enum HaloAntennaMode {
  HALO_ANT_MAX  = 0, // max(dBFS_A, dBFS_B) — best against polarization/banking nulls
  HALO_ANT_MEAN = 1, // 10*log10(0.5*(pw_A + pw_B)) — true linear power average
  HALO_ANT_A    = 2, // Antenna path A only
  HALO_ANT_B    = 3, // Antenna path B only
};

typedef struct HaloChannelReading {
  double   freq_hz;           // Pilot requested frequency in Hz (e.g. 5806e6)
  float    dbfs_a;            // Latest Path A level in dBFS (-80..0)
  float    dbfs_b;            // Latest Path B level in dBFS (-80..0)
  float    dbfs_combined;     // Combined level according to HaloAntennaMode
  float    peak_dbfs;         // Highest combined dBFS seen since previous poll
  float    peak_age_ms;       // Milliseconds ago when peak_dbfs occurred
  float    nadir_dbfs;        // Lowest combined dBFS seen since previous poll
  float    nadir_age_ms;      // Milliseconds ago when nadir_dbfs occurred
  float    clip_ratio;        // Fraction of 12-bit ADC samples clipping (|I|>=2040 or |Q|>=2040)
  uint32_t sample_count;      // Number of DSP energy measurements accumulated since previous poll
  float    last_update_age_ms;// Milliseconds since this frequency was last measured
} HaloChannelReading;

typedef struct HaloStatus {
  int32_t  state;             // 0=Closed, 1=Opening, 2=Starting, 3=Streaming, 4=Lost, 5=Error
  int32_t  superspeed;        // 1 if connected at USB 3 SuperSpeed, 0 if USB 2
  int32_t  active_windows;    // Number of RF windows needed to cover all active pilot frequencies
  int32_t  current_window;    // Index of currently tuned window
  double   centre_hz;         // Hardware LO centre frequency (Hz)
  double   fs_hz;             // Current ADC sample rate (Hz)
  double   gain_db;           // Current gain setting (dB; -20..49.4)
  int32_t  agc;               // 1 if hardware AGC enabled, 0 if fixed IGI gain
  int32_t  igi;               // Current 7-bit Realtek IGI register value (0x1C..0x65)
  uint64_t banks;             // Total 64 KiB IQ banks processed
  uint64_t restarts;          // Stream restarts
  uint64_t drops;             // Mid-stream bank drops
  float    suggested_gain_db; // Suggested fixed gain_db to put 99th-pct gate peak at -8 dBFS
  char     chip[32];          // Chip name (e.g. "RTL8822BU")
  char     error[192];        // Latest error/fault description if any
} HaloStatus;

// Enumerate supported USB Wi-Fi SDR adapters into a JSON array string.
// Returns number of adapters found (>= 0), or < 0 on error.
HALOSDR_API int halo_list_adapters(char *json_buf, int buf_len);

// Ask any USB-2 enumerated RTL8812BU/8822BU adapters on USB-3 ports to switch to SuperSpeed.
// Returns count of adapters requested to switch.
HALOSDR_API int halo_request_usb3_all(char *log_buf, int buf_len);

// Open an adapter (bus < 0 and empty/null port opens first available supported adapter).
// On error, writes message into err_buf and returns NULL.
HALOSDR_API HaloEngine *halo_open(int bus, const char *port, double initial_gain_db, int agc,
                                  char *err_buf, int err_len);

// Close and free an opened HaloEngine.
HALOSDR_API void halo_close(HaloEngine *eng);

// Configure the list of active pilot frequencies in Hz (0..16 frequencies).
// Automatically clusters neighboring channels into 20/40/80 MHz windows so single-card hopping is minimized.
HALOSDR_API int halo_set_frequencies(HaloEngine *eng, const double *freqs_hz, int count);

// Update gain_db (-20.0 .. 49.4 dB) and agc (0 = fixed IGI gain, 1 = hardware AGC).
// On RTL8822B continuous streams, fixed gain updates live on-the-fly in ~1.2 ms without stream restart.
HALOSDR_API void halo_set_gain(HaloEngine *eng, double gain_db, int agc);

// Configure antenna combining mode (HaloAntennaMode), multi-window dwell_ms (default 18 ms),
// and maximum single-window span in MHz (default 74.0 MHz).
HALOSDR_API void halo_set_options(HaloEngine *eng, int antenna_mode, int dwell_ms, double max_span_mhz);

// Read latest energy & peak/nadir metrics for each configured frequency (resets per-poll peak/nadir accumulators).
// Returns number of channel readings written.
HALOSDR_API int halo_read_channels(HaloEngine *eng, HaloChannelReading *out_readings, int max_count);

// Get adapter & DSP engine status.
HALOSDR_API int halo_get_status(HaloEngine *eng, HaloStatus *out_status);

// Get latest 1024-bin averaged FFT spectrum (dBFS, fftshifted from -fs/2 to +fs/2 around *centre_hz).
// Returns number of bins written (1024), or 0 if no spectrum frame is ready yet.
HALOSDR_API int halo_get_spectrum(HaloEngine *eng, double *centre_hz, double *fs_hz,
                                  float *bins_db, int max_bins);

#ifdef __cplusplus
}
#endif
