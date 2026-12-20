"""
tests/test_phase3_integrations.py

Regression tests for Phase 3 (`P3-INT-02`, `P3-INT-03`, `P3-INT-04`):
1. `weather_service` uses `settings.OPEN_METEO_BASE_URL`.
2. `maps_service` uses `settings.OSRM_BASE_URL`.
3. `Settings` resolves `OLLAMA_BASE_URL` fallback when `OLLAMA_URL` unset.
4. `LLMClient.get_langchain_llm` respects `ollama`/`local`/`groq` fallback safely.
"""

from types import SimpleNamespace
from unittest.mock import patch


def test_01_weather_service_uses_configured_open_meteo_url(monkeypatch):
    from backend.services import weather_service

    monkeypatch.setattr(weather_service.settings, "OPEN_METEO_BASE_URL", "https://custom-meteo.example.com")
    seen_urls = []

    def _fake_get(url, timeout=4):
        seen_urls.append(url)
        return SimpleNamespace(status_code=200, json=lambda: {"current": {"temperature_2m": 29.0, "relative_humidity_2m": 55.0}})

    with patch("backend.services.weather_service.requests.get", side_effect=_fake_get):
        res = weather_service.get_current_weather("Nashik")
        assert res["success"] is True
        assert seen_urls and seen_urls[0].startswith("https://custom-meteo.example.com/v1/forecast")


def test_02_maps_service_uses_configured_osrm_url(monkeypatch):
    from backend.services import maps_service

    maps_service._ROUTE_CACHE.clear()
    monkeypatch.setattr(maps_service.settings, "OSRM_BASE_URL", "https://custom-osrm.example.com")
    seen_urls = []

    def _fake_get(url, timeout=3):
        seen_urls.append(url)
        return SimpleNamespace(
            status_code=200,
            json=lambda: {"routes": [{"distance": 50000, "duration": 3600, "legs": [{"steps": []}]}]},
        )

    with patch("backend.services.maps_service.requests.get", side_effect=_fake_get):
        res = maps_service.get_route_distance_and_duration("Nashik", "Pune")
        assert res["distance_km"] == 50.0
        assert seen_urls and seen_urls[0].startswith("https://custom-osrm.example.com/route/v1/driving/")


def test_03_config_ollama_base_url_fallback_and_langchain_llm(monkeypatch):
    from backend.core.config import Settings
    from llm.llm_client import LLMClient

    monkeypatch.delenv("OLLAMA_URL", raising=False)
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://custom-ollama:11434")
    s = Settings()
    assert s.OLLAMA_URL == "http://custom-ollama:11434"

    client = LLMClient()
    client.provider = "local"
    llm = client.get_langchain_llm()
    assert llm is not None

    # Groq gracefully falls back to Ollama when langchain_groq is absent or offline
    client.provider = "groq"
    client.groq_key = "gsk_test"
    llm_fallback = client.get_langchain_llm()
    assert llm_fallback is not None
