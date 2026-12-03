# System Specification: Profile-Driven Media Engine

## Architecture Constraints
- **Language:** Python 3.11+ (Strictly modular OOP architecture).
- **Configuration Pattern:** All executions are driven by a root `config.json`. 
- **State Management:** Low-overhead stateless renders. Temporary files are wiped post-render.

## Core Libraries (100% Free Tools Only)
- **LLM/Orchestration:** `google-genai` (Using 'gemini-1.5-flash' Free Tier).
- **TTS:** `edge-tts` (Microsoft's free cloud TTS engine).
- **Asset Sourcing:** `requests` (Interfacing with the Pexels Video Search API).
- **Media Compositing:** `moviepy` (Interfacing with local system `ffmpeg`).
- **Publishing:** `google-api-python-client` (YouTube Data API v3).

## Directory Tree Requirement
media_engine/
├── config.json
├── main.py
├── core/
│   ├── __init__.py
│   ├── brain.py
│   ├── scraper.py
│   ├── compiler.py
│   └── publisher.py
├── output/
└── project_spec.md