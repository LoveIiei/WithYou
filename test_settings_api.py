"""
Test script for settings API endpoints.
Run this after starting the service to verify settings endpoints work correctly.
"""

import requests
import json
import os

API_KEY = os.getenv("API_SECRET_KEY", "your-secret-key-here")
BASE_URL = "http://localhost:5000"
TEST_USER_ID = "test_user_123"


def test_get_settings():
    """Test GET /api/settings - should return default settings for new user."""
    print("\n1. Testing GET /api/settings...")
    response = requests.get(
        f"{BASE_URL}/api/settings",
        params={"user_id": TEST_USER_ID, "api_key": API_KEY}
    )
    print(f"Status: {response.status_code}")
    if response.status_code == 200:
        data = response.json()
        print(f"Settings retrieved: {json.dumps(data, indent=2)}")
    else:
        print(f"Error: {response.text}")


def test_get_category():
    """Test GET /api/settings/{category} - get specific category."""
    print("\n2. Testing GET /api/settings/features...")
    response = requests.get(
        f"{BASE_URL}/api/settings/features",
        params={"user_id": TEST_USER_ID, "api_key": API_KEY}
    )
    print(f"Status: {response.status_code}")
    if response.status_code == 200:
        data = response.json()
        print(f"Features: {json.dumps(data, indent=2)}")
    else:
        print(f"Error: {response.text}")


def test_update_category():
    """Test PUT /api/settings/category - update specific category."""
    print("\n3. Testing PUT /api/settings/category (enable voice)...")

    payload = {
        "user_id": TEST_USER_ID,
        "category": "general",
        "settings": {
            "theme": "dark",
            "language": "en",
            "timezone": "America/New_York",
            "voice_enabled": True,  # Enable voice
            "auto_start_voice": False
        }
    }

    response = requests.put(
        f"{BASE_URL}/api/settings/category",
        params={"api_key": API_KEY},
        json=payload
    )
    print(f"Status: {response.status_code}")
    print(f"Response: {response.json()}")


def test_update_features():
    """Test updating feature toggles."""
    print("\n4. Testing feature toggle updates...")

    payload = {
        "user_id": TEST_USER_ID,
        "category": "features",
        "settings": {
            "reminders": True,
            "insights": True,
            "screen_analysis": True,  # Enable screen analysis
            "context_awareness": True,
            "desktop_control": True,
            "news_digest": False,
            "habit_tracking": True,
            "time_tracking": False,
            "clipboard_manager": True,
            "focus_timer": True
        }
    }

    response = requests.put(
        f"{BASE_URL}/api/settings/category",
        params={"api_key": API_KEY},
        json=payload
    )
    print(f"Status: {response.status_code}")
    print(f"Response: {response.json()}")


def test_update_llm_settings():
    """Test LLM configuration updates."""
    print("\n5. Testing LLM settings update...")

    payload = {
        "user_id": TEST_USER_ID,
        "category": "llm",
        "settings": {
            "model": "gemini-2.0-flash-exp",
            "temperature": 0.8,
            "max_tokens": 4096,
            "streaming": True,
            "use_tools": True,
            "memory_lookback": 15
        }
    }

    response = requests.put(
        f"{BASE_URL}/api/settings/category",
        params={"api_key": API_KEY},
        json=payload
    )
    print(f"Status: {response.status_code}")
    print(f"Response: {response.json()}")


def test_reset_settings():
    """Test POST /api/settings/reset - reset to defaults."""
    print("\n6. Testing POST /api/settings/reset...")

    response = requests.post(
        f"{BASE_URL}/api/settings/reset",
        params={"user_id": TEST_USER_ID, "api_key": API_KEY}
    )
    print(f"Status: {response.status_code}")
    print(f"Response: {response.json()}")


def test_invalid_category():
    """Test error handling for invalid category."""
    print("\n7. Testing invalid category error handling...")

    response = requests.get(
        f"{BASE_URL}/api/settings/invalid_category",
        params={"user_id": TEST_USER_ID, "api_key": API_KEY}
    )
    print(f"Status: {response.status_code}")
    print(f"Response: {response.json()}")


if __name__ == "__main__":
    print("=" * 60)
    print("Settings API Test Suite")
    print("=" * 60)

    try:
        # Run all tests
        test_get_settings()
        test_get_category()
        test_update_category()
        test_update_features()
        test_update_llm_settings()

        # Verify changes persisted
        print("\n" + "=" * 60)
        print("Verifying changes persisted...")
        test_get_settings()

        # Test reset
        test_reset_settings()

        # Test error handling
        test_invalid_category()

        print("\n" + "=" * 60)
        print("✓ All tests completed!")
        print("=" * 60)

    except requests.exceptions.ConnectionError:
        print("\n❌ Error: Could not connect to server at", BASE_URL)
        print("Make sure the service is running: cd service && python main.py")
    except Exception as e:
        print(f"\n❌ Test failed with error: {e}")
