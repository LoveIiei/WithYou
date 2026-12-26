extends Node

## Voice chat handler - captures microphone, sends to backend, plays TTS response.
## Connects to ws://localhost:5000/ws/voice

signal transcription_received(text: String)
signal reply_received(text: String)
signal emotion_received(emotion: String)
signal audio_response_received()

const WS_VOICE_URL := "ws://localhost:5000/ws/voice?api_key=%s"
var MIX_RATE: int  # Set from AudioServer in _ready()
const RECORDING_BUS_NAME := "Record"

# Wake word state machine
enum WakeState { IDLE, LISTENING, PROCESSING }
const SPEECH_THRESHOLD := 0.02
const SILENCE_THRESHOLD := 0.01
const SILENCE_DURATION := 1  # seconds of silence before sending
const MAX_LISTEN_DURATION := 15.0  # max seconds of listening before auto-send

@export var api_key: String = ""
@export var user_id: String = "godot_user"
@export var wake_word_enabled: bool = true

var _socket := WebSocketPeer.new()

func _init() -> void:
	# Increase buffer sizes for large audio payloads (default 64KB is too small)
	_socket.outbound_buffer_size = 2 * 1024 * 1024  # 2MB outbound
	_socket.inbound_buffer_size = 2 * 1024 * 1024   # 2MB inbound
var _connected := false
var _recording := false  # Push-to-talk recording flag
var _audio_capture: AudioEffectCapture = null
var _recording_buffer := PackedFloat32Array()
var _microphone_player: AudioStreamPlayer = null

# Wake word state
var _wake_state: WakeState = WakeState.IDLE
var _silence_timer: float = 0.0
var _listen_timer: float = 0.0
var _wake_buffer := PackedFloat32Array()

@onready var audio_player: AudioStreamPlayer = $AudioStreamPlayer

# ------ Lifecycle ------

func _ready() -> void:
	# Get actual audio sample rate from Godot
	MIX_RATE = int(AudioServer.get_mix_rate())
	print("[voice] Audio mix rate: %d Hz" % MIX_RATE)

	# Setup audio recording bus
	_setup_audio_recording()

	# Load API key from env if not set
	if api_key.is_empty():
		api_key = _read_env("API_SECRET_KEY", "")
	if api_key.is_empty():
		push_warning("No api_key set — WebSocket auth will fail")
		return

	# Connect to voice WebSocket
	var url := WS_VOICE_URL % api_key
	print("[voice] Connecting to: %s" % url.replace(api_key, "***"))
	var err := _socket.connect_to_url(url)
	if err != OK:
		push_error("[voice] WebSocket connect failed: %d" % err)


func _process(delta: float) -> void:
	_socket.poll()

	match _socket.get_ready_state():
		WebSocketPeer.STATE_OPEN:
			if not _connected:
				_connected = true
				print("[voice] Connected to backend")
			_receive_packets()
		WebSocketPeer.STATE_CLOSED:
			if _connected:
				var code := _socket.get_close_code()
				var reason := _socket.get_close_reason()
				print("[voice] Disconnected  code=%d  reason=%s" % [code, reason])
				_connected = false

	# Push-to-talk recording (SPACE held)
	if _recording and _audio_capture:
		var frames_available := _audio_capture.get_frames_available()
		if frames_available > 0:
			var audio_data: PackedVector2Array = _audio_capture.get_buffer(frames_available)
			for frame in audio_data:
				_recording_buffer.append((frame.x + frame.y) / 2.0)

	# Wake word state machine (runs when not push-to-talk recording and not playing TTS)
	if wake_word_enabled and not _recording and _audio_capture and not audio_player.playing:
		_process_wake_word(delta)


# ------ Audio Recording Setup ------

func _setup_audio_recording() -> void:
	# Create recording bus if it doesn't exist
	var bus_idx := AudioServer.get_bus_index(RECORDING_BUS_NAME)
	if bus_idx == -1:
		bus_idx = AudioServer.bus_count
		AudioServer.add_bus(bus_idx)
		AudioServer.set_bus_name(bus_idx, RECORDING_BUS_NAME)

	# Add AudioEffectCapture to the bus
	var capture_effect := AudioEffectCapture.new()
	capture_effect.buffer_length = 2.0  # 2 second buffer
	AudioServer.add_bus_effect(bus_idx, capture_effect)
	_audio_capture = capture_effect

	# Create microphone input player
	_microphone_player = AudioStreamPlayer.new()
	add_child(_microphone_player)
	_microphone_player.stream = AudioStreamMicrophone.new()
	_microphone_player.bus = RECORDING_BUS_NAME
	_microphone_player.play()  # Start capturing immediately

	# Mute the bus so we don't hear ourselves
	AudioServer.set_bus_mute(bus_idx, true)

	print("[voice] Audio recording setup complete (microphone active)")


# ------ Wake Word State Machine ------

func _process_wake_word(delta: float) -> void:
	if _audio_capture == null:
		return

	var frames_available := _audio_capture.get_frames_available()
	if frames_available == 0:
		return

	var audio_data: PackedVector2Array = _audio_capture.get_buffer(frames_available)

	# Compute RMS of this chunk
	var sum_sq: float = 0.0
	for frame in audio_data:
		var mono: float = (frame.x + frame.y) / 2.0
		sum_sq += mono * mono
	var rms: float = sqrt(sum_sq / audio_data.size())

	# Audio-based time for this chunk (more accurate than frame delta)
	var chunk_duration: float = float(audio_data.size()) / MIX_RATE

	match _wake_state:
		WakeState.IDLE:
			# Discard frames, just monitor level
			if rms > SPEECH_THRESHOLD:
				print("[voice] Speech detected (RMS: %.4f) → LISTENING" % rms)
				_wake_state = WakeState.LISTENING
				_wake_buffer.clear()
				_silence_timer = 0.0
				_listen_timer = 0.0
				# Keep these frames as the start of speech
				for frame in audio_data:
					_wake_buffer.append((frame.x + frame.y) / 2.0)

		WakeState.LISTENING:
			# Accumulate frames
			for frame in audio_data:
				_wake_buffer.append((frame.x + frame.y) / 2.0)

			_listen_timer += chunk_duration

			# Auto-send if max listen duration exceeded
			if _listen_timer >= MAX_LISTEN_DURATION:
				print("[voice] Max listen duration (%.0fs) reached, sending... (%d samples)" % [_listen_timer, _wake_buffer.size()])
				_wake_state = WakeState.PROCESSING
				_send_audio_to_backend(_wake_buffer, true)
				return

			if rms < SILENCE_THRESHOLD:
				_silence_timer += chunk_duration
				if _silence_timer >= SILENCE_DURATION:
					print("[voice] Silence detected (%.1fs), sending wake word audio... (%d samples)" % [_silence_timer, _wake_buffer.size()])
					_wake_state = WakeState.PROCESSING
					_send_audio_to_backend(_wake_buffer, true)
			else:
				_silence_timer = 0.0

		WakeState.PROCESSING:
			# Discard frames while waiting for backend response
			pass


# ------ Recording Control ------

func start_recording() -> void:
	if _recording:
		push_warning("[voice] Already recording")
		return

	if _audio_capture == null:
		push_error("[voice] Audio capture not initialized")
		return

	print("[voice] Starting recording...")
	_recording = true
	_recording_buffer.clear()
	_audio_capture.clear_buffer()


func stop_recording() -> void:
	if not _recording:
		push_warning("[voice] Not recording")
		return

	print("[voice] Stopping recording...")
	_recording = false

	# Capture any remaining frames
	var frames_available := _audio_capture.get_frames_available()
	if frames_available > 0:
		var audio_data: PackedVector2Array = _audio_capture.get_buffer(frames_available)
		for frame in audio_data:
			_recording_buffer.append((frame.x + frame.y) / 2.0)

	print("[voice] Total captured: %d samples (%.2f seconds at %d Hz)" % [_recording_buffer.size(), float(_recording_buffer.size()) / MIX_RATE, MIX_RATE])

	# Debug: check audio levels
	if _recording_buffer.size() > 0:
		var min_val: float = _recording_buffer[0]
		var max_val: float = _recording_buffer[0]
		var sum_sq: float = 0.0
		for sample in _recording_buffer:
			min_val = min(min_val, sample)
			max_val = max(max_val, sample)
			sum_sq += sample * sample
		var rms: float = sqrt(sum_sq / _recording_buffer.size())
		print("[voice] Audio levels — min: %.6f  max: %.6f  RMS: %.6f" % [min_val, max_val, rms])
		if rms < 0.001:
			push_warning("[voice] Audio is essentially SILENT — microphone may not be working")

	# Send to backend
	if _recording_buffer.size() > 0:
		_send_audio_to_backend(_recording_buffer)
	else:
		push_warning("[voice] No audio captured")


# ------ WebSocket Communication ------

func _send_audio_to_backend(audio_frames: PackedFloat32Array, wake_word_mode: bool = false) -> void:
	if _socket.get_ready_state() != WebSocketPeer.STATE_OPEN:
		push_warning("[voice] WebSocket not connected")
		if wake_word_mode:
			_wake_state = WakeState.IDLE
		return

	# Convert float32 audio to 16-bit PCM WAV
	var wav_bytes := _frames_to_wav(audio_frames, MIX_RATE)

	# Encode to base64
	var audio_b64 := Marshalls.raw_to_base64(wav_bytes)

	# Send to backend
	var payload := {
		"type": "audio",
		"data": audio_b64,
		"user_id": user_id,
		"language": "en",
		"wake_word_mode": wake_word_mode
	}

	var json_str := JSON.stringify(payload)
	print("[voice] Sending %d bytes of audio (JSON size: %d chars, wake_word: %s)..." % [wav_bytes.size(), json_str.length(), str(wake_word_mode)])
	var send_result := _socket.send_text(json_str)
	if send_result != OK:
		push_error("[voice] Failed to send: error %d" % send_result)
		if wake_word_mode:
			_wake_state = WakeState.IDLE
	else:
		print("[voice] Send successful")


func _receive_packets() -> void:
	while _socket.get_available_packet_count() > 0:
		var raw := _socket.get_packet().get_string_from_utf8()
		var parsed: Variant = JSON.parse_string(raw)
		if parsed == null:
			push_warning("[voice] Bad JSON from server: %s" % raw)
			continue
		_handle_message(parsed as Dictionary)


func _handle_message(msg: Dictionary) -> void:
	var msg_type: String = msg.get("type", "")

	match msg_type:
		"status":
			print("[voice] Status: %s" % msg.get("message", ""))

		"transcription":
			var text: String = msg.get("text", "")
			print("[voice] Transcription: %s" % text)
			transcription_received.emit(text)

		"emotion":
			var emotion: String = msg.get("value", "neutral")
			print("[voice] Emotion: %s" % emotion)
			emotion_received.emit(emotion)

		"reply":
			var text: String = msg.get("text", "")
			print("[voice] Reply: %s" % text)
			reply_received.emit(text)

		"audio":
			var audio_b64: String = msg.get("data", "")
			if audio_b64:
				play_audio_response(audio_b64)
			# Response complete — wait for audio to finish before returning to IDLE
			# (prevents mic from picking up TTS output and triggering a feedback loop)
			if _wake_state == WakeState.PROCESSING:
				_wait_for_playback_then_idle()

		"wake_word_rejected":
			print("[voice] Wake word not detected — discarding")
			_wake_state = WakeState.IDLE

		"error":
			push_warning("[voice] Error: %s" % msg.get("message", ""))
			if _wake_state == WakeState.PROCESSING:
				_wake_state = WakeState.IDLE

		_:
			print("[voice] Unhandled message type: %s" % msg_type)


# ------ Audio Playback ------

func play_audio_response(audio_b64: String) -> void:
	print("[voice] Playing audio response...")

	# Decode base64
	var wav_bytes := Marshalls.base64_to_raw(audio_b64)

	# Parse WAV and create AudioStreamWAV
	var stream := _wav_bytes_to_stream(wav_bytes)
	if stream == null:
		push_error("[voice] Failed to parse WAV audio")
		return

	# Play
	audio_player.stream = stream
	audio_player.play()
	audio_response_received.emit()

	print("[voice] Audio playback started")


func _wait_for_playback_then_idle() -> void:
	# Wait for audio to finish playing before returning to IDLE.
	# This prevents the mic from picking up TTS speaker output.
	if audio_player.playing:
		await audio_player.finished
	# Drain the mic capture buffer so stale TTS-contaminated audio is discarded
	if _audio_capture:
		var stale := _audio_capture.get_frames_available()
		if stale > 0:
			_audio_capture.get_buffer(stale)
	_wake_state = WakeState.IDLE
	print("[voice] Playback finished — returning to IDLE")


# ------ Audio Conversion Helpers ------

func _frames_to_wav(frames: PackedFloat32Array, sample_rate: int) -> PackedByteArray:
	"""Convert float32 audio frames to WAV format (16-bit PCM)."""
	var wav := PackedByteArray()

	# WAV header
	var data_size := frames.size() * 2  # 2 bytes per sample (16-bit)
	var file_size := 36 + data_size

	# RIFF header
	wav.append_array("RIFF".to_ascii_buffer())
	wav.append_array(_int32_to_bytes(file_size))
	wav.append_array("WAVE".to_ascii_buffer())

	# fmt chunk
	wav.append_array("fmt ".to_ascii_buffer())
	wav.append_array(_int32_to_bytes(16))  # fmt chunk size
	wav.append_array(_int16_to_bytes(1))   # PCM format
	wav.append_array(_int16_to_bytes(1))   # Mono
	wav.append_array(_int32_to_bytes(sample_rate))
	wav.append_array(_int32_to_bytes(sample_rate * 2))  # Byte rate
	wav.append_array(_int16_to_bytes(2))   # Block align
	wav.append_array(_int16_to_bytes(16))  # Bits per sample

	# data chunk
	wav.append_array("data".to_ascii_buffer())
	wav.append_array(_int32_to_bytes(data_size))

	# Convert float32 to int16
	for sample in frames:
		var int_sample := int(clamp(sample * 32767.0, -32768.0, 32767.0))
		wav.append_array(_int16_to_bytes(int_sample))

	return wav


func _wav_bytes_to_stream(wav_bytes: PackedByteArray) -> AudioStreamWAV:
	"""Parse WAV bytes and create AudioStreamWAV."""
	if wav_bytes.size() < 44:
		push_error("WAV file too small")
		return null

	# Parse WAV header (skip validation for brevity)
	var sample_rate: int = _bytes_to_int32(wav_bytes.slice(24, 28))
	var bits_per_sample: int = _bytes_to_int16(wav_bytes.slice(34, 36))
	var num_channels: int = _bytes_to_int16(wav_bytes.slice(22, 24))

	# Extract audio data (starts at byte 44)
	var audio_data := wav_bytes.slice(44)

	# Create stream
	var stream := AudioStreamWAV.new()
	stream.data = audio_data
	stream.mix_rate = sample_rate

	# Set format based on bits per sample
	if bits_per_sample == 8:
		stream.format = AudioStreamWAV.FORMAT_8_BITS
	elif bits_per_sample == 16:
		stream.format = AudioStreamWAV.FORMAT_16_BITS
	else:
		stream.format = AudioStreamWAV.FORMAT_16_BITS

	# Set stereo/mono
	stream.stereo = (num_channels == 2)

	return stream


# ------ Binary Helpers ------

func _int16_to_bytes(value: int) -> PackedByteArray:
	var bytes := PackedByteArray()
	bytes.append(value & 0xFF)
	bytes.append((value >> 8) & 0xFF)
	return bytes


func _int32_to_bytes(value: int) -> PackedByteArray:
	var bytes := PackedByteArray()
	bytes.append(value & 0xFF)
	bytes.append((value >> 8) & 0xFF)
	bytes.append((value >> 16) & 0xFF)
	bytes.append((value >> 24) & 0xFF)
	return bytes


func _bytes_to_int16(bytes: PackedByteArray) -> int:
	return bytes[0] | (bytes[1] << 8)


func _bytes_to_int32(bytes: PackedByteArray) -> int:
	return bytes[0] | (bytes[1] << 8) | (bytes[2] << 16) | (bytes[3] << 24)


# ------ Helpers ------

func _read_env(key: String, fallback: String) -> String:
	var paths: Array[String] = []
	var exe_dir := OS.get_executable_path().get_base_dir()
	paths.append(exe_dir.path_join(".env"))
	paths.append(exe_dir.get_base_dir().path_join(".env"))
	paths.append("res://../.env")
	paths.append("res://.env")

	for path in paths:
		if not FileAccess.file_exists(path):
			continue
		var file := FileAccess.open(path, FileAccess.READ)
		if file == null:
			continue
		while not file.eof_reached():
			var line := file.get_line().strip_edges()
			if line.begins_with(key + "="):
				return line.substr(key.length() + 1)
	return fallback
