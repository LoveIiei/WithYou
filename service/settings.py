"""
Settings service — manages user preferences, feature toggles, and configuration.
Provides type-safe models and CRUD operations for user_settings table.
"""

import logging
from typing import Optional

from pydantic import BaseModel, Field

from database import db

logger = logging.getLogger(__name__)


# --- SETTINGS MODELS ---

class GeneralSettings(BaseModel):
    """General app preferences."""
    theme: str = Field(default="dark", description="UI theme: dark, light, auto")
    language: str = Field(default="en", description="Interface language code")
    timezone: str = Field(default="UTC", description="User timezone for scheduling")
    voice_enabled: bool = Field(default=False, description="Enable voice input/output")
    auto_start_voice: bool = Field(default=False, description="Auto-start voice mode on launch")


class FeatureToggles(BaseModel):
    """Feature enable/disable flags."""
    reminders: bool = Field(default=True, description="Enable reminder system")
    insights: bool = Field(default=True, description="Enable proactive insights")
    screen_analysis: bool = Field(default=False, description="Enable screen capture & vision analysis")
    camera_enabled: bool = Field(default=False, description="Enable webcam vision (off by default for privacy)")
    context_awareness: bool = Field(default=True, description="Track active window for context")
    desktop_control: bool = Field(default=True, description="Allow music/app control")
    news_digest: bool = Field(default=False, description="Enable news digest feature")
    habit_tracking: bool = Field(default=False, description="Enable habit tracking")
    time_tracking: bool = Field(default=False, description="Enable time/app usage tracking")
    clipboard_manager: bool = Field(default=False, description="Enable clipboard history")
    focus_timer: bool = Field(default=False, description="Enable focus/Pomodoro timer")
    gesture_control: bool = Field(default=False, description="Enable hand gesture mouse control")


class LLMSettings(BaseModel):
    """LLM configuration."""
    model: str = Field(default="gemini-3.5-flash", description="Model ID")
    temperature: float = Field(default=0.7, ge=0.0, le=2.0, description="Sampling temperature")
    max_tokens: int = Field(default=8192, ge=256, le=100000, description="Max output tokens")
    streaming: bool = Field(default=True, description="Enable streaming responses")
    use_tools: bool = Field(default=True, description="Allow LLM to use tools")
    memory_lookback: int = Field(default=10, ge=0, le=50, description="Number of memories to retrieve")


class PersonaDefinition(BaseModel):
    """Custom persona configuration."""
    name: str = Field(description="Persona name")
    system_prompt: str = Field(description="System prompt override")
    temperature: Optional[float] = Field(default=None, description="Optional temperature override")
    greeting: str = Field(default="Hello! How can I help you?", description="Initial greeting")


class PersonasSettings(BaseModel):
    """Persona management."""
    active_persona: str = Field(default="default", description="Currently active persona")
    custom_personas: dict[str, PersonaDefinition] = Field(default_factory=dict, description="User-defined personas")


class PrivacySettings(BaseModel):
    """Privacy and data retention controls."""
    store_conversations: bool = Field(default=True, description="Save chat history to memory")
    retention_days: int = Field(default=90, ge=1, le=365, description="Days to keep memories")
    exclude_topics: list[str] = Field(default_factory=list, description="Topics to never store")
    allow_analytics: bool = Field(default=True, description="Allow anonymous usage analytics")
    auto_insights: bool = Field(default=True, description="Auto-extract insights from conversations")


class NotificationSettings(BaseModel):
    """Notification preferences."""
    enabled: bool = Field(default=True, description="Enable all notifications")
    reminders: bool = Field(default=True, description="Reminder notifications")
    insights: bool = Field(default=True, description="Insight notifications")
    news_digest: bool = Field(default=False, description="News digest notifications")
    quiet_hours_start: str = Field(default="22:00", description="Quiet hours start time (HH:MM)")
    quiet_hours_end: str = Field(default="07:00", description="Quiet hours end time (HH:MM)")
    priority_threshold: int = Field(default=3, ge=1, le=5, description="Min priority for notifications")


class DesktopSettings(BaseModel):
    """Desktop control preferences."""
    music_player: str = Field(default="mpv", description="Preferred music player")
    default_music_volume: int = Field(default=70, ge=0, le=100, description="Default volume level")
    screenshot_save_path: str = Field(default="~/Pictures/Screenshots", description="Screenshot save location")
    clipboard_history_limit: int = Field(default=100, ge=10, le=1000, description="Max clipboard items to track")
    camera_device_index: int = Field(default=0, ge=0, le=10, description="Camera device index")
    camera_comment_interval: int = Field(default=60, ge=15, le=600, description="Min seconds between proactive camera comments")
    camera_detail_interval: int = Field(default=30, ge=10, le=300, description="Seconds between Gemini scene descriptions")
    gesture_sensitivity: float = Field(default=1.5, ge=0.1, le=5.0, description="Gesture cursor sensitivity")
    gesture_smoothing: float = Field(default=0.5, ge=0.0, le=0.95, description="Cursor smoothing (0=raw, 0.95=very smooth)")
    gesture_device_index: int = Field(default=0, ge=0, le=10, description="Camera device for gesture control")


class KeybindingSettings(BaseModel):
    """Configurable hotkey bindings (lowercase, '+'-separated modifiers)."""
    next_page:           str = "right"
    previous_page:       str = "left"
    screenshot:          str = "ctrl+shift+s"
    toggle_settings:     str = "ctrl+comma"
    voice_push_to_talk:  str = "space"
    mute_toggle:         str = "ctrl+m"


class UserSettings(BaseModel):
    """Complete user settings structure."""
    general: GeneralSettings = Field(default_factory=GeneralSettings)
    features: FeatureToggles = Field(default_factory=FeatureToggles)
    llm: LLMSettings = Field(default_factory=LLMSettings)
    personas: PersonasSettings = Field(default_factory=PersonasSettings)
    privacy: PrivacySettings = Field(default_factory=PrivacySettings)
    notifications: NotificationSettings = Field(default_factory=NotificationSettings)
    desktop: DesktopSettings = Field(default_factory=DesktopSettings)
    keybindings: KeybindingSettings = Field(default_factory=KeybindingSettings)


# --- DEFAULT SETTINGS ---

def get_default_settings() -> UserSettings:
    """Get default settings for new users."""
    return UserSettings()


# --- DATABASE OPERATIONS ---

async def get_user_settings(user_id: str) -> UserSettings:
    """Retrieve user settings, falling back to defaults (missing fields get defaults too)."""
    try:
        async with db() as conn:
            stored = await conn.fetchval("SELECT settings FROM user_settings WHERE user_id = $1", user_id)
        return UserSettings(**stored) if stored else get_default_settings()
    except Exception as e:
        logger.error(f"Error fetching settings for {user_id}: {e}")
        return get_default_settings()


async def update_user_settings(user_id: str, settings: UserSettings) -> bool:
    """Upsert all user settings."""
    try:
        async with db() as conn:
            await conn.execute("""
                INSERT INTO user_settings (user_id, settings, updated_at)
                VALUES ($1, $2, NOW())
                ON CONFLICT (user_id) DO UPDATE
                SET settings = $2, updated_at = NOW()
            """, user_id, settings.model_dump())
        return True
    except Exception as e:
        logger.error(f"Error updating settings for {user_id}: {e}")
        return False


async def update_settings_category(user_id: str, category: str, category_data: BaseModel) -> bool:
    """Replace one settings category, keeping the others."""
    current = await get_user_settings(user_id)
    if category not in UserSettings.model_fields:
        logger.warning(f"Invalid settings category: {category}")
        return False
    setattr(current, category, category_data)
    return await update_user_settings(user_id, current)


async def reset_user_settings(user_id: str) -> bool:
    """Reset user settings to defaults."""
    return await update_user_settings(user_id, get_default_settings())
