extends Control
## Settings UI — Tab-based interface for all 7 settings categories + Keybindings.
## Communicates with SettingsManager singleton.

@onready var _settings := SettingsManager as Node
@onready var _tab_container: TabContainer = $Panel/MarginContainer/VBoxContainer/TabContainer
@onready var _status_label: Label = $Panel/MarginContainer/VBoxContainer/StatusBar/StatusLabel

# Category UI nodes (will be populated in _ready)
var _ui_controls: Dictionary = {}

# Keybinding tab state
var _rebinding_action: String = ""
var _rebind_labels: Dictionary = {}   # action_id → Label
var _rebind_buttons: Dictionary = {}  # action_id → Button

const KEYBINDING_ACTIONS: Array = [
	{"id": "next_page",          "label": "Next Page"},
	{"id": "previous_page",      "label": "Previous Page"},
	{"id": "screenshot",         "label": "Screenshot"},
	{"id": "toggle_settings",    "label": "Open Settings"},
	{"id": "voice_push_to_talk", "label": "Voice (Push to Talk)"},
	{"id": "mute_toggle",        "label": "Mute Toggle"},
]

func _ready() -> void:
	# Connect to settings manager signals
	_settings.settings_updated.connect(_on_settings_loaded)
	_settings.settings_error.connect(_on_settings_error)

	# Setup UI controls references
	_setup_ui_references()

	# Fetch settings from backend
	_show_status("Loading settings...")
	_settings.fetch_settings()

	# Build the Keybindings tab programmatically
	_build_keybindings_tab()

	# Connect reset button
	$Panel/MarginContainer/VBoxContainer/ButtonBar/ResetButton.pressed.connect(_on_reset_pressed)
	$Panel/MarginContainer/VBoxContainer/ButtonBar/CloseButton.pressed.connect(_on_close_pressed)


## Setup references to all UI controls
func _setup_ui_references() -> void:
	# General tab
	_ui_controls["general"] = {
		"theme": $Panel/MarginContainer/VBoxContainer/TabContainer/General/ScrollContainer/VBoxContainer/ThemeContainer/ThemeOption,
		"language": $Panel/MarginContainer/VBoxContainer/TabContainer/General/ScrollContainer/VBoxContainer/LanguageContainer/LanguageOption,
		"timezone": $Panel/MarginContainer/VBoxContainer/TabContainer/General/ScrollContainer/VBoxContainer/TimezoneContainer/TimezoneLineEdit,
		"voice_enabled": $Panel/MarginContainer/VBoxContainer/TabContainer/General/ScrollContainer/VBoxContainer/VoiceEnabledContainer/VoiceEnabledCheck,
		"auto_start_voice": $Panel/MarginContainer/VBoxContainer/TabContainer/General/ScrollContainer/VBoxContainer/AutoStartVoiceContainer/AutoStartVoiceCheck,
	}

	# Features tab
	_ui_controls["features"] = {
		"reminders": $Panel/MarginContainer/VBoxContainer/TabContainer/Features/ScrollContainer/VBoxContainer/RemindersCheck,
		"insights": $Panel/MarginContainer/VBoxContainer/TabContainer/Features/ScrollContainer/VBoxContainer/InsightsCheck,
		"screen_analysis": $Panel/MarginContainer/VBoxContainer/TabContainer/Features/ScrollContainer/VBoxContainer/ScreenAnalysisCheck,
		"camera_enabled": $Panel/MarginContainer/VBoxContainer/TabContainer/Features/ScrollContainer/VBoxContainer/CameraEnabledCheck,
		"context_awareness": $Panel/MarginContainer/VBoxContainer/TabContainer/Features/ScrollContainer/VBoxContainer/ContextAwarenessCheck,
		"desktop_control": $Panel/MarginContainer/VBoxContainer/TabContainer/Features/ScrollContainer/VBoxContainer/DesktopControlCheck,
		"news_digest": $Panel/MarginContainer/VBoxContainer/TabContainer/Features/ScrollContainer/VBoxContainer/NewsDigestCheck,
		"habit_tracking": $Panel/MarginContainer/VBoxContainer/TabContainer/Features/ScrollContainer/VBoxContainer/HabitTrackingCheck,
		"time_tracking": $Panel/MarginContainer/VBoxContainer/TabContainer/Features/ScrollContainer/VBoxContainer/TimeTrackingCheck,
		"clipboard_manager": $Panel/MarginContainer/VBoxContainer/TabContainer/Features/ScrollContainer/VBoxContainer/ClipboardManagerCheck,
		"focus_timer": $Panel/MarginContainer/VBoxContainer/TabContainer/Features/ScrollContainer/VBoxContainer/FocusTimerCheck,
	}

	# LLM tab
	_ui_controls["llm"] = {
		"model": $Panel/MarginContainer/VBoxContainer/TabContainer/LLM/ScrollContainer/VBoxContainer/ModelContainer/ModelLineEdit,
		"temperature": $Panel/MarginContainer/VBoxContainer/TabContainer/LLM/ScrollContainer/VBoxContainer/TemperatureContainer/TemperatureSlider,
		"max_tokens": $Panel/MarginContainer/VBoxContainer/TabContainer/LLM/ScrollContainer/VBoxContainer/MaxTokensContainer/MaxTokensSpinBox,
		"streaming": $Panel/MarginContainer/VBoxContainer/TabContainer/LLM/ScrollContainer/VBoxContainer/StreamingCheck,
		"use_tools": $Panel/MarginContainer/VBoxContainer/TabContainer/LLM/ScrollContainer/VBoxContainer/UseToolsCheck,
		"memory_lookback": $Panel/MarginContainer/VBoxContainer/TabContainer/LLM/ScrollContainer/VBoxContainer/MemoryLookbackContainer/MemoryLookbackSpinBox,
	}

	# Privacy tab
	_ui_controls["privacy"] = {
		"store_conversations": $Panel/MarginContainer/VBoxContainer/TabContainer/Privacy/ScrollContainer/VBoxContainer/StoreConversationsCheck,
		"retention_days": $Panel/MarginContainer/VBoxContainer/TabContainer/Privacy/ScrollContainer/VBoxContainer/RetentionDaysContainer/RetentionDaysSpinBox,
		"allow_analytics": $Panel/MarginContainer/VBoxContainer/TabContainer/Privacy/ScrollContainer/VBoxContainer/AllowAnalyticsCheck,
		"auto_insights": $Panel/MarginContainer/VBoxContainer/TabContainer/Privacy/ScrollContainer/VBoxContainer/AutoInsightsCheck,
	}

	# Notifications tab
	_ui_controls["notifications"] = {
		"enabled": $Panel/MarginContainer/VBoxContainer/TabContainer/Notifications/ScrollContainer/VBoxContainer/EnabledCheck,
		"reminders": $Panel/MarginContainer/VBoxContainer/TabContainer/Notifications/ScrollContainer/VBoxContainer/RemindersCheck,
		"insights": $Panel/MarginContainer/VBoxContainer/TabContainer/Notifications/ScrollContainer/VBoxContainer/InsightsCheck,
		"news_digest": $Panel/MarginContainer/VBoxContainer/TabContainer/Notifications/ScrollContainer/VBoxContainer/NewsDigestCheck,
		"quiet_hours_start": $Panel/MarginContainer/VBoxContainer/TabContainer/Notifications/ScrollContainer/VBoxContainer/QuietHoursStartContainer/QuietHoursStartLineEdit,
		"quiet_hours_end": $Panel/MarginContainer/VBoxContainer/TabContainer/Notifications/ScrollContainer/VBoxContainer/QuietHoursEndContainer/QuietHoursEndLineEdit,
		"priority_threshold": $Panel/MarginContainer/VBoxContainer/TabContainer/Notifications/ScrollContainer/VBoxContainer/PriorityThresholdContainer/PriorityThresholdSpinBox,
	}

	# Desktop tab
	_ui_controls["desktop"] = {
		"music_player": $Panel/MarginContainer/VBoxContainer/TabContainer/Desktop/ScrollContainer/VBoxContainer/MusicPlayerContainer/MusicPlayerLineEdit,
		"default_music_volume": $Panel/MarginContainer/VBoxContainer/TabContainer/Desktop/ScrollContainer/VBoxContainer/DefaultMusicVolumeContainer/DefaultMusicVolumeSlider,
		"screenshot_save_path": $Panel/MarginContainer/VBoxContainer/TabContainer/Desktop/ScrollContainer/VBoxContainer/ScreenshotSavePathContainer/ScreenshotSavePathLineEdit,
		"clipboard_history_limit": $Panel/MarginContainer/VBoxContainer/TabContainer/Desktop/ScrollContainer/VBoxContainer/ClipboardHistoryLimitContainer/ClipboardHistoryLimitSpinBox,
	}

	# Connect change signals for auto-save
	_connect_change_signals()


## Connect all UI control signals to auto-save on change
func _connect_change_signals() -> void:
	# General
	_ui_controls["general"]["theme"].item_selected.connect(func(_idx): _save_category("general"))
	_ui_controls["general"]["language"].item_selected.connect(func(_idx): _save_category("general"))
	_ui_controls["general"]["timezone"].text_changed.connect(func(_text): _save_category_debounced("general"))
	_ui_controls["general"]["voice_enabled"].toggled.connect(func(_val): _save_category("general"))
	_ui_controls["general"]["auto_start_voice"].toggled.connect(func(_val): _save_category("general"))

	# Update slider value labels in real-time
	_ui_controls["llm"]["temperature"].value_changed.connect(func(val):
		$Panel/MarginContainer/VBoxContainer/TabContainer/LLM/ScrollContainer/VBoxContainer/TemperatureContainer/ValueLabel.text = "%.1f" % val
	)
	_ui_controls["desktop"]["default_music_volume"].value_changed.connect(func(val):
		$Panel/MarginContainer/VBoxContainer/TabContainer/Desktop/ScrollContainer/VBoxContainer/DefaultMusicVolumeContainer/ValueLabel.text = "%d" % val
	)

	# Features (all checkboxes)
	for key in _ui_controls["features"]:
		_ui_controls["features"][key].toggled.connect(func(_val): _save_category("features"))

	# LLM
	_ui_controls["llm"]["model"].text_changed.connect(func(_text): _save_category_debounced("llm"))
	_ui_controls["llm"]["temperature"].value_changed.connect(func(_val): _save_category("llm"))
	_ui_controls["llm"]["max_tokens"].value_changed.connect(func(_val): _save_category("llm"))
	_ui_controls["llm"]["streaming"].toggled.connect(func(_val): _save_category("llm"))
	_ui_controls["llm"]["use_tools"].toggled.connect(func(_val): _save_category("llm"))
	_ui_controls["llm"]["memory_lookback"].value_changed.connect(func(_val): _save_category("llm"))

	# Privacy
	_ui_controls["privacy"]["store_conversations"].toggled.connect(func(_val): _save_category("privacy"))
	_ui_controls["privacy"]["retention_days"].value_changed.connect(func(_val): _save_category("privacy"))
	_ui_controls["privacy"]["allow_analytics"].toggled.connect(func(_val): _save_category("privacy"))
	_ui_controls["privacy"]["auto_insights"].toggled.connect(func(_val): _save_category("privacy"))

	# Notifications
	_ui_controls["notifications"]["enabled"].toggled.connect(func(_val): _save_category("notifications"))
	_ui_controls["notifications"]["reminders"].toggled.connect(func(_val): _save_category("notifications"))
	_ui_controls["notifications"]["insights"].toggled.connect(func(_val): _save_category("notifications"))
	_ui_controls["notifications"]["news_digest"].toggled.connect(func(_val): _save_category("notifications"))
	_ui_controls["notifications"]["quiet_hours_start"].text_changed.connect(func(_text): _save_category_debounced("notifications"))
	_ui_controls["notifications"]["quiet_hours_end"].text_changed.connect(func(_text): _save_category_debounced("notifications"))
	_ui_controls["notifications"]["priority_threshold"].value_changed.connect(func(_val): _save_category("notifications"))

	# Desktop
	_ui_controls["desktop"]["music_player"].text_changed.connect(func(_text): _save_category_debounced("desktop"))
	_ui_controls["desktop"]["default_music_volume"].value_changed.connect(func(_val): _save_category("desktop"))
	_ui_controls["desktop"]["screenshot_save_path"].text_changed.connect(func(_text): _save_category_debounced("desktop"))
	_ui_controls["desktop"]["clipboard_history_limit"].value_changed.connect(func(_val): _save_category("desktop"))


## Load settings into UI controls
func _on_settings_loaded(settings_data: Dictionary) -> void:
	print("[SettingsUI] Loading settings into UI")

	# Block signals during load to prevent auto-save
	_block_signals(true)

	# General
	if "general" in settings_data:
		var gen = settings_data["general"]
		_ui_controls["general"]["theme"].selected = ["dark", "light", "auto"].find(gen.get("theme", "dark"))
		_ui_controls["general"]["language"].selected = ["en", "es", "fr", "de", "zh"].find(gen.get("language", "en"))
		_ui_controls["general"]["timezone"].text = gen.get("timezone", "UTC")
		_ui_controls["general"]["voice_enabled"].button_pressed = gen.get("voice_enabled", false)
		_ui_controls["general"]["auto_start_voice"].button_pressed = gen.get("auto_start_voice", false)

	# Features
	if "features" in settings_data:
		var feat = settings_data["features"]
		for key in _ui_controls["features"]:
			_ui_controls["features"][key].button_pressed = feat.get(key, false)

	# LLM
	if "llm" in settings_data:
		var llm = settings_data["llm"]
		_ui_controls["llm"]["model"].text = llm.get("model", "gemini-2.0-flash-exp")
		_ui_controls["llm"]["temperature"].value = llm.get("temperature", 0.7)
		_ui_controls["llm"]["max_tokens"].value = llm.get("max_tokens", 8192)
		_ui_controls["llm"]["streaming"].button_pressed = llm.get("streaming", true)
		_ui_controls["llm"]["use_tools"].button_pressed = llm.get("use_tools", true)
		_ui_controls["llm"]["memory_lookback"].value = llm.get("memory_lookback", 10)

	# Privacy
	if "privacy" in settings_data:
		var priv = settings_data["privacy"]
		_ui_controls["privacy"]["store_conversations"].button_pressed = priv.get("store_conversations", true)
		_ui_controls["privacy"]["retention_days"].value = priv.get("retention_days", 90)
		_ui_controls["privacy"]["allow_analytics"].button_pressed = priv.get("allow_analytics", true)
		_ui_controls["privacy"]["auto_insights"].button_pressed = priv.get("auto_insights", true)

	# Notifications
	if "notifications" in settings_data:
		var notif = settings_data["notifications"]
		_ui_controls["notifications"]["enabled"].button_pressed = notif.get("enabled", true)
		_ui_controls["notifications"]["reminders"].button_pressed = notif.get("reminders", true)
		_ui_controls["notifications"]["insights"].button_pressed = notif.get("insights", true)
		_ui_controls["notifications"]["news_digest"].button_pressed = notif.get("news_digest", false)
		_ui_controls["notifications"]["quiet_hours_start"].text = notif.get("quiet_hours_start", "22:00")
		_ui_controls["notifications"]["quiet_hours_end"].text = notif.get("quiet_hours_end", "07:00")
		_ui_controls["notifications"]["priority_threshold"].value = notif.get("priority_threshold", 3)

	# Desktop
	if "desktop" in settings_data:
		var desk = settings_data["desktop"]
		_ui_controls["desktop"]["music_player"].text = desk.get("music_player", "mpv")
		_ui_controls["desktop"]["default_music_volume"].value = desk.get("default_music_volume", 70)
		_ui_controls["desktop"]["screenshot_save_path"].text = desk.get("screenshot_save_path", "~/Pictures/Screenshots")
		_ui_controls["desktop"]["clipboard_history_limit"].value = desk.get("clipboard_history_limit", 100)

	# Keybindings — update labels in the programmatically built tab
	if "keybindings" in settings_data:
		var kb = settings_data["keybindings"]
		for action_id in _rebind_labels:
			if kb.has(action_id):
				_rebind_labels[action_id].text = kb[action_id]

	# Unblock signals
	_block_signals(false)

	_show_status("Settings loaded successfully", 3.0)


## Save a specific category to backend
func _save_category(category: String) -> void:
	var category_data := _extract_category_data(category)
	print("[SettingsUI] Saving category '%s': %v" % [category, category_data])

	_settings.update_category(category, category_data)
	_show_status("Saving %s..." % category, 1.0)


## Debounced save (for text inputs)
var _save_timers: Dictionary = {}

func _save_category_debounced(category: String) -> void:
	# Cancel existing timer if any
	if category in _save_timers and _save_timers[category] != null:
		_save_timers[category].stop()

	# Create new timer
	var timer := get_tree().create_timer(0.5)
	_save_timers[category] = timer
	await timer.timeout
	_save_category(category)


## Extract category data from UI controls
func _extract_category_data(category: String) -> Dictionary:
	var data := {}

	match category:
		"general":
			data["theme"] = ["dark", "light", "auto"][_ui_controls["general"]["theme"].selected]
			data["language"] = ["en", "es", "fr", "de", "zh"][_ui_controls["general"]["language"].selected]
			data["timezone"] = _ui_controls["general"]["timezone"].text
			data["voice_enabled"] = _ui_controls["general"]["voice_enabled"].button_pressed
			data["auto_start_voice"] = _ui_controls["general"]["auto_start_voice"].button_pressed

		"features":
			for key in _ui_controls["features"]:
				data[key] = _ui_controls["features"][key].button_pressed

		"llm":
			data["model"] = _ui_controls["llm"]["model"].text
			data["temperature"] = _ui_controls["llm"]["temperature"].value
			data["max_tokens"] = int(_ui_controls["llm"]["max_tokens"].value)
			data["streaming"] = _ui_controls["llm"]["streaming"].button_pressed
			data["use_tools"] = _ui_controls["llm"]["use_tools"].button_pressed
			data["memory_lookback"] = int(_ui_controls["llm"]["memory_lookback"].value)

		"privacy":
			data["store_conversations"] = _ui_controls["privacy"]["store_conversations"].button_pressed
			data["retention_days"] = int(_ui_controls["privacy"]["retention_days"].value)
			data["exclude_topics"] = []  # TODO: Add list editor
			data["allow_analytics"] = _ui_controls["privacy"]["allow_analytics"].button_pressed
			data["auto_insights"] = _ui_controls["privacy"]["auto_insights"].button_pressed

		"notifications":
			data["enabled"] = _ui_controls["notifications"]["enabled"].button_pressed
			data["reminders"] = _ui_controls["notifications"]["reminders"].button_pressed
			data["insights"] = _ui_controls["notifications"]["insights"].button_pressed
			data["news_digest"] = _ui_controls["notifications"]["news_digest"].button_pressed
			data["quiet_hours_start"] = _ui_controls["notifications"]["quiet_hours_start"].text
			data["quiet_hours_end"] = _ui_controls["notifications"]["quiet_hours_end"].text
			data["priority_threshold"] = int(_ui_controls["notifications"]["priority_threshold"].value)

		"desktop":
			data["music_player"] = _ui_controls["desktop"]["music_player"].text
			data["default_music_volume"] = int(_ui_controls["desktop"]["default_music_volume"].value)
			data["screenshot_save_path"] = _ui_controls["desktop"]["screenshot_save_path"].text
			data["clipboard_history_limit"] = int(_ui_controls["desktop"]["clipboard_history_limit"].value)

	return data


## Block/unblock all control signals
func _block_signals(block: bool) -> void:
	for category in _ui_controls.values():
		for control in category.values():
			if control is BaseButton or control is Range or control is LineEdit:
				control.set_block_signals(block)


## Show status message
func _show_status(message: String, duration: float = 2.0) -> void:
	_status_label.text = message
	_status_label.modulate = Color(1, 1, 1, 1)

	# Fade out after duration
	await get_tree().create_timer(duration).timeout
	var tween := create_tween()
	tween.tween_property(_status_label, "modulate:a", 0.0, 0.5)


## Build the Keybindings tab in code (no .tscn required)
func _build_keybindings_tab() -> void:
	var scroll := ScrollContainer.new()
	scroll.name = "Keybindings"
	scroll.size_flags_vertical = Control.SIZE_EXPAND_FILL

	var vbox := VBoxContainer.new()
	vbox.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	vbox.add_theme_constant_override("separation", 8)
	scroll.add_child(vbox)

	var header := Label.new()
	header.text = "Hotkey Bindings"
	header.add_theme_font_size_override("font_size", 16)
	vbox.add_child(header)

	var separator := HSeparator.new()
	vbox.add_child(separator)

	for action_info in KEYBINDING_ACTIONS:
		var action_id: String = action_info["id"]

		var hbox := HBoxContainer.new()
		hbox.add_theme_constant_override("separation", 12)

		var action_label := Label.new()
		action_label.text = action_info["label"]
		action_label.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		hbox.add_child(action_label)

		var binding_label := Label.new()
		binding_label.text = "(loading…)"
		binding_label.custom_minimum_size.x = 160
		binding_label.add_theme_color_override("font_color", Color(0.7, 0.9, 1.0))
		hbox.add_child(binding_label)
		_rebind_labels[action_id] = binding_label

		var rebind_btn := Button.new()
		rebind_btn.text = "Rebind"
		rebind_btn.custom_minimum_size.x = 90
		rebind_btn.pressed.connect(_start_rebind.bind(action_id))
		hbox.add_child(rebind_btn)
		_rebind_buttons[action_id] = rebind_btn

		vbox.add_child(hbox)

	_tab_container.add_child(scroll)


## Convert an InputEventKey to a binding string like "ctrl+shift+s"
func _event_to_key_string(event: InputEventKey) -> String:
	var parts: Array[String] = []
	if event.ctrl_pressed:
		parts.append("ctrl")
	if event.shift_pressed:
		parts.append("shift")
	if event.alt_pressed:
		parts.append("alt")
	parts.append(OS.get_keycode_string(event.keycode).to_lower())
	return "+".join(parts)


## Begin listening for a new key for the given action
func _start_rebind(action_id: String) -> void:
	# Cancel any existing rebind first
	if not _rebinding_action.is_empty() and _rebind_buttons.has(_rebinding_action):
		_rebind_buttons[_rebinding_action].text = "Rebind"
	_rebinding_action = action_id
	_rebind_buttons[action_id].text = "Press any key…"


## Cancel current rebind (Escape pressed)
func _cancel_rebind() -> void:
	if _rebind_buttons.has(_rebinding_action):
		_rebind_buttons[_rebinding_action].text = "Rebind"
	_rebinding_action = ""


## Finish rebind: save new binding string and persist to backend
func _finish_rebind(key_str: String) -> void:
	var action_id := _rebinding_action
	_rebinding_action = ""
	_rebind_buttons[action_id].text = "Rebind"
	_rebind_labels[action_id].text = key_str

	var kb_data: Dictionary = _settings.get_keybindings()
	kb_data[action_id] = key_str
	_settings.update_category("keybindings", kb_data)
	_show_status("Saved binding: %s → %s" % [action_id, key_str], 2.0)


## Capture key events while a rebind is in progress
func _input(event: InputEvent) -> void:
	if _rebinding_action.is_empty():
		return
	if not event is InputEventKey or not event.pressed:
		return
	get_viewport().set_input_as_handled()
	if event.keycode == KEY_ESCAPE:
		_cancel_rebind()
	else:
		_finish_rebind(_event_to_key_string(event))


## Handle settings error
func _on_settings_error(error_msg: String) -> void:
	_show_status("Error: %s" % error_msg, 5.0)
	_status_label.modulate = Color(1, 0.3, 0.3, 1)


## Reset button pressed
func _on_reset_pressed() -> void:
	_show_status("Resetting to defaults...", 2.0)
	_settings.reset_settings()


## Close button pressed
func _on_close_pressed() -> void:
	queue_free()
