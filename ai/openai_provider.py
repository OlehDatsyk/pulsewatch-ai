"""PulseWatch AI - OpenAI Provider"""
from __future__ import annotations

import asyncio

from ai.base import AIProviderError, BaseAIProvider

CALL_TIMEOUT_SECONDS = 25


class OpenAIProvider(BaseAIProvider):
    name = "openai"

    async def _call_raw(self, system_prompt: str, user_prompt: str, max_tokens: int = 1200, json_mode: bool = True) -> str:
        try:
            from openai import AsyncOpenAI
            import openai as openai_module
        except ImportError as exc:  # pragma: no cover
            raise AIProviderError(self.name, "unknown", f"openai SDK not installed: {exc}")

        client = AsyncOpenAI(api_key=self.api_key)
        kwargs = {}
        if json_mode:
            kwargs["response_format"] = {"type": "json_object"}
        try:
            response = await asyncio.wait_for(
                client.chat.completions.create(
                    model=self.model,
                    messages=[
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_prompt},
                    ],
                    max_tokens=max_tokens,
                    temperature=0.2,
                    **kwargs,
                ),
                timeout=CALL_TIMEOUT_SECONDS,
            )
        except asyncio.TimeoutError:
            raise AIProviderError(self.name, "timeout", f"OpenAI call exceeded {CALL_TIMEOUT_SECONDS}s")
        except openai_module.AuthenticationError as exc:
            raise AIProviderError(self.name, "invalid_key", str(exc))
        except openai_module.RateLimitError as exc:
            msg = str(exc)
            category = "quota_exceeded" if "quota" in msg.lower() else "rate_limit"
            raise AIProviderError(self.name, category, msg)
        except openai_module.APITimeoutError as exc:
            raise AIProviderError(self.name, "timeout", str(exc))
        except openai_module.APIConnectionError as exc:
            raise AIProviderError(self.name, "connection_error", str(exc))
        except openai_module.APIStatusError as exc:
            category = "provider_outage" if exc.status_code >= 500 else "unknown"
            raise AIProviderError(self.name, category, str(exc))
        finally:
            await client.close()

        content = response.choices[0].message.content or ""
        if not content:
            raise AIProviderError(self.name, "malformed_json", "OpenAI returned an empty response.")
        return content
