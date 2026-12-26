"""HaloSDR Python bindings for single-card Wi-Fi SDR analog FPV lap timing."""

from .halosdr_wrapper import (
    ANTENNA_A,
    ANTENNA_B,
    ANTENNA_MAX,
    ANTENNA_MEAN,
    FPV_CHANNELS_MHZ,
    ChannelReading,
    HaloSdr,
    HaloSdrError,
    HaloStatusInfo,
    SimulatedHaloSdr,
    dbfs_to_rssi,
    list_adapters,
    request_usb3_all,
    resolve_channel_mhz,
)

__all__ = [
    "ANTENNA_MAX",
    "ANTENNA_MEAN",
    "ANTENNA_A",
    "ANTENNA_B",
    "FPV_CHANNELS_MHZ",
    "ChannelReading",
    "HaloSdr",
    "HaloSdrError",
    "HaloStatusInfo",
    "SimulatedHaloSdr",
    "dbfs_to_rssi",
    "list_adapters",
    "request_usb3_all",
    "resolve_channel_mhz",
]
