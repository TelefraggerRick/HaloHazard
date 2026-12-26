"""fpvtimer: use a rooted Samsung S21's Wi-Fi chip as an FPV lap timer.

Layers: chanspec (freq math) -> phone (adb/wlx control) -> metric (pluggable
signal level) -> detect (RotorHazard-style lap gating) -> timer (CLI).
"""
__version__ = "0.1.0"
