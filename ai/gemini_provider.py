"""PulseWatch AI - Google Gemini Provider"""
from __future__ import annotations

import asyncio

from ai.base import AIProviderError, BaseAIProvider

CALL_TIMEOUT_SECONDS = 25


class GeminiProvider(BaseAIProvider):
    name = "gemini"

    async def _call_raw(self, system_prompt: str, user_prompt: str, max_tokens: int = 1200, json_mode: bool = True) -> str:
        try:
            import google.generativeai as genai
            from google.api_core import exceptions as gexc
        except ImportError as exc:  # pragma: no cover
            raise AIProviderError(self.name, "unknown", f"google-generativeai SDK not installed: {exc}")

        genai.configure(api_key=self.api_key)

        generation_config = {
            "max_output_tokens": max_tokens,
            "temperature": 0.2,
        }
        if json_mode:
            generation_config["response_mime_type"] = "application/json"

        model = genai.GenerativeModel(model_name=self.model, system_instruction=system_prompt)

        try:
            response = await asyncio.wait_for(
                model.generate_content_async(user_prompt, generation_config=generation_config),
                timeout=CALL_TIMEOUT_SECONDS,
            )
        except asyncio.TimeoutError:
            raise AIProviderError(self.name, "timeout", f"Gemini call exceeded {CALL_TIMEOUT_SECONDS}s")
        except gexc.Unauthenticated as exc:
            raise AIProviderError(self.name, "invalid_key", str(exc))
        except gexc.PermissionDenied as exc:
            raise AIProviderError(self.name, "invalid_key", str(exc))
        except gexc.ResourceExhausted as exc:
            raise AIProviderError(self.name, "quota_exceeded", str(exc))
        except gexc.TooManyRequests as exc:
            raise AIProviderError(self.name, "rate_limit", str(exc))
        except gexc.DeadlineExceeded as exc:
            raise AIProviderError(self.name, "timeout", str(exc))
        except gexc.ServiceUnavailable as exc:
            raise AIProviderError(self.name, "provider_outage", str(exc))
        except gexc.GoogleAPICallError as exc:
            raise AIProviderError(self.name, "unknown", str(exc))

        try:
            text = response.text
        except Exception as exc:  # noqa: BLE001 - blocked/empty candidates raise here
            raise AIProviderError(self.name, "malformed_json", f"Gemini returned no usable text: {exc}")

        if not text or not text.strip():
            raise AIProviderError(self.name, "malformed_json", "Gemini returned an empty response.")
        return text.strip()
