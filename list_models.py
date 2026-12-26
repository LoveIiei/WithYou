#!/usr/bin/env python3
"""List all available Google Generative AI models"""

import os
from dotenv import load_dotenv
from google import genai

load_dotenv()
GOOGLE_API_KEY = os.getenv("GOOGLE_API_KEY")

if not GOOGLE_API_KEY:
    print("ERROR: GOOGLE_API_KEY not found in .env")
    exit(1)

client = genai.Client(api_key=GOOGLE_API_KEY)

print("=" * 80)
print("AVAILABLE GOOGLE GENERATIVE AI MODELS")
print("=" * 80)

print("\n🔹 ALL MODELS:")
print("-" * 80)
try:
    models = client.models.list()
    for model in models:
        print(f"Name: {model.name}")
        print(f"  Display Name: {model.display_name if hasattr(model, 'display_name') else 'N/A'}")
        print(f"  Supported methods: {model.supported_generation_methods if hasattr(model, 'supported_generation_methods') else 'N/A'}")
        print()
except Exception as e:
    print(f"Error listing models: {e}")
    print("\nTrying alternative approach...")

    # Alternative: Just try known embedding models
    print("\n🔹 TESTING KNOWN EMBEDDING MODELS:")
    print("-" * 80)
    test_models = [
        "embedding-001",
        "text-embedding-004",
        "models/embedding-001",
        "models/text-embedding-004",
        "embedding-gecko-001",
        "text-embedding-preview-0409"
    ]

    for model_name in test_models:
        try:
            # Try to use the model
            result = client.models.get(name=model_name)
            print(f"✓ {model_name} - FOUND")
            print(f"  {result}")
        except Exception as e:
            print(f"✗ {model_name} - {str(e)[:100]}")
