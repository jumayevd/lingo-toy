"""Device <-> server WebSocket protocol (v1).

Device -> server
  text   {"type": "hello", "device_id": str, "token": str, "input_rate": 16000, "output_rate": 24000}
  text   {"type": "start"}          push-to-talk pressed (also interrupts the toy if it is talking)
  binary PCM16 mono little-endian at input_rate, ~20-40 ms per message
  text   {"type": "stop"}           push-to-talk released: the user's turn is over
  text   {"type": "ping"}

Server -> device
  text   {"type": "ready", "session_id": str, "engine": str, "output_rate": int}
  text   {"type": "transcript", "role": "user" | "assistant", "text": str}
  text   {"type": "speech_start"}
  binary PCM16 mono little-endian at output_rate, <= 40 ms per message, paced near real time
  text   {"type": "speech_end"}
  text   {"type": "interrupted"}
  text   {"type": "error", "message": str}
  text   {"type": "pong"}
"""

PROTOCOL_VERSION = 1

# Device -> server
HELLO = "hello"
START = "start"
STOP = "stop"
PING = "ping"

# Server -> device
READY = "ready"
TRANSCRIPT = "transcript"
SPEECH_START = "speech_start"
SPEECH_END = "speech_end"
INTERRUPTED = "interrupted"
ERROR = "error"
PONG = "pong"
