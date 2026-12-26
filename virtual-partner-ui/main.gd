extends Node2D

## WebSocket connection to the Python backend.
## Handles chat communication, emotion packets, and window dragging.

const WS_URL := "ws://localhost:5000/ws/chat?api_key=%s"

@export var api_key: String = ""

var _socket := WebSocketPeer.new()
var _dragging := false
var _drag_offset := Vector2i.ZERO
var _connected := false

# Keybinding state — loaded from backend settings
var _keybindings: Dictionary = {}
var _voice_held := false

# Active expression: param ID to set to 30 each frame (empty = neutral)
var _active_expression_param: String = ""

# Transparency on hover
var _hover_transparency: float = 0.3  # Opacity when hovering (0.0 = fully transparent, 1.0 = opaque)
var _normal_transparency: float = 1.0
var _target_modulate_alpha: float = 1.0
var _fade_speed: float = 5.0

# HoverDetector reference (to handle resize)
var _hover_detector: Control = null

# Emotion zoom animation
var _zoom_tween: Tween = null
var _original_sprite_position: Vector2 = Vector2.ZERO
var _original_sprite_scale: Vector2 = Vector2.ONE
var _zoom_scale: float = 1.5  # How much to zoom in (1.5 = 150%)
var _zoom_duration: float = 0.3  # Time to zoom in (seconds)
var _zoom_hold_duration: float = 1.5  # Time to hold zoom (seconds)
var _zoom_out_duration: float = 0.4  # Time to zoom back out (seconds)
var _face_offset_pixels: float = 1100.0  # Distance from model center to face in model-space pixels (adjust this!)

# ------ Lifecycle ------

func _ready() -> void:
	# Increase inbound buffer for proactive messages with TTS audio
	_socket.inbound_buffer_size = 2 * 1024 * 1024  # 2MB
	get_tree().get_root().set_transparent_background(true)

	# Initialize sprite modulate alpha and store original transform
	if $Sprite2D:
		$Sprite2D.modulate.a = _normal_transparency
		_original_sprite_position = $Sprite2D.position
		_original_sprite_scale = $Sprite2D.scale
		print("[hover] Initial sprite alpha: %.2f" % $Sprite2D.modulate.a)
		print("[zoom] Original position: %v, scale: %v" % [_original_sprite_position, _original_sprite_scale])

	if api_key.is_empty():
		api_key = _read_env("API_SECRET_KEY", "")
	if api_key.is_empty():
		push_warning("No api_key set — WebSocket auth will fail")
	else:
		print("[ws] Using API key: %s..." % api_key.substr(0, 10))

	var url := WS_URL % api_key
	print("[ws] Connecting to: %s" % url.replace(api_key, "***"))
	var err := _socket.connect_to_url(url)
	if err != OK:
		push_error("WebSocket connect_to_url failed: %d" % err)
	else:
		print("[ws] connect_to_url returned OK, waiting for connection...")

	# Load keybindings from backend settings
	SettingsManager.settings_updated.connect(_on_settings_loaded)
	SettingsManager.fetch_settings()

	# Connect voice chat signals
	if $VoiceChat:
		$VoiceChat.emotion_received.connect(_on_voice_emotion_received)
		print("[voice] Signals connected")

	# Add hover detection area (covers entire window)
	# Use CanvasLayer to ensure it's in front and covers the whole viewport
	var canvas_layer = CanvasLayer.new()
	canvas_layer.layer = 100  # Put it on top
	add_child(canvas_layer)

	_hover_detector = Control.new()
	_hover_detector.name = "HoverDetector"
	_hover_detector.mouse_filter = Control.MOUSE_FILTER_PASS  # Detect hover but allow clicks through
	_hover_detector.set_anchors_preset(Control.PRESET_FULL_RECT)
	# Ensure it covers the entire viewport
	_hover_detector.size = get_viewport_rect().size
	canvas_layer.add_child(_hover_detector)
	_hover_detector.mouse_entered.connect(_on_mouse_entered)
	_hover_detector.mouse_exited.connect(_on_mouse_exited)

	print("[hover] HoverDetector setup complete (size: %v)" % _hover_detector.size)

	# Connect to window resize event
	get_tree().get_root().size_changed.connect(_on_viewport_size_changed)


func _process(_delta: float) -> void:
	_socket.poll()

	match _socket.get_ready_state():
		WebSocketPeer.STATE_CONNECTING:
			pass
		WebSocketPeer.STATE_OPEN:
			if not _connected:
				_connected = true
				print("[ws] Connected to backend")
			_receive_packets()
		WebSocketPeer.STATE_CLOSING:
			pass
		WebSocketPeer.STATE_CLOSED:
			if _connected:
				var code := _socket.get_close_code()
				var reason := _socket.get_close_reason()
				print("[ws] Disconnected  code=%d  reason=%s" % [code, reason])
				_connected = false
			set_process(false)

	# Apply expression parameters every frame (Cubism resets them each frame)
	_apply_expression()

	# Smooth transparency fade on hover
	var sprite = $Sprite2D
	if sprite:
		var old_alpha = sprite.modulate.a
		sprite.modulate.a = lerp(sprite.modulate.a, _target_modulate_alpha, _fade_speed * _delta)
		# Debug: print when alpha changes significantly
		if abs(old_alpha - sprite.modulate.a) > 0.01:
			print("[hover] Alpha: %.2f → %.2f (target: %.2f)" % [old_alpha, sprite.modulate.a, _target_modulate_alpha])

# ------ WebSocket ------

func _receive_packets() -> void:
	while _socket.get_available_packet_count() > 0:
		var raw := _socket.get_packet().get_string_from_utf8()
		print("[ws] Raw packet: %s" % raw)
		var parsed: Variant = JSON.parse_string(raw)
		if parsed == null:
			push_warning("Bad JSON from server: %s" % raw)
			continue
		_handle_message(parsed as Dictionary)


func _handle_message(msg: Dictionary) -> void:
	# Tool-status update
	if msg.has("status") and msg["status"] == "processing_tool":
		print("[ws] Tool running: %s" % msg.get("tool", ""))
		return

	# Final reply
	if msg.has("reply"):
		var reply: String = msg["reply"]
		var memories: int = msg.get("memories_used", 0)
		print("[ws] Reply (memories=%d): %s" % [memories, reply])
		return

	# Emotion packet (for Live2D hook)
	if msg.has("type") and msg["type"] == "emotion":
		change_expression(msg.get("value", "neutral"))
		return

	# Proactive message (insights, screen comments, reminders)
	if msg.has("type") and msg["type"] == "proactive":
		var text: String = msg.get("text", "")
		var source: String = msg.get("source", "")
		var emotion: String = msg.get("emotion", "neutral")
		print("[ws] Proactive (%s): %s" % [source, text])
		change_expression(emotion)
		# Play TTS audio if included
		var audio_b64: String = msg.get("audio", "")
		if audio_b64 and $VoiceChat:
			$VoiceChat.play_audio_response(audio_b64)
		return

	# Error
	if msg.has("error"):
		push_warning("[ws] Error: %s" % msg["error"])
		return

	print("[ws] Unhandled message: %s" % str(msg))


## Send a chat message to the backend.
func send_chat(user_id: String, text: String) -> void:
	if _socket.get_ready_state() != WebSocketPeer.STATE_OPEN:
		push_warning("WebSocket not open — cannot send")
		return
	var payload := JSON.stringify({
		"user_id": user_id,
		"user_input": text,
	})
	_socket.send_text(payload)

func _apply_expression() -> void:
	var model = $Sprite2D/GDCubismUserModel
	if model == null:
		return
	for p in model.get_parameters():
		if p.id in EXPRESSION_PARAMS:
			if p.id == _active_expression_param:
				p.value = 30.0
			else:
				p.value = 0.0


# ------ Expression (Live2D) ------

# Maps emotion name → Live2D parameter ID
const EMOTION_TO_PARAM: Dictionary = {
	"happy": "Param55",     # 星星眼 (starry eyes)
	"sad": "Param59",       # 哭 (crying)
	"angry": "Param57",     # 生气 (angry marks)
	"surprised": "Param64", # 带眼镜 (big eyes)
	"confused": "Param43",  # 问号 (question mark)
	"nervous": "Param58",   # 脸红 (blushing)
	"shy": "Param44",       # 汗 (sweat)
	"smug": "Param11",      # 墨镜 (sunglasses)
	"dizzy": "Param56",     # 晕 (dizzy)
	"love": "Param54",      # 咧嘴笑 (grinning)
	"shocked": "Param64",   # 带眼镜 (big eyes)
	"excited": "Param55",   # Same as happy
}

# All expression param IDs (used to reset them)
const EXPRESSION_PARAMS: Array[String] = [
	"Param55", "Param59", "Param57", "Param43", "Param44",
	"Param58", "Param11", "Param56", "Param54", "Param64", "Param60",
]

## Zoom in on face to highlight emotion change
func _zoom_to_face() -> void:
	var sprite = $Sprite2D
	if sprite == null:
		return

	# Cancel any existing zoom animation
	if _zoom_tween and _zoom_tween.is_running():
		_zoom_tween.kill()

	# Get the GDCubismUserModel to find the actual rendered bounds
	var model = sprite.get_node_or_null("GDCubismUserModel")
	if model == null:
		print("[zoom] No model found, skipping zoom")
		return

	# Calculate target scale
	var target_scale = _original_sprite_scale * _zoom_scale

	# The model's position tells us where it's anchored on the Sprite2D
	var model_pos = model.position
	var model_scale = model.scale

	# Calculate face position in model space (face is above model center)
	# Convert our pixel offset to actual offset considering model scale
	var face_offset_in_sprite_space = -_face_offset_pixels * model_scale.y

	# The face is at local position (model center X, model Y + offset upward)
	var face_local_pos = Vector2(model_pos.x, model_pos.y + face_offset_in_sprite_space)

	# When sprite scales, this point moves: face_world = sprite_pos + face_local_pos * sprite_scale
	# Original face position: _original_sprite_position + face_local_pos * _original_sprite_scale
	# New face position if we don't move sprite: _original_sprite_position + face_local_pos * target_scale
	# Difference: face_local_pos * (target_scale - _original_sprite_scale)

	# To keep face at original position, move sprite by negative of this difference
	var scale_change = target_scale - _original_sprite_scale
	var position_correction = -(face_local_pos * scale_change)

	var target_position = _original_sprite_position + position_correction

	print("[zoom] Model pos: %v, scale: %v" % [model_pos, model_scale])
	print("[zoom] Face offset in sprite space: %.1f px, Face local pos: %v" % [face_offset_in_sprite_space, face_local_pos])
	print("[zoom] Starting zoom: scale %.3f → %.3f, pos %v → %v" % [_original_sprite_scale.x, target_scale.x, _original_sprite_position, target_position])

	# Create new tween
	_zoom_tween = create_tween()
	_zoom_tween.set_parallel(true)  # Animate position and scale simultaneously

	# Zoom in
	_zoom_tween.tween_property(sprite, "scale", target_scale, _zoom_duration).set_trans(Tween.TRANS_CUBIC).set_ease(Tween.EASE_OUT)
	_zoom_tween.tween_property(sprite, "position", target_position, _zoom_duration).set_trans(Tween.TRANS_CUBIC).set_ease(Tween.EASE_OUT)

	# Hold the zoom
	_zoom_tween.set_parallel(false)  # Sequential from here
	_zoom_tween.tween_interval(_zoom_hold_duration)

	# Zoom back out
	_zoom_tween.set_parallel(true)
	_zoom_tween.tween_property(sprite, "scale", _original_sprite_scale, _zoom_out_duration).set_trans(Tween.TRANS_CUBIC).set_ease(Tween.EASE_IN_OUT)
	_zoom_tween.tween_property(sprite, "position", _original_sprite_position, _zoom_out_duration).set_trans(Tween.TRANS_CUBIC).set_ease(Tween.EASE_IN_OUT)

	print("[zoom] Zoom animation started (in: %.1fs, hold: %.1fs, out: %.1fs)" % [_zoom_duration, _zoom_hold_duration, _zoom_out_duration])


## Called when the backend sends an emotion packet.
func change_expression(emotion_name: String) -> void:
	print("[expression] → %s" % emotion_name)

	# Skip zoom for neutral emotion
	var should_zoom = false

	if EMOTION_TO_PARAM.has(emotion_name):
		_active_expression_param = EMOTION_TO_PARAM[emotion_name]
		print("[expression] Active param: %s" % _active_expression_param)
		should_zoom = true
	else:
		_active_expression_param = ""
		print("[expression] Cleared (neutral)")

	# Trigger zoom animation to highlight emotion change
	if should_zoom:
		_zoom_to_face()

# ------ Keybinding Helpers ------

func _on_settings_loaded(settings: Dictionary) -> void:
	_keybindings = settings.get("keybindings", {})
	print("[keybindings] Loaded: %s" % str(_keybindings))


## Parse "ctrl+shift+s" → {modifiers: {ctrl, shift, alt}, key: "s"}
func _parse_binding(binding: String) -> Dictionary:
	var parts := binding.to_lower().split("+")
	var mods := {"ctrl": false, "shift": false, "alt": false}
	var key := ""
	for p in parts:
		if p in mods:
			mods[p] = true
		else:
			key = p
	return {"modifiers": mods, "key": key}


## Returns true if the InputEventKey matches the binding string.
func _event_matches(event: InputEventKey, binding: String) -> bool:
	if binding.is_empty():
		return false
	var b := _parse_binding(binding)
	if event.ctrl_pressed != b["modifiers"]["ctrl"]:
		return false
	if event.shift_pressed != b["modifiers"]["shift"]:
		return false
	if event.alt_pressed != b["modifiers"]["alt"]:
		return false
	var kname := OS.get_keycode_string(event.keycode).to_lower()
	return kname == b["key"] or kname == binding.split("+")[-1]


## Fire a named action via the backend /api/action endpoint.
func _call_backend_action(action: String) -> void:
	var http := HTTPRequest.new()
	add_child(http)
	var base_url := SettingsManager.API_BASE.replace("/api/settings", "/api/action")
	var url := "%s?api_key=%s" % [base_url, SettingsManager.api_key]
	var body := JSON.stringify({"action": action})
	http.request(url, ["Content-Type: application/json"], HTTPClient.METHOD_POST, body)
	http.request_completed.connect(func(_r, _c, _h, _b): http.queue_free())


# ------ Window Dragging & Input ------

func _input(event: InputEvent) -> void:
	if event is InputEventKey and event.pressed and not event.echo:
		# Toggle settings (local fast path)
		if _event_matches(event, _keybindings.get("toggle_settings", "ctrl+comma")):
			_toggle_settings()
			get_viewport().set_input_as_handled()
			return

		# Backend-dispatched actions
		for action in ["next_page", "previous_page"]:
			var binding: String = _keybindings.get(action, "")
			if binding and _event_matches(event, binding):
				_call_backend_action(action)
				get_viewport().set_input_as_handled()
				return

	# Voice push-to-talk (pressed + released)
	var voice_binding: String = _keybindings.get("voice_push_to_talk", "space")
	if event is InputEventKey:
		if _event_matches(event, voice_binding):
			if event.pressed and not _voice_held:
				_voice_held = true
				if $VoiceChat:
					$VoiceChat.start_recording()
				get_viewport().set_input_as_handled()
			elif not event.pressed and _voice_held:
				_voice_held = false
				if $VoiceChat:
					$VoiceChat.stop_recording()
				get_viewport().set_input_as_handled()
			return

	if event is InputEventMouseButton:
		if event.button_index == MOUSE_BUTTON_LEFT:
			if event.pressed:
				_dragging = true
				var win_pos := DisplayServer.window_get_position()
				var mouse_pos := DisplayServer.mouse_get_position()
				_drag_offset = mouse_pos - win_pos
			else:
				_dragging = false

	elif event is InputEventMouseMotion and _dragging:
		var mouse_pos := DisplayServer.mouse_get_position()
		DisplayServer.window_set_position(mouse_pos - _drag_offset)

# ------ Voice Chat Handlers ------

func _on_voice_emotion_received(emotion: String) -> void:
	print("[main] Voice emotion received: %s" % emotion)
	change_expression(emotion)


# ------ Helpers ------

## Try to read a value from a .env file.
## Checks: next to executable, parent dir, res://, res://../
func _read_env(key: String, fallback: String) -> String:
	var paths: Array[String] = []

	# For exported builds: next to the executable
	var exe_dir := OS.get_executable_path().get_base_dir()
	paths.append(exe_dir.path_join(".env"))
	paths.append(exe_dir.get_base_dir().path_join(".env"))

	# For editor runs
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


# ------ Hover Transparency ------

func _on_mouse_entered() -> void:
	print("[hover] Mouse entered — fading to transparent")
	_target_modulate_alpha = _hover_transparency

func _on_mouse_exited() -> void:
	print("[hover] Mouse exited — fading to opaque")
	_target_modulate_alpha = _normal_transparency

func _on_viewport_size_changed() -> void:
	if _hover_detector:
		_hover_detector.size = get_viewport_rect().size
		print("[hover] Viewport resized, HoverDetector size: %v" % _hover_detector.size)


# ------ Settings Window ------

func _toggle_settings() -> void:
	_open_settings()

func _open_settings() -> void:
	var url := "http://localhost:5000/settings"
	if not api_key.is_empty():
		url += "?api_key=%s" % api_key
	OS.shell_open(url)
	print("[settings] Opened settings in browser")
