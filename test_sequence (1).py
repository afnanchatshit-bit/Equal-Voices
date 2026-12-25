"""Equal Voices - test sequence for Raspberry Pi Pico 2 W (run from Thonny)."""
import socket
import struct
import time

import network
from machine import I2S, Pin

WIFI_NAME = "PUT_HOTSPOT_NAME"
WIFI_PASSWORD = "PUT_HOTSPOT_PASSWORD"
SERVER_IP, SERVER_PORT = "192.168.137.1", 8000
RATE = 16000
results = []


def ask(question):
    return input(question + " (y/n): ").strip().lower() == "y"


def test_leds():
    ok = True
    for name, gp in (("Record LED", 14), ("Play LED", 15)):
        led = Pin(gp, Pin.OUT)
        led.on()
        ok = ask("Is the " + name + " on?") and ok
        led.off()
    return ok


def mic_level(mic, seconds=2):
    buf = bytearray(4096)
    loudest = 0
    for _ in range(int(RATE * 4 * seconds / len(buf))):
        n = mic.readinto(buf)
        samples = [s[0] >> 16 for s in struct.iter_unpack("<i", buf[:n])]
        mean = sum(samples) // len(samples)
        level = sum(abs(s - mean) for s in samples) // len(samples)
        loudest = max(loudest, level)
    return loudest


def test_mic():
    mic = I2S(0, sck=Pin(10), ws=Pin(11), sd=Pin(12), mode=I2S.RX,
              bits=32, format=I2S.MONO, rate=RATE, ibuf=20000)
    input("Stay quiet, then press Enter...")
    mic_level(mic, 0.5)  # throw away the first samples
    quiet = mic_level(mic)
    input("Press Enter, then talk close to the mic...")
    talk = mic_level(mic)
    mic.deinit()
    print("quiet =", quiet, " talking =", talk)
    return talk > 100 and talk > quiet * 3


def test_wifi():
    wlan = network.WLAN(network.STA_IF)
    wlan.active(True)
    wlan.connect(WIFI_NAME, WIFI_PASSWORD)
    for _ in range(20):
        if wlan.isconnected():
            print("Pico IP:", wlan.ifconfig()[0])
            return True
        time.sleep(1)
    print("Wi-Fi status:", wlan.status())
    return False


def test_server():
    s = socket.socket()
    s.settimeout(5)
    try:
        s.connect((SERVER_IP, SERVER_PORT))
        return True
    finally:
        s.close()


for title, test in (("LEDs", test_leds),
                    ("Microphone", test_mic), ("Wi-Fi", test_wifi),
                    ("Server", test_server)):
    print("\n--- " + title + " ---")
    try:
        passed = test()
    except Exception as error:
        print("Error:", error)
        passed = False
    results.append((title, passed))
    print(title, "PASS" if passed else "FAIL")

print("\n===== RESULTS =====")
for title, passed in results:
    print(title, ":", "PASS" if passed else "FAIL")
