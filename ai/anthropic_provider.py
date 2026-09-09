"""PulseWatch AI - Anthropic Claude Provider"""
from __future__ import annotations

import asyncio

from ai.base import AIProviderError, BaseAIProvider

CALL_TIMEOUT_SECONDS = 25


class AnthropicProvider(BaseAIProvider):
    name = "anthropic"

    async def _call_raw(self, system_prompt: str, user_prompt: str, max_tokens: int = 1200, json_mode: bool = True) -> str:
        try:
            from anthropic import AsyncAnthropic
            import anthropic as anthropic_module
        except ImportError as exc:  # pragma: no cover
            raise AIProviderError(self.name, "unknown", f"anthropic SDK not installed: {exc}")

        client = AsyncAnthropic(api_key=self.api_key)
        effective_user_prompt = user_prompt
        if json_mode:
            effective_user_prompt += "\n\nRespond with ONLY the JSON object, no other text."

        try:
            response = await asyncio.wait_for(
                client.messages.create(
                    model=self.model,
                    max_tokens=max_tokens,
                    system=system_prompt,
                    messages=[{"role": "user", "content": effective_user_prompt}],
                    temperature=0.2,
                ),
                timeout=CALL_TIMEOUT_SECONDS,
            )
        except asyncio.TimeoutError:
            raise AIProviderError(self.name, "timeout", f"Anthropic call exceeded {CALL_TIMEOUT_SECONDS}s")
        except anthropic_module.AuthenticationError as exc:
            raise AIProviderError(self.name, "invalid_key", str(exc))
        except anthropic_module.RateLimitError as exc:
            raise AIProviderError(self.name, "rate_limit", str(exc))
        except anthropic_module.APITimeoutError as exc:
            raise AIProviderError(self.name, "timeout", str(exc))
        except anthropic_module.APIConnectionError as exc:
            raise AIProviderError(self.name, "connection_error", str(exc))
        except anthropic_module.APIStatusError as exc:
            category = "provider_outage" if exc.status_code >= 500 else "unknown"
            raise AIProviderError(self.name, category, str(exc))
        finally:
            await client.close()

        parts = [block.text for block in response.content if getattr(block, "type", None) == "text"]
        text = "\n".join(parts).strip()
        if not text:
            raise AIProviderError(self.name, "malformed_json", "Claude returned an empty response.")
        return text
