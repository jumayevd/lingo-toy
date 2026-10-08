// Copy to config.h (git-ignored) and fill in.
#pragma once

// ---- Network ----
#define WIFI_SSID      "your-wifi"
#define WIFI_PASSWORD  "your-password"

// Machine running the toy server (python -m toy_server). Use its LAN IP, not localhost.
#define SERVER_HOST    "192.168.1.50"
#define SERVER_PORT    8765
#define SERVER_PATH    "/ws"
#define SERVER_TLS     0          // 1 for wss:// in production

#define DEVICE_ID      "toy-001"
#define DEVICE_TOKEN   ""         // must be listed in DEVICE_TOKENS on the server (empty = dev mode)

// ---- Pins (ESP32-S3-DevKitC-1 defaults) ----
// INMP441 I2S microphone (L/R pin to GND = left channel)
#define MIC_SCK   4
#define MIC_WS    5
#define MIC_SD    6
// MAX98357A I2S amplifier
#define SPK_BCLK  15
#define SPK_LRC   16
#define SPK_DIN   7
// Push-to-talk button to GND (GPIO0 = the BOOT button on the dev kit)
#define BUTTON_PIN 0

// ---- Audio ----
#define MIC_GAIN_SHIFT 14         // INMP441 32-bit sample -> 16-bit. Lower = louder (13 = x2).
#define SPEAKER_VOLUME 0.6f       // 0.0 - 1.0
