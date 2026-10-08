// Toy firmware: push-to-talk voice client for the toy server (protocol v1, see server/toy_server/protocol.py).
//
//   hold button  -> {"type":"start"} + 16 kHz PCM16 mic frames
//   release      -> {"type":"stop"}
//   server audio -> 24 kHz PCM16, buffered in PSRAM and played on the I2S amplifier
//
// The microphone is only open while the button is held, so the toy never hears itself
// and needs no echo cancellation.

#include <Arduino.h>
#include <ArduinoJson.h>
#include <ESP_I2S.h>
#include <WebSocketsClient.h>
#include <WiFi.h>
#include <freertos/stream_buffer.h>

#if __has_include("config.h")
#include "config.h"
#else
#error "Copy include/config.example.h to include/config.h and fill in your Wi-Fi and server details."
#endif

static constexpr uint32_t IN_RATE = 16000;
static constexpr uint32_t OUT_RATE = 24000;
static constexpr size_t MIC_FRAME_SAMPLES = IN_RATE / 50;          // 20 ms
static constexpr size_t PLAY_BUFFER_BYTES = OUT_RATE * 2 * 4;      // 4 s of audio in PSRAM
static constexpr size_t PREBUFFER_BYTES = OUT_RATE * 2 / 10;       // start playback after 100 ms
static constexpr size_t PLAY_CHUNK_BYTES = OUT_RATE * 2 / 100;     // 10 ms per I2S write

enum class State { Connecting, Idle, Listening, Thinking, Speaking };

static I2SClass mic;
static I2SClass speaker;
static WebSocketsClient ws;
static StreamBufferHandle_t playBuffer;
static StaticStreamBuffer_t playBufferStruct;

static volatile State state = State::Connecting;
static volatile bool serverReady = false;
static volatile bool discardAudio = false;   // drop stale audio until the server acknowledges an interrupt
static volatile bool flushRequested = false;
static volatile bool speechEnded = true;

static int32_t micRaw[MIC_FRAME_SAMPLES];
static int16_t micPcm[MIC_FRAME_SAMPLES];

// ---------------------------------------------------------------------------------------------
// Status LED (RGB LED on the S3 dev kit)

static void showState(State s) {
#ifdef RGB_BUILTIN
  switch (s) {
    case State::Connecting: rgbLedWrite(RGB_BUILTIN, 20, 0, 0); break;   // red
    case State::Idle:       rgbLedWrite(RGB_BUILTIN, 0, 8, 0); break;    // dim green
    case State::Listening:  rgbLedWrite(RGB_BUILTIN, 0, 0, 40); break;   // blue
    case State::Thinking:   rgbLedWrite(RGB_BUILTIN, 20, 12, 0); break;  // amber
    case State::Speaking:   rgbLedWrite(RGB_BUILTIN, 0, 40, 10); break;  // green
  }
#endif
}

static void setState(State s) {
  if (state != s) {
    state = s;
    showState(s);
  }
}

// ---------------------------------------------------------------------------------------------
// Playback: a dedicated task feeds the amplifier from the stream buffer.

static void playbackTask(void*) {
  static int16_t chunk[PLAY_CHUNK_BYTES / 2];
  static const int16_t silence[PLAY_CHUNK_BYTES / 2] = {0};
  bool playing = false;

  for (;;) {
    if (flushRequested) {
      while (xStreamBufferReceive(playBuffer, chunk, sizeof(chunk), 0) > 0) {}
      flushRequested = false;
      playing = false;
    }

    size_t available = xStreamBufferBytesAvailable(playBuffer);
    if (!playing && (available >= PREBUFFER_BYTES || (speechEnded && available > 0))) {
      playing = true;
    }

    size_t got = playing ? xStreamBufferReceive(playBuffer, chunk, sizeof(chunk), 0) : 0;
    if (got > 0) {
      for (size_t i = 0; i < got / 2; i++) chunk[i] = (int16_t)(chunk[i] * SPEAKER_VOLUME);
      speaker.write((uint8_t*)chunk, got);
    } else {
      playing = false;
      if (speechEnded && state == State::Speaking) setState(State::Idle);
      speaker.write((const uint8_t*)silence, sizeof(silence));  // keeps the amp quiet and the clock steady
    }
  }
}

static void stopPlayback() {
  discardAudio = true;
  flushRequested = true;
  speechEnded = true;
}

// ---------------------------------------------------------------------------------------------
// WebSocket

static void sendHello() {
  JsonDocument doc;
  doc["type"] = "hello";
  doc["device_id"] = DEVICE_ID;
  doc["token"] = DEVICE_TOKEN;
  doc["input_rate"] = IN_RATE;
  doc["output_rate"] = OUT_RATE;
  String out;
  serializeJson(doc, out);
  ws.sendTXT(out);
}

static void sendType(const char* type) {
  String out = String("{\"type\":\"") + type + "\"}";
  ws.sendTXT(out);
}

static void onServerJson(uint8_t* payload, size_t length) {
  JsonDocument doc;
  if (deserializeJson(doc, payload, length)) return;
  const char* type = doc["type"] | "";

  if (!strcmp(type, "ready")) {
    serverReady = true;
    setState(State::Idle);
    Serial.printf("server ready, engine=%s\n", (const char*)(doc["engine"] | "?"));
  } else if (!strcmp(type, "interrupted")) {
    discardAudio = false;  // everything after this belongs to the new turn
  } else if (!strcmp(type, "speech_start")) {
    speechEnded = false;
    if (state != State::Listening) setState(State::Speaking);
  } else if (!strcmp(type, "speech_end")) {
    speechEnded = true;
  } else if (!strcmp(type, "transcript")) {
    Serial.printf("%s: %s\n", (const char*)(doc["role"] | ""), (const char*)(doc["text"] | ""));
  } else if (!strcmp(type, "error")) {
    Serial.printf("server error: %s\n", (const char*)(doc["message"] | ""));
    if (state == State::Thinking) setState(State::Idle);
  }
}

static void onWsEvent(WStype_t type, uint8_t* payload, size_t length) {
  switch (type) {
    case WStype_CONNECTED:
      Serial.println("connected to server");
      sendHello();
      break;
    case WStype_DISCONNECTED:
      serverReady = false;
      setState(State::Connecting);
      break;
    case WStype_TEXT:
      onServerJson(payload, length);
      break;
    case WStype_BIN:
      if (!discardAudio && state != State::Listening) {
        if (xStreamBufferSend(playBuffer, payload, length, pdMS_TO_TICKS(50)) < length) {
          Serial.println("playback buffer full, dropping audio");
        }
      }
      break;
    default:
      break;
  }
}

// ---------------------------------------------------------------------------------------------
// Microphone

static void sendMicFrame() {
  size_t bytes = mic.readBytes((char*)micRaw, sizeof(micRaw));
  size_t samples = bytes / sizeof(int32_t);
  for (size_t i = 0; i < samples; i++) {
    int32_t v = micRaw[i] >> MIC_GAIN_SHIFT;
    micPcm[i] = (int16_t)constrain(v, -32768, 32767);
  }
  if (samples) ws.sendBIN((uint8_t*)micPcm, samples * sizeof(int16_t));
}

// ---------------------------------------------------------------------------------------------

static void connectWifi() {
  WiFi.mode(WIFI_STA);
  WiFi.setSleep(false);  // lower latency for streaming audio
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  Serial.printf("connecting to Wi-Fi %s", WIFI_SSID);
  while (WiFi.status() != WL_CONNECTED) {
    delay(300);
    Serial.print(".");
  }
  Serial.printf("\nWi-Fi connected, IP %s\n", WiFi.localIP().toString().c_str());
}

void setup() {
  Serial.begin(115200);
  pinMode(BUTTON_PIN, INPUT_PULLUP);
  showState(State::Connecting);

  uint8_t* storage = (uint8_t*)heap_caps_malloc(PLAY_BUFFER_BYTES + 1, MALLOC_CAP_SPIRAM);
  if (!storage) {
    Serial.println("PSRAM allocation failed; check board_build.arduino.memory_type");
    for (;;) delay(1000);
  }
  playBuffer = xStreamBufferCreateStatic(PLAY_BUFFER_BYTES, 1, storage, &playBufferStruct);

  mic.setPins(MIC_SCK, MIC_WS, -1, MIC_SD);
  if (!mic.begin(I2S_MODE_STD, IN_RATE, I2S_DATA_BIT_WIDTH_32BIT, I2S_SLOT_MODE_MONO, I2S_STD_SLOT_LEFT)) {
    Serial.println("microphone init failed");
  }
  speaker.setPins(SPK_BCLK, SPK_LRC, SPK_DIN);
  if (!speaker.begin(I2S_MODE_STD, OUT_RATE, I2S_DATA_BIT_WIDTH_16BIT, I2S_SLOT_MODE_MONO)) {
    Serial.println("speaker init failed");
  }
  xTaskCreatePinnedToCore(playbackTask, "playback", 4096, nullptr, 5, nullptr, 1);

  connectWifi();
#if SERVER_TLS
  ws.beginSSL(SERVER_HOST, SERVER_PORT, SERVER_PATH);
#else
  ws.begin(SERVER_HOST, SERVER_PORT, SERVER_PATH);
#endif
  ws.onEvent(onWsEvent);
  ws.setReconnectInterval(3000);
  ws.enableHeartbeat(15000, 3000, 2);
}

void loop() {
  ws.loop();

  static bool wasPressed = false;
  static uint32_t lastChange = 0;
  bool pressed = digitalRead(BUTTON_PIN) == LOW;
  if (pressed != wasPressed && millis() - lastChange > 30) {  // debounce
    lastChange = millis();
    wasPressed = pressed;
    if (serverReady && pressed) {
      stopPlayback();  // barge-in: stop talking immediately
      sendType("start");
      setState(State::Listening);
    } else if (serverReady && state == State::Listening) {
      sendType("stop");
      setState(State::Thinking);
    }
  }

  if (state == State::Listening) {
    sendMicFrame();  // blocks ~20 ms per frame, which paces the loop
  } else {
    delay(2);
  }
}
