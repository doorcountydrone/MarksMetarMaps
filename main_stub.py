# Thin boot stub for Pico 2 W: full firmware is precompiled app_main.mpy (from main.py).
# OTA installs this file as main.py so the board does not compile the large source on-device.
import app_main
