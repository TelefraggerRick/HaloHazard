// SPDX-License-Identifier: GPL-2.0-only
#include "halosdr_api.h"

#include <libusb.h>

#include <algorithm>
#include <atomic>
#include <chrono>
#include <cmath>
#include <complex>
#include <condition_variable>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <deque>
#include <memory>
#include <mutex>
#include <sstream>
#include <string>
#include <thread>
#include <vector>

#include "logger.h"
#include "receiver.h"
#include "stream88xx.h"
#include "usbmode.h"

#ifndef M_PI
#define M_PI 3.14159265358979323846
#endif

namespace {

#ifdef _WIN32
struct WinUsbRawIoInit {
  WinUsbRawIoInit() {
    if (!std::getenv("LIBUSB_WINUSB_RAW_IO")) {
      _putenv("LIBUSB_WINUSB_RAW_IO=0x84");
    }
  }
} g_winusb_raw_io_init;
#endif

using clk = std::chrono::steady_clock;
using cf = std::complex<float>;

double now_s() {
  return std::chrono::duration<double>(clk::now().time_since_epoch()).count();
}

void copy_str(char *dst, int cap, const std::string &src) {
  if (!dst || cap <= 0) return;
  const size_t n = std::min<size_t>(static_cast<size_t>(cap - 1), src.size());
  std::memcpy(dst, src.data(), n);
  dst[n] = '\0';
}

const char *friendly_adapter_name(uint16_t vid, uint16_t pid) {
  if (vid == 0x2357 && pid == 0x0115) return "TP-Link Archer T4U v3 (RTL8822BU)";
  if (vid == 0x2357 && pid == 0x012d) return "TP-Link Archer T3U (RTL8822BU)";
  if (vid == 0x2357 && pid == 0x0138) return "TP-Link Archer T3U Plus (RTL8822BU)";
  if (vid == 0x0bda && pid == 0xb812) return "Realtek RTL8812BU / RTL8822BU";
  if (vid == 0x0bda && pid == 0xb82c) return "Realtek RTL8822BU";
  if (vid == 0x0bda && pid == 0xc812) return "Realtek RTL8812CU / RTL8822CU";
  if (vid == 0x0bda && pid == 0xa81a) return "Realtek RTL8812EU / RTL8822EU";
  if (vid == 0x0b05) return "ASUS AC1300 (RTL8822BU)";
  if (vid == 0x7392) return "Edimax AC1200/AC1300 (RTL8822BU)";
  return "RTL88x2U Wi-Fi SDR";
}

// Fast in-place radix-2 Cooley-Tukey FFT (N must be a power of 2, e.g. 1024).
void fft_inplace(cf *a, int n) {
  for (int i = 1, j = 0; i < n; i++) {
    int bit = n >> 1;
    for (; j & bit; bit >>= 1) j ^= bit;
    j ^= bit;
    if (i < j) std::swap(a[i], a[j]);
  }
  for (int len = 2; len <= n; len <<= 1) {
    const double ang = -2.0 * M_PI / len;
    const cf wlen(static_cast<float>(std::cos(ang)), static_cast<float>(std::sin(ang)));
    for (int i = 0; i < n; i += len) {
      cf w(1.0f, 0.0f);
      for (int j = 0; j < len / 2; j++) {
        const cf u = a[i + j];
        const cf v = a[i + j + len / 2] * w;
        a[i + j] = u + v;
        a[i + j + len / 2] = u - v;
        w *= wlen;
      }
    }
  }
}

// Offset hardware LO centre ~4..6 MHz beside a single pilot carrier so the chip's DC notch never attenuates it.
double offset_centre_5mhz(double hz, double fs) {
  const double aim = fs >= 40e6 ? 6e6 : 4e6;
  const double c0 = std::round(hz / 5e6) * 5e6;
  double best = c0, err = 1e18;
  for (int k = -3; k <= 3; k++) {
    const double c = c0 + k * 5e6;
    const double e = std::fabs(std::fabs(hz - c) - aim);
    if (e < err) {
      err = e;
      best = c;
    }
  }
  return best;
}

struct RfWindow {
  std::vector<int> ch_indices; // indices into requested freqs_hz
  double req_freq = 5800e6;
  double hw_centre_hint = 0;
  int rate_sel = 2;            // 2=20MS/s, 1=40MS/s, 0=80MS/s gapped
  bool allow_gapped = false;
};

struct ChannelAccum {
  double freq_hz = 0;
  float dbfs_a = -90.0f;
  float dbfs_b = -90.0f;
  float dbfs_combined = -90.0f;
  float peak_dbfs = -90.0f;
  double peak_t = 0;
  float nadir_dbfs = 10.0f;
  double nadir_t = 0;
  float clip_ratio = 0.0f;
  uint32_t sample_count = 0;
  double last_update_t = 0;
  bool initialized = false;
};

// What a channel this many MHz from the centre of an 80 MS/s window loses in the receive filter. Measured with a
// video transmitter on an Archer T4U v3; the filter also ripples by about 1.5 dB, which is left alone.
float edge_loss_db(double mhz) {
  static const float at[][2] = {{0, 0}, {28, 0}, {31, 1.6f}, {34, 1.6f}, {37, 3.7f}, {40, 5.8f}};
  for (int i = 1; i < 6; i++)
    if (mhz <= at[i][0])
      return at[i - 1][1] + (at[i][1] - at[i - 1][1]) * (static_cast<float>(mhz) - at[i - 1][0]) / (at[i][0] - at[i - 1][0]);
  return at[5][1];
}

struct QueuedBank {
  std::vector<uint8_t> data;
  uint64_t seq = 0;
  uint32_t gen = 0;
  double fs = 0;
  double centre_hz = 0;
  bool cu = false;
  double t_s = 0;
};

} // namespace

struct HaloEngine {
  Logger_t log;
  std::unique_ptr<wsdr::Receiver> rx;
  uint16_t model_pid = wsdr::kPid8812bu;

  mutable std::mutex cfg_m;
  std::vector<double> freqs_hz;
  std::vector<RfWindow> windows;
  uint64_t plan_epoch = 1;
  double gain_db = 12.0; // Default 12 dB (IGI ~0x43): tailored for <=250 mW analog VTX gate passes without ADC clipping
  bool agc = false;
  int antenna_mode = HALO_ANT_MAX;
  int dwell_ms = 18;
  double max_span_mhz = 74.0;

  mutable std::mutex data_m;
  std::vector<ChannelAccum> channels;
  std::deque<std::pair<double, float>> gain_hist; // (t_s, max_dbfs) over last 20s for suggest_gain()
  double sp_centre_hz = 0;
  double sp_fs_hz = 0;
  std::vector<float> sp_db;

  std::mutex q_m;
  std::condition_variable q_cv;
  std::deque<QueuedBank> q;
  std::vector<std::vector<uint8_t>> pool;
  static constexpr size_t kMaxQueue = 48;

  std::atomic<bool> stop_flag{false};
  std::atomic<int> cur_win_idx{0};
  std::atomic<uint64_t> total_banks{0};
  std::thread dsp_thread;

  void rebuild_windows_locked() {
    windows.clear();
    const int n = static_cast<int>(freqs_hz.size());
    channels.assign(n, ChannelAccum{});
    for (int i = 0; i < n; i++) {
      channels[i].freq_hz = freqs_hz[i];
    }
    if (n == 0) {
      plan_epoch++;
      return;
    }

    // Collect valid (>0 Hz) channel indices sorted by frequency
    std::vector<int> order;
    for (int i = 0; i < n; i++) {
      if (freqs_hz[i] >= 2400e6 && freqs_hz[i] <= 6200e6) {
        order.push_back(i);
      }
    }
    std::sort(order.begin(), order.end(), [&](int a, int b) { return freqs_hz[a] < freqs_hz[b]; });
    if (order.empty()) {
      plan_epoch++;
      return;
    }

    const auto caps = rx->caps();
    // Max usable multi-channel span per window:
    // - 8822B supports 80 MS/s gapped (~76 MHz passband -> default 74 MHz span covers 3 adjacent Raceband channels!)
    // - 8822C/E tops out at 40 MS/s gapped (~34 MHz passband)
    const double hw_max_span_hz = (caps.cu ? 32.0 : std::clamp(max_span_mhz, 16.0, 75.0)) * 1e6;

    size_t pos = 0;
    while (pos < order.size()) {
      RfWindow w;
      const double f_lo = freqs_hz[order[pos]];
      double f_hi = f_lo;
      w.ch_indices.push_back(order[pos]);
      pos++;
      while (pos < order.size()) {
        const double cand = freqs_hz[order[pos]];
        if (cand - f_lo <= hw_max_span_hz) {
          w.ch_indices.push_back(order[pos]);
          f_hi = cand;
          pos++;
        } else {
          break;
        }
      }

      // Check if all frequencies in this window are identical (e.g. duplicate seat freq or single active pilot)
      const double span = f_hi - f_lo;
      if (span < 1e5) {
        // Single unique frequency: 20 MS/s continuous on USB 3 (or gapped 20 MS/s on USB 2), offset off DC!
        w.req_freq = f_lo;
        w.rate_sel = 2; // 20 MS/s
        w.allow_gapped = (2 < caps.min_rate_sel);
        w.hw_centre_hint = offset_centre_5mhz(f_lo, 20e6);
      } else if (span <= 30e6) {
        // Fits inside 40 MS/s (~34 MHz clean flat BW40 passband)
        const double mid = 0.5 * (f_lo + f_hi);
        w.req_freq = mid;
        w.rate_sel = 1; // 40 MS/s
        w.allow_gapped = (1 < caps.min_rate_sel);
        w.hw_centre_hint = 0;
      } else {
        // Wide multi-channel window: 80 MS/s gapped (~77 MHz BW80 passband)
        const double mid = 0.5 * (f_lo + f_hi);
        w.req_freq = mid;
        w.rate_sel = caps.cu ? 1 : 0; // 80 MS/s on 8822B
        w.allow_gapped = true;
        w.hw_centre_hint = 0;
      }
      windows.push_back(std::move(w));
    }
    // Going round several windows: all at 80 MS/s, and no lone channel on the chip's DC point
    if (windows.size() > 1) {
      for (auto &w : windows) {
        w.rate_sel = 0;
        w.allow_gapped = true;
        w.hw_centre_hint = 0;
        if (w.ch_indices.size() == 1 || freqs_hz[w.ch_indices.back()] - freqs_hz[w.ch_indices.front()] < 1e5)
          w.req_freq = freqs_hz[w.ch_indices.front()] + (w.req_freq > 5890e6 ? -15e6 : 15e6);
      }
    }
    plan_epoch++;
  }

  // One window: the receiver stays on it. More: it goes round them by itself while it streams.
  void apply_windows(const std::vector<RfWindow> &all, double g_db, bool use_agc) {
    if (all.empty()) return;
    const RfWindow &w = all.front();
    wsdr::RxSettings s;
    if (all.size() > 1)
      for (const auto &x : all) s.hops.push_back(x.req_freq);
    s.freq = w.req_freq;
    s.centre = w.hw_centre_hint;
    s.rate_sel = w.rate_sel;
    s.wide = true;
    s.agc = use_agc;
    s.gain_db = g_db;
    s.allow_gapped = w.allow_gapped;
    rx->set(s);
  }

  void on_bank(const uint8_t *b, size_t n, const wsdr::BankMeta &m) {
    const double t_s = now_s();
    std::vector<uint8_t> buf;
    {
      std::lock_guard<std::mutex> lk(q_m);
      if (!pool.empty()) {
        buf = std::move(pool.back());
        pool.pop_back();
      }
    }
    buf.assign(b, b + n);
    {
      std::lock_guard<std::mutex> lk(q_m);
      while (q.size() >= kMaxQueue) {
        pool.push_back(std::move(q.front().data));
        q.pop_front();
      }
      q.push_back(QueuedBank{std::move(buf), m.seq, m.gen, m.fs, m.centre_hz, m.cu, t_s});
    }
    total_banks.fetch_add(1, std::memory_order_relaxed);
    q_cv.notify_one();
  }

  float combine_dbfs(float da, float db, int mode) const {
    switch (mode) {
    case HALO_ANT_A: return da;
    case HALO_ANT_B: return db;
    case HALO_ANT_MEAN: {
      const double pa = std::pow(10.0, da / 10.0);
      const double pb = std::pow(10.0, db / 10.0);
      return static_cast<float>(10.0 * std::log10(0.5 * (pa + pb) + 1e-12));
    }
    case HALO_ANT_MAX:
    default:
      return std::max(da, db);
    }
  }

  void dsp_loop() {
    constexpr int kFftN = 1024;
    std::vector<float> hann(kFftN);
    double win2 = 0.0;
    for (int i = 0; i < kFftN; i++) {
      hann[i] = static_cast<float>(0.5 - 0.5 * std::cos(2.0 * M_PI * i / kFftN));
      win2 += static_cast<double>(hann[i]) * hann[i];
    }
    std::vector<cf> fa(kFftN), fb(kFftN);
    std::vector<double> sp_acc(kFftN, 0.0);
    int sp_frames = 0;
    double last_sp_t = now_s();

    uint64_t seen_epoch = 0;
    std::vector<RfWindow> local_windows;
    std::vector<double> local_freqs;
    int win_idx = 0;
    int win_banks = 0;
    int settle_banks = 0;
    double last_fft_t = 0.0;

    // Accumulators for 1..2 ms time-averaging in single-channel mode
    double single_acc_a = 0.0, single_acc_b = 0.0;
    size_t single_clips = 0, single_samples = 0;
    double single_t0 = 0.0;

    while (!stop_flag.load(std::memory_order_relaxed)) {
      // Check configuration changes
      double cur_gain = 12.0;
      bool cur_agc = false;
      int cur_ant_mode = HALO_ANT_MAX;
      int cur_dwell_ms = 18;
      bool epoch_changed = false;
      {
        std::lock_guard<std::mutex> lk(cfg_m);
        cur_gain = gain_db;
        cur_agc = agc;
        cur_ant_mode = antenna_mode;
        cur_dwell_ms = std::max(8, dwell_ms);
        if (plan_epoch != seen_epoch) {
          seen_epoch = plan_epoch;
          local_windows = windows;
          local_freqs = freqs_hz;
          epoch_changed = true;
        }
      }

      if (epoch_changed) {
        win_idx = 0;
        cur_win_idx.store(0, std::memory_order_relaxed);
        win_banks = 0;
        single_samples = 0;
        if (!local_windows.empty()) {
          settle_banks = local_windows.size() > 1 ? 0 : 6;
          apply_windows(local_windows, cur_gain, cur_agc);
        }
      }

      QueuedBank b;
      {
        std::unique_lock<std::mutex> lk(q_m);
        q_cv.wait_for(lk, std::chrono::milliseconds(15), [&] { return !q.empty() || stop_flag.load(); });
        if (stop_flag.load()) break;
        if (q.empty()) continue;
        b = std::move(q.front());
        q.pop_front();
      }

      auto recycle_bank = [&]() {
        std::lock_guard<std::mutex> lk(q_m);
        if (pool.size() < kMaxQueue) pool.push_back(std::move(b.data));
      };

      if (local_windows.empty()) {
        recycle_bank();
        continue;
      }

      // Which window is this bank from? Older banks, from before a change, match none.
      const bool hopping = local_windows.size() > 1;
      int found = -1;
      for (size_t k = 0; k < local_windows.size() && found < 0; k++) {
        const RfWindow &x = local_windows[k];
        const int width = wsdr::Receiver::width_of(
            wsdr::RxSettings{.freq = x.req_freq, .centre = x.hw_centre_hint, .rate_sel = x.rate_sel, .wide = true, .agc = cur_agc}, b.cu);
        const int ch = wsdr::Receiver::channel_for(x.hw_centre_hint > 0 ? x.hw_centre_hint : x.req_freq, width);
        if (std::fabs(b.centre_hz - wsdr::Receiver::centre_of(ch, width)) <= 1e5) found = static_cast<int>(k);
      }
      if (found < 0) {
        recycle_bank();
        continue;
      }
      win_idx = found;
      cur_win_idx.store(win_idx, std::memory_order_relaxed);
      const RfWindow &w = local_windows[win_idx];

      if (settle_banks > 0) {
        settle_banks--;
        recycle_bank();
        continue;
      }

      const size_t ns = b.data.size() / 8;
      if (ns == 0) {
        recycle_bank();
        continue;
      }
      const uint8_t *p = b.data.data();

      auto unpack_sample = [cu = b.cu](uint64_t word, int &ai, int &aq, int &bi, int &bq) {
        ai = wsdr::la_i(word);
        aq = wsdr::la_q(word);
        if (!cu) {
          // RTL8822B: Path B I=[35:24], Q=[47:36]
          bi = static_cast<int>(static_cast<int64_t>(word << 28) >> 52);
          bq = static_cast<int>(static_cast<int64_t>(word << 16) >> 52);
        } else {
          // RTL8822C/E: Path B Q=[43:32], I=[55:44]
          bq = static_cast<int>(static_cast<int64_t>(word << 20) >> 52);
          bi = static_cast<int>(static_cast<int64_t>(word << 8) >> 52);
        }
      };

      // Update live 1024-bin spectrum (~15 Hz) from first 1024 samples of periodic banks
      if (ns >= static_cast<size_t>(kFftN) && (win_banks % 4 == 0)) {
        float mean_ai = 0.0f, mean_aq = 0.0f;
        for (int i = 0; i < kFftN; i++) {
          uint64_t word;
          std::memcpy(&word, p + 8 * i, 8);
          int ai, aq, bi, bq;
          unpack_sample(word, ai, aq, bi, bq);
          mean_ai += static_cast<float>(ai);
          mean_aq += static_cast<float>(aq);
          fa[i] = cf(static_cast<float>(ai), static_cast<float>(aq));
        }
        mean_ai /= kFftN;
        mean_aq /= kFftN;
        const cf dc(mean_ai, mean_aq);
        for (int i = 0; i < kFftN; i++) {
          fa[i] = (fa[i] - dc) * hann[i];
        }
        fft_inplace(fa.data(), kFftN);
        for (int i = 0; i < kFftN; i++) {
          sp_acc[i] += std::norm(fa[i]);
        }
        sp_frames++;
        if (b.t_s - last_sp_t >= 0.065 && sp_frames > 0) {
          constexpr double kFullScale = 2048.0;
          const double ref = std::pow(kFullScale * kFftN / 2.0, 2.0) * sp_frames;
          std::vector<float> db_out(kFftN);
          for (int k = 0; k < kFftN; k++) {
            const double val = sp_acc[(k + kFftN / 2) % kFftN] / ref;
            db_out[k] = static_cast<float>(10.0 * std::log10(val + 1e-15));
          }
          std::fill(sp_acc.begin(), sp_acc.end(), 0.0);
          sp_frames = 0;
          last_sp_t = b.t_s;
          std::lock_guard<std::mutex> dlk(data_m);
          sp_centre_hz = b.centre_hz;
          sp_fs_hz = b.fs;
          sp_db = std::move(db_out);
        }
      }

      constexpr double kFs2 = 2048.0 * 2048.0; // 12-bit signed ADC [-2048..2047]
      auto to_dbfs = [&](double mean_pw) -> float {
        return static_cast<float>(10.0 * std::log10(mean_pw / kFs2 + 1e-12));
      };

      auto record_channel_measurement = [&](int ch_idx, float da, float db, float clip_frac, double meas_t) {
        const float comb = combine_dbfs(da, db, cur_ant_mode);
        std::lock_guard<std::mutex> dlk(data_m);
        if (plan_epoch != seen_epoch) return; // the channel list has changed: this bank was for the old one
        if (ch_idx < 0 || ch_idx >= static_cast<int>(channels.size())) return;
        auto &ch = channels[ch_idx];
        ch.dbfs_a = da;
        ch.dbfs_b = db;
        ch.dbfs_combined = comb;
        ch.clip_ratio = std::max(ch.clip_ratio, clip_frac);
        ch.last_update_t = meas_t;
        if (!ch.initialized || ch.sample_count == 0) {
          ch.peak_dbfs = comb;
          ch.peak_t = meas_t;
          ch.nadir_dbfs = comb;
          ch.nadir_t = meas_t;
          ch.initialized = true;
        } else {
          if (comb > ch.peak_dbfs) {
            ch.peak_dbfs = comb;
            ch.peak_t = meas_t;
          }
          if (comb < ch.nadir_dbfs) {
            ch.nadir_dbfs = comb;
            ch.nadir_t = meas_t;
          }
        }
        ch.sample_count++;

        // Feed gain suggestion history (~20s rolling window)
        const float strongest = std::max(da, db);
        if (gain_hist.empty() || meas_t - gain_hist.back().first >= 0.005) {
          gain_hist.emplace_back(meas_t, strongest);
          while (!gain_hist.empty() && gain_hist.front().first < meas_t - 20.0) {
            gain_hist.pop_front();
          }
        } else if (strongest > gain_hist.back().second) {
          gain_hist.back().second = strongest;
        }
      };

      // Check whether this window has 1 unique frequency or multiple distinct frequencies
      const double f0 = local_freqs[w.ch_indices.front()];
      const double f1 = local_freqs[w.ch_indices.back()];
      if (!hopping && f1 - f0 < 1e5) {
        // Single-channel window: remove block DC mean so chip DC offset never inflates floor, integrate all samples
        int64_t sum_ai = 0, sum_aq = 0, sum_bi = 0, sum_bq = 0;
        for (size_t i = 0; i < ns; i++) {
          uint64_t word;
          std::memcpy(&word, p + 8 * i, 8);
          int ai, aq, bi, bq;
          unpack_sample(word, ai, aq, bi, bq);
          sum_ai += ai;
          sum_aq += aq;
          sum_bi += bi;
          sum_bq += bq;
        }
        const double mai = static_cast<double>(sum_ai) / ns;
        const double maq = static_cast<double>(sum_aq) / ns;
        const double mbi = static_cast<double>(sum_bi) / ns;
        const double mbq = static_cast<double>(sum_bq) / ns;

        double pa = 0.0, pb = 0.0;
        size_t clips = 0;
        for (size_t i = 0; i < ns; i++) {
          uint64_t word;
          std::memcpy(&word, p + 8 * i, 8);
          int ai, aq, bi, bq;
          unpack_sample(word, ai, aq, bi, bq);
          if (std::abs(ai) >= 2040 || std::abs(aq) >= 2040 || std::abs(bi) >= 2040 || std::abs(bq) >= 2040) {
            clips++;
          }
          const double dai = ai - mai, daq = aq - maq;
          const double dbi = bi - mbi, dbq = bq - mbq;
          pa += dai * dai + daq * daq;
          pb += dbi * dbi + dbq * dbq;
        }

        if (single_samples == 0) single_t0 = b.t_s;
        single_acc_a += pa;
        single_acc_b += pb;
        single_clips += clips;
        single_samples += ns;
        win_banks++;

        // Emit every ~2 ms (or immediately if multi-window hopping)
        if (b.t_s - single_t0 >= 0.002) {
          const float da = to_dbfs(single_acc_a / single_samples);
          const float db = to_dbfs(single_acc_b / single_samples);
          const float cf_ratio = static_cast<float>(single_clips) / static_cast<float>(single_samples);
          for (int idx : w.ch_indices) {
            record_channel_measurement(idx, da, db, cf_ratio, b.t_s);
          }
          single_acc_a = single_acc_b = 0.0;
          single_clips = single_samples = 0;
        }
      } else {
        // Multi-channel window: 1024-pt Hann FFT Parseval band integration across all pilots simultaneously!
        win_banks++;
        if (local_windows.size() == 1 && (b.t_s - last_fft_t < 0.0018)) {
          // Thin continuous 40 MS/s stream (~5000 banks/s) to ~500 Hz FFT rate so CPU load stays < 2%
          recycle_bank();
          continue;
        }
        last_fft_t = b.t_s;

        // Determine non-overlapping integration half-bandwidth (+-8.5 MHz default, narrowed if pilots are close)
        double half_bw = 8.5e6;
        const size_t nch = w.ch_indices.size();
        for (size_t c1 = 0; c1 < nch; c1++) {
          for (size_t c2 = c1 + 1; c2 < nch; c2++) {
            const double df = std::fabs(local_freqs[w.ch_indices[c1]] - local_freqs[w.ch_indices[c2]]);
            if (df > 1e5) {
              half_bw = std::min(half_bw, 0.44 * df);
            }
          }
        }

        const double bin_hz = b.fs / kFftN;
        const int segs = static_cast<int>(std::max<size_t>(1, ns / kFftN));
        std::vector<double> ea(nch, 0.0), eb(nch, 0.0);
        size_t clips = 0, total_pts = 0;
        int done = 0;

        for (int sgi = 0; sgi < segs && static_cast<size_t>(sgi + 1) * kFftN <= ns; sgi++, done++) {
          const size_t off = static_cast<size_t>(sgi) * kFftN;
          float sum_ai = 0.0f, sum_aq = 0.0f, sum_bi = 0.0f, sum_bq = 0.0f;
          for (int i = 0; i < kFftN; i++) {
            uint64_t word;
            std::memcpy(&word, p + 8 * (off + i), 8);
            int ai, aq, bi, bq;
            unpack_sample(word, ai, aq, bi, bq);
            if (std::abs(ai) >= 2040 || std::abs(aq) >= 2040 || std::abs(bi) >= 2040 || std::abs(bq) >= 2040) {
              clips++;
            }
            sum_ai += static_cast<float>(ai);
            sum_aq += static_cast<float>(aq);
            sum_bi += static_cast<float>(bi);
            sum_bq += static_cast<float>(bq);
            fa[i] = cf(static_cast<float>(ai), static_cast<float>(aq));
            fb[i] = cf(static_cast<float>(bi), static_cast<float>(bq));
          }
          const cf dca(sum_ai / kFftN, sum_aq / kFftN);
          const cf dcb(sum_bi / kFftN, sum_bq / kFftN);
          for (int i = 0; i < kFftN; i++) {
            fa[i] = (fa[i] - dca) * hann[i];
            fb[i] = (fb[i] - dcb) * hann[i];
          }
          total_pts += kFftN;
          fft_inplace(fa.data(), kFftN);
          fft_inplace(fb.data(), kFftN);

          for (size_t c = 0; c < nch; c++) {
            const double off_hz = local_freqs[w.ch_indices[c]] - b.centre_hz;
            const int k0 = static_cast<int>(std::floor((off_hz - half_bw) / bin_hz));
            const int k1 = static_cast<int>(std::ceil((off_hz + half_bw) / bin_hz));
            for (int k = k0; k <= k1; k++) {
              // Skip DC bin (|k| <= 1) and Nyquist edges
              if (k >= -1 && k <= 1) continue;
              if (k <= -kFftN / 2 || k >= kFftN / 2) continue;
              const int bin = (k + kFftN) % kFftN;
              ea[c] += std::norm(fa[bin]);
              eb[c] += std::norm(fb[bin]);
            }
          }
        }

        if (done > 0) {
          const float cf_ratio = total_pts > 0 ? static_cast<float>(clips) / static_cast<float>(total_pts) : 0.0f;
          const double norm_denom = static_cast<double>(kFftN) * win2 * done;
          for (size_t c = 0; c < nch; c++) {
            const float lost = b.fs > 79e6 ? edge_loss_db(std::fabs(local_freqs[w.ch_indices[c]] - b.centre_hz) / 1e6) : 0.0f;
            const float da = to_dbfs(ea[c] / norm_denom) + lost;
            const float db = to_dbfs(eb[c] / norm_denom) + lost;
            record_channel_measurement(w.ch_indices[c], da, db, cf_ratio, b.t_s);
          }
        }
      }

      recycle_bank();
    }
  }

  float compute_suggested_gain() const {
    double cur_gain;
    bool cur_agc;
    {
      std::lock_guard<std::mutex> lk(cfg_m);
      cur_gain = gain_db;
      cur_agc = agc;
    }
    const auto caps = rx->caps();
    const double gmin = wsdr::Receiver::gain_min(caps.cu);
    const double gmax = caps.gain_max;
    if (cur_agc) return static_cast<float>(std::clamp(12.0, gmin, gmax));

    std::vector<float> vals;
    {
      std::lock_guard<std::mutex> dlk(data_m);
      if (gain_hist.size() < 10) return static_cast<float>(cur_gain);
      vals.reserve(gain_hist.size());
      for (const auto &kv : gain_hist) vals.push_back(kv.second);
    }
    const size_t k = vals.size() * 99 / 100;
    std::nth_element(vals.begin(), vals.begin() + k, vals.end());
    const float p99 = vals[k];
    // Do not chase ambient noise floor if VTX is powered off (< -40 dBFS)
    if (p99 < -40.0f) return static_cast<float>(cur_gain);
    // Target -8.0 dBFS at closest gate pass (8 dB headroom below 0 dBFS ADC full-scale)
    const double suggested = std::round(cur_gain + (-8.0 - static_cast<double>(p99)));
    return static_cast<float>(std::clamp(suggested, gmin, gmax));
  }
};

extern "C" {

HALOSDR_API int halo_list_adapters(char *json_buf, int buf_len) {
  libusb_context *ctx = nullptr;
  if (libusb_init(&ctx) != 0) {
    copy_str(json_buf, buf_len, "[]");
    return -1;
  }
  std::unique_ptr<libusb_context, void (*)(libusb_context *)> guard(ctx, libusb_exit);
  libusb_device **list = nullptr;
  const ssize_t n = libusb_get_device_list(ctx, &list);
  std::ostringstream out;
  out << "[";
  int count = 0;
  for (ssize_t i = 0; i < n; i++) {
    libusb_device_descriptor dd{};
    if (libusb_get_device_descriptor(list[i], &dd) != 0) continue;
    const uint16_t mpid = wsdr::model_pid(dd.idVendor, dd.idProduct);
    if (mpid == 0) continue;
    const int bus = libusb_get_bus_number(list[i]);
    uint8_t ports[8];
    const int np = libusb_get_port_numbers(list[i], ports, sizeof ports);
    std::string port_str;
    for (int k = 0; k < np; k++) {
      port_str += (k ? "." : "") + std::to_string(ports[k]);
    }
    const int speed = libusb_get_device_speed(list[i]);
    const bool ss = speed >= LIBUSB_SPEED_SUPER;
    char hex_id[16];
    std::snprintf(hex_id, sizeof hex_id, "%04x:%04x", dd.idVendor, dd.idProduct);
    if (count > 0) out << ",";
    out << "{\"bus\":" << bus
        << ",\"port\":\"" << port_str << "\""
        << ",\"vid\":" << dd.idVendor
        << ",\"pid\":" << dd.idProduct
        << ",\"usb_id\":\"" << hex_id << "\""
        << ",\"superspeed\":" << (ss ? "true" : "false")
        << ",\"name\":\"" << friendly_adapter_name(dd.idVendor, dd.idProduct) << "\"}";
    count++;
  }
  if (list) libusb_free_device_list(list, 1);
  out << "]";
  copy_str(json_buf, buf_len, out.str());
  return count;
}

HALOSDR_API int halo_request_usb3_all(char *log_buf, int buf_len) {
  libusb_context *ctx = nullptr;
  if (libusb_init(&ctx) != 0) {
    copy_str(log_buf, buf_len, "libusb_init failed");
    return -1;
  }
  struct Cand {
    uint16_t mpid;
    int bus;
    std::string port;
    bool ss;
  };
  std::vector<Cand> cands;
  {
    libusb_device **list = nullptr;
    const ssize_t n = libusb_get_device_list(ctx, &list);
    for (ssize_t i = 0; i < n; i++) {
      libusb_device_descriptor dd{};
      if (libusb_get_device_descriptor(list[i], &dd) != 0) continue;
      const uint16_t mpid = wsdr::model_pid(dd.idVendor, dd.idProduct);
      if (mpid != wsdr::kPid8812bu) continue;
      Cand c;
      c.mpid = mpid;
      c.bus = libusb_get_bus_number(list[i]);
      uint8_t p[8];
      const int np = libusb_get_port_numbers(list[i], p, sizeof p);
      for (int k = 0; k < np; k++) c.port += (k ? "." : "") + std::to_string(p[k]);
      c.ss = libusb_get_device_speed(list[i]) >= LIBUSB_SPEED_SUPER;
      cands.push_back(std::move(c));
    }
    if (list) libusb_free_device_list(list, 1);
  }
  libusb_exit(ctx);

  std::string log;
  int switched = 0;
  for (const auto &c : cands) {
    if (c.ss) continue;
    std::string detail;
    const auto res = wsdr::request_usb3(c.mpid, c.bus, c.port, &detail);
    log += std::to_string(c.bus) + "-" + c.port + ": " + wsdr::usb3_switch_name(res);
    if (!detail.empty()) log += " (" + detail + ")";
    log += "\n";
    if (res == wsdr::Usb3Switch::Requested) switched++;
  }
  copy_str(log_buf, buf_len, log);
  return switched;
}

HALOSDR_API HaloEngine *halo_open(int bus, const char *port, double initial_gain_db, int agc,
                                  char *err_buf, int err_len) {
  try {
    wsdr::set_usb3_recovery(true);

    // Detect target adapter model_pid (8812BU vs 8812CU vs 8812EU)
    uint16_t target_mpid = wsdr::kPid8812bu;
    {
      libusb_context *ctx = nullptr;
      if (libusb_init(&ctx) == 0) {
        std::unique_ptr<libusb_context, void (*)(libusb_context *)> guard(ctx, libusb_exit);
        libusb_device **list = nullptr;
        const ssize_t n = libusb_get_device_list(ctx, &list);
        const std::string want_port = port ? port : "";
        for (ssize_t i = 0; i < n; i++) {
          libusb_device_descriptor dd{};
          if (libusb_get_device_descriptor(list[i], &dd) != 0) continue;
          const uint16_t mpid = wsdr::model_pid(dd.idVendor, dd.idProduct);
          if (!mpid) continue;
          if (bus >= 0 && libusb_get_bus_number(list[i]) != bus) continue;
          if (!want_port.empty()) {
            uint8_t p[8];
            const int np = libusb_get_port_numbers(list[i], p, sizeof p);
            std::string ps;
            for (int k = 0; k < np; k++) ps += (k ? "." : "") + std::to_string(p[k]);
            if (ps != want_port) continue;
          }
          target_mpid = mpid;
          break;
        }
        if (list) libusb_free_device_list(list, 1);
      }
    }

    auto eng = std::make_unique<HaloEngine>();
    eng->log = std::make_shared<Logger>();
    const char *verb = std::getenv("HALO_VERBOSE");
    if (!verb || std::strcmp(verb, "1") != 0) {
      eng->log->set_level(Logger::Level::Warn);
    }
    eng->rx = std::make_unique<wsdr::Receiver>(eng->log);
    eng->model_pid = target_mpid;
    eng->gain_db = initial_gain_db;
    eng->agc = agc != 0;

    wsdr::RxSettings init_s;
    init_s.freq = 5806e6; // Raceband 5 default
    init_s.centre = offset_centre_5mhz(5806e6, 20e6);
    init_s.rate_sel = 2;  // 20 MS/s
    init_s.wide = true;
    init_s.agc = eng->agc;
    init_s.gain_db = eng->gain_db;
    init_s.allow_gapped = true;

    eng->rx->open(target_mpid, init_s, bus, port ? std::string(port) : std::string());
    eng->dsp_thread = std::thread([e = eng.get()] { e->dsp_loop(); });
    eng->rx->start([e = eng.get()](const uint8_t *b, size_t n, const wsdr::BankMeta &m) {
      e->on_bank(b, n, m);
    });
    copy_str(err_buf, err_len, "");
    return eng.release();
  } catch (const std::exception &ex) {
    copy_str(err_buf, err_len, ex.what());
    return nullptr;
  } catch (...) {
    copy_str(err_buf, err_len, "unknown exception during halo_open");
    return nullptr;
  }
}

HALOSDR_API void halo_close(HaloEngine *eng) {
  if (!eng) return;
  eng->stop_flag.store(true);
  eng->q_cv.notify_all();
  if (eng->rx) {
    try {
      eng->rx->stop();
    } catch (...) {
    }
  }
  if (eng->dsp_thread.joinable()) {
    eng->dsp_thread.join();
  }
  if (eng->rx) {
    try {
      eng->rx->close();
    } catch (...) {
    }
  }
  delete eng;
}

HALOSDR_API int halo_set_frequencies(HaloEngine *eng, const double *freqs_hz, int count) {
  if (!eng || count < 0 || count > 16) return -1;
  std::lock_guard<std::mutex> lk(eng->cfg_m);
  std::vector<double> next(freqs_hz && count > 0 ? freqs_hz : nullptr,
                           freqs_hz && count > 0 ? freqs_hz + count : nullptr);
  if (next == eng->freqs_hz) {
    return static_cast<int>(eng->windows.size());
  }
  eng->freqs_hz = std::move(next);
  {
    std::lock_guard<std::mutex> dlk(eng->data_m);
    eng->rebuild_windows_locked();
  }
  return static_cast<int>(eng->windows.size());
}

HALOSDR_API void halo_set_gain(HaloEngine *eng, double gain_db, int agc) {
  if (!eng) return;
  std::vector<RfWindow> all;
  {
    std::lock_guard<std::mutex> lk(eng->cfg_m);
    const auto caps = eng->rx->caps();
    eng->gain_db = std::clamp(gain_db, wsdr::Receiver::gain_min(caps.cu), caps.gain_max);
    eng->agc = agc != 0;
    all = eng->windows;
  }
  // Live in ~1.2 ms on a continuous RTL8822B stream; a gapped or hopping one starts again with it.
  eng->apply_windows(all, eng->gain_db, eng->agc);
}

HALOSDR_API void halo_set_options(HaloEngine *eng, int antenna_mode, int dwell_ms, double max_span_mhz) {
  if (!eng) return;
  std::lock_guard<std::mutex> lk(eng->cfg_m);
  eng->antenna_mode = std::clamp(antenna_mode, 0, 3);
  if (dwell_ms > 0) eng->dwell_ms = std::clamp(dwell_ms, 8, 250);
  if (max_span_mhz > 0 && std::fabs(max_span_mhz - eng->max_span_mhz) > 0.1) {
    eng->max_span_mhz = std::clamp(max_span_mhz, 16.0, 75.0);
    std::lock_guard<std::mutex> dlk(eng->data_m);
    eng->rebuild_windows_locked();
  }
}

HALOSDR_API int halo_read_channels(HaloEngine *eng, HaloChannelReading *out_readings, int max_count) {
  if (!eng || !out_readings || max_count <= 0) return 0;
  const double t_now = now_s();
  std::lock_guard<std::mutex> dlk(eng->data_m);
  const int n = std::min<int>(max_count, static_cast<int>(eng->channels.size()));
  for (int i = 0; i < n; i++) {
    auto &ch = eng->channels[i];
    HaloChannelReading r{};
    r.freq_hz = ch.freq_hz;
    r.dbfs_a = ch.dbfs_a;
    r.dbfs_b = ch.dbfs_b;
    r.dbfs_combined = ch.dbfs_combined;
    r.peak_dbfs = ch.initialized ? ch.peak_dbfs : ch.dbfs_combined;
    r.peak_age_ms = ch.initialized && ch.peak_t > 0 ? static_cast<float>(std::max(0.0, (t_now - ch.peak_t) * 1000.0)) : 0.0f;
    r.nadir_dbfs = ch.initialized ? ch.nadir_dbfs : ch.dbfs_combined;
    r.nadir_age_ms = ch.initialized && ch.nadir_t > 0 ? static_cast<float>(std::max(0.0, (t_now - ch.nadir_t) * 1000.0)) : 0.0f;
    r.clip_ratio = ch.clip_ratio;
    r.sample_count = ch.sample_count;
    r.last_update_age_ms = ch.last_update_t > 0 ? static_cast<float>(std::max(0.0, (t_now - ch.last_update_t) * 1000.0)) : 99999.0f;
    out_readings[i] = r;

    // Reset per-poll interval peak/nadir/clip accumulators to current level
    ch.peak_dbfs = ch.dbfs_combined;
    ch.peak_t = t_now;
    ch.nadir_dbfs = ch.dbfs_combined;
    ch.nadir_t = t_now;
    ch.clip_ratio = 0.0f;
    ch.sample_count = 0;
  }
  return n;
}

HALOSDR_API int halo_get_status(HaloEngine *eng, HaloStatus *out_status) {
  if (!eng || !out_status) return -1;
  std::memset(out_status, 0, sizeof(HaloStatus));
  const auto st = eng->rx->status();
  const auto caps = eng->rx->caps();
  out_status->state = static_cast<int32_t>(st.state);
  out_status->superspeed = caps.superspeed ? 1 : 0;
  {
    std::lock_guard<std::mutex> lk(eng->cfg_m);
    out_status->active_windows = static_cast<int32_t>(eng->windows.size());
    out_status->gain_db = eng->gain_db;
    out_status->agc = eng->agc ? 1 : 0;
    out_status->igi = eng->agc ? -1 : wsdr::Receiver::igi_for(eng->gain_db, caps.cu);
  }
  out_status->current_window = eng->cur_win_idx.load(std::memory_order_relaxed);
  out_status->centre_hz = st.centre_hz;
  out_status->fs_hz = st.fs;
  out_status->banks = st.banks;
  out_status->restarts = st.restarts;
  out_status->drops = st.mid_drops + st.start_late_skips;
  out_status->suggested_gain_db = eng->compute_suggested_gain();
  copy_str(out_status->chip, sizeof(out_status->chip), caps.chip);
  copy_str(out_status->error, sizeof(out_status->error), st.error.empty() ? st.last_fault : st.error);
  return 0;
}

HALOSDR_API int halo_get_spectrum(HaloEngine *eng, double *centre_hz, double *fs_hz,
                                  float *bins_db, int max_bins) {
  if (!eng || !bins_db || max_bins <= 0) return 0;
  std::lock_guard<std::mutex> dlk(eng->data_m);
  if (eng->sp_db.empty()) return 0;
  if (centre_hz) *centre_hz = eng->sp_centre_hz;
  if (fs_hz) *fs_hz = eng->sp_fs_hz;
  const int n = std::min<int>(max_bins, static_cast<int>(eng->sp_db.size()));
  std::memcpy(bins_db, eng->sp_db.data(), static_cast<size_t>(n) * sizeof(float));
  return n;
}

} // extern "C"
