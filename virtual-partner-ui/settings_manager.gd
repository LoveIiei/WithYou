extends Node
## Singleton for managing user settings via backend API.
## Handles fetching, updating, and caching settings.

signal settings_updated(settings: Dictionary)
signal settings_error(error_msg: String)

const API_BASE := "http://localhost:5000/api/settings"

@export var user_id: String = "default_user"
@export var api_key: String = ""

# Cached settings (all categories)
var settings: Dictionary = {}

# HTTP request nodes
var _http_get: HTTPRequest
var _http_update: HTTPRequest

func _ready() -> void:
	# Load API key from environment
	if api_key.is_empty():
		api_key = _read_env("API_SECRET_KEY", "")

	if api_key.is_empty():
		push_warning("[SettingsManager] No API key set")

	# Create HTTP request nodes
	_http_get = HTTPRequest.new()
	_http_get.name = "HTTPGet"
	add_child(_http_get)
	_http_get.request_completed.connect(_on_get_completed)

	_http_update = HTTPRequest.new()
	_http_update.name = "HTTPUpdate"
	add_child(_http_update)
	_http_update.request_completed.connect(_on_update_completed)

	print("[SettingsManager] Initialized")


## Fetch all settings from backend
func fetch_settings() -> void:
	var url := "%s?user_id=%s&api_key=%s" % [API_BASE, user_id, api_key]
	print("[SettingsManager] Fetching settings from: ", url.replace(api_key, "***"))

	var err := _http_get.request(url)
	if err != OK:
		push_error("[SettingsManager] HTTP request failed: %d" % err)
		settings_error.emit("Failed to fetch settings")


## Update a specific category (e.g., "general", "features")
func update_category(category: String, category_settings: Dictionary) -> void:
	var url := "%s/category?api_key=%s" % [API_BASE, api_key]
	var headers := ["Content-Type: application/json"]

	var payload := {
		"user_id": user_id,
		"category": category,
		"settings": category_settings
	}

	var body := JSON.stringify(payload)
	print("[SettingsManager] Updating category '%s': %s" % [category, body])

	var err := _http_update.request(url, headers, HTTPClient.METHOD_PUT, body)
	if err != OK:
		push_error("[SettingsManager] HTTP request failed: %d" % err)
		settings_error.emit("Failed to update settings")


## Update all settings at once
func update_all_settings(new_settings: Dictionary) -> void:
	var url := "%s?api_key=%s" % [API_BASE, api_key]
	var headers := ["Content-Type: application/json"]

	var payload := {
		"user_id": user_id,
		"settings": new_settings
	}

	var body := JSON.stringify(payload)
	print("[SettingsManager] Updating all settings")

	var err := _http_update.request(url, headers, HTTPClient.METHOD_PUT, body)
	if err != OK:
		push_error("[SettingsManager] HTTP request failed: %d" % err)
		settings_error.emit("Failed to update settings")


## Reset settings to defaults
func reset_settings() -> void:
	var url := "%s/reset?user_id=%s&api_key=%s" % [API_BASE, user_id, api_key]
	print("[SettingsManager] Resetting settings")

	var err := _http_update.request(url, [], HTTPClient.METHOD_POST)
	if err != OK:
		push_error("[SettingsManager] HTTP request failed: %d" % err)
		settings_error.emit("Failed to reset settings")
	else:
		# Refetch after reset
		await get_tree().create_timer(0.5).timeout
		fetch_settings()


## Get a specific category from cached settings
func get_category(category: String) -> Dictionary:
	if category in settings:
		return settings[category]
	return {}


## Convenience getter for keybindings category
func get_keybindings() -> Dictionary:
	return get_category("keybindings")


# ------ HTTP Response Handlers ------

func _on_get_completed(result: int, response_code: int, _headers: PackedStringArray, body: PackedByteArray) -> void:
	if result != HTTPRequest.RESULT_SUCCESS:
		push_error("[SettingsManager] HTTP request failed: %d" % result)
		settings_error.emit("Network error")
		return

	if response_code != 200:
		push_error("[SettingsManager] Server returned error: %d" % response_code)
		settings_error.emit("Server error: %d" % response_code)
		return

	var json_str := body.get_string_from_utf8()
	var json: Variant = JSON.parse_string(json_str)

	if json == null or not json is Dictionary:
		push_error("[SettingsManager] Invalid JSON response")
		settings_error.emit("Invalid server response")
		return

	if "settings" in json:
		settings = json["settings"]
		print("[SettingsManager] Settings loaded successfully")
		settings_updated.emit(settings)
	else:
		push_error("[SettingsManager] No 'settings' key in response")
		settings_error.emit("Invalid server response format")


func _on_update_completed(result: int, response_code: int, _headers: PackedStringArray, body: PackedByteArray) -> void:
	if result != HTTPRequest.RESULT_SUCCESS:
		push_error("[SettingsManager] HTTP request failed: %d" % result)
		settings_error.emit("Network error")
		return

	if response_code != 200:
		push_error("[SettingsManager] Server returned error: %d" % response_code)
		var json_str := body.get_string_from_utf8()
		push_error("[SettingsManager] Error response: %s" % json_str)
		settings_error.emit("Failed to save settings")
		return

	print("[SettingsManager] Settings updated successfully")
	# Refetch to sync with backend
	fetch_settings()


# ------ Utility ------

func _read_env(key: String, default: String) -> String:
	var env_path := "res://.env"
	if not FileAccess.file_exists(env_path):
		return default

	var file := FileAccess.open(env_path, FileAccess.READ)
	if file == null:
		return default

	while not file.eof_reached():
		var line := file.get_line().strip_edges()
		if line.begins_with(key + "="):
			var value := line.substr(key.length() + 1)
			# Strip quotes if present
			if value.begins_with('"') and value.ends_with('"'):
				value = value.substr(1, value.length() - 2)
			file.close()
			return value

	file.close()
	return default
