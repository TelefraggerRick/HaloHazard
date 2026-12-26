"""Channel / raceband <-> Broadcom chanspec helpers.

Broadcom "new" (D11AC) chanspec, verified empirically on this BCM4375:
  band 5G   = 0xC000
  bw   20   = 0x1000   (40=0x1800, 80=0x2000, 160=0x2800)
  20 MHz has no sideband bits
  channel   = low 8 bits
So a 20 MHz 5 GHz chanspec = 0xD000 | (channel & 0xFF).
(Read back 0xE26A for an associated 80 MHz ch106 AP, and set/read 0xD0A1 for ch161.)
"""

BAND_5G = 0xC000
BW_20 = 0x1000
BW_40 = 0x1800
BW_80 = 0x2000

# FPV Raceband R1..R8 centre frequencies (MHz)
RACEBAND_MHZ = {1: 5658, 2: 5695, 3: 5732, 4: 5769,
                5: 5806, 6: 5843, 7: 5880, 8: 5917}


# 20 MHz channels near the FPV band that this phone's factory firmware accepts
# (checked 2026-12-25; it refuses anything between them and above 165).
TUNABLE = (128, 132, 136, 140, 144, 149, 153, 157, 161, 165)
MAX_OFFSET_MHZ = 13   # further off than this, too little of the VTX signal is heard


def mhz_to_channel(mhz: int) -> int:
    """Nearest channel the chip can tune to."""
    return min(TUNABLE, key=lambda ch: abs(channel_to_mhz(ch) - mhz))


def channel_to_mhz(ch: int) -> int:
    return 5000 + 5 * ch


def encode_5g_20(ch: int) -> int:
    return BAND_5G | BW_20 | (ch & 0xFF)


def encode_mhz(mhz: int) -> int:
    ch = mhz_to_channel(mhz)
    if abs(channel_to_mhz(ch) - mhz) > MAX_OFFSET_MHZ:
        raise ValueError(f"{mhz} MHz is out of reach: the nearest channel this "
                         f"phone can tune is {channel_to_mhz(ch)} MHz. Use the 'race' command, "
                         f"which reaches all of Raceband")
    return encode_5g_20(ch)


def raceband_chanspec(r: int) -> int:
    return encode_mhz(RACEBAND_MHZ[r])


def decode(cs: int) -> dict:
    cs &= 0xFFFF
    band = cs & 0xC000
    bw = cs & 0x3800
    ch = cs & 0x00FF
    return {
        "chanspec": cs,
        "channel": ch,
        "centre_mhz": channel_to_mhz(ch),
        "band": {0xC000: "5G", 0x0000: "2G"}.get(band, hex(band)),
        "bw_mhz": {BW_20: 20, BW_40: 40, BW_80: 80, 0x2800: 160}.get(bw, "?"),
    }


def chanspec_le_hex(cs: int) -> str:
    """Little-endian 2-byte hex, as wlx setio/getio expects."""
    cs &= 0xFFFF
    return "%02x%02x" % (cs & 0xFF, (cs >> 8) & 0xFF)


def table() -> str:
    lines = ["RB   VTX MHz  ch   tuned MHz  off   chanspec"]
    for r, mhz in RACEBAND_MHZ.items():
        ch = mhz_to_channel(mhz)
        off = channel_to_mhz(ch) - mhz
        note = ("  only with 'race'" if abs(off) > MAX_OFFSET_MHZ
                else "  off centre, will read low" if abs(off) > 8 else "")
        lines.append("R%d   %5d   %3d   %5d   %+4d    0x%04X%s"
                     % (r, mhz, ch, channel_to_mhz(ch), off, encode_5g_20(ch), note))
    return "\n".join(lines)


if __name__ == "__main__":
    print(table())
