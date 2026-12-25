# Raspberry Pi Pico 2 W - MicroPython
# Streams microphone audio (16-bit, 16 kHz, mono) to the Pi server.
# ASSUMPTION: an I2S microphone (e.g. INMP441). Change the pins below to match your wiring.
# If your Pico already has working code, you only need its upload to match:
#   POST http://<PI_IP>:8000/api/pico/audio?lang=ar   body = raw PCM bytes

import network, time
from machine import I2S, Pin

try:
    import requests as http
except ImportError:
    import urequests as http

SSID = "YOUR_WIFI"
PASSWORD = "YOUR_PASSWORD"
SERVER = "http://192.168.1.50:8000"   # the Raspberry Pi's IP address
LANG = "ar"

SCK_PIN, WS_PIN, SD_PIN = 16, 17, 18  # I2S: bit clock, word select, data
RATE = 16000
CHUNK = 32000                          # 1 second of 16-bit audio

wlan = network.WLAN(network.STA_IF)
wlan.active(True)
wlan.connect(SSID, PASSWORD)
while not wlan.isconnected():
    time.sleep(0.5)
print("WiFi OK:", wlan.ifconfig()[0])

i2s = I2S(0, sck=Pin(SCK_PIN), ws=Pin(WS_PIN), sd=Pin(SD_PIN),
          mode=I2S.RX, bits=16, format=I2S.MONO, rate=RATE, ibuf=CHUNK * 2)
buf = bytearray(CHUNK)
url = SERVER + "/api/pico/audio?lang=" + LANG

while True:
    n = i2s.readinto(buf)
    try:
        r = http.post(url, data=bytes(buf[:n]), headers={"Content-Type": "application/octet-stream"})
        r.close()
    except Exception as e:
        print("send failed:", e)
        time.sleep(1)
