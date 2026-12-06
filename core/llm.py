import os
from typing import Optional


class LLMClient:
    """
    Unified text/JSON completion with Gemini as primary and Groq as fallback.

    Gemini (free tier) gives noticeably better narrative but has tight quotas,
    so any Gemini error/quota exhaustion transparently falls back to Groq. This
    keeps unattended daily runs alive.
    """

    GEMINI_MODEL = "gemini-flash-latest"
    GROQ_MODEL = "openai/gpt-oss-120b"
    GROQ_FALLBACK_MODELS = (
        "openai/gpt-oss-120b",
        "openai/gpt-oss-20b",
        "qwen/qwen3.8-27b",
    )
    GROQ_MAX_TOKENS = 8192

    def __init__(self) -> None:
        self.gemini_key = os.environ.get("GEMINI_KEY") or os.environ.get("GEMINI_API_KEY")
        self.groq_key = os.environ.get("GROQ_API_KEY")
        self._gemini = None
        self._groq = None
        if not self.gemini_key and not self.groq_key:
            raise RuntimeError(
                "No LLM key found. Set GEMINI_KEY and/or GROQ_API_KEY in .env."
            )

    # ------------------------------------------------------------------ Gemini
    def _gemini_client(self):
        if self._gemini is None:
            from google import genai  # lazy import
            self._gemini = genai.Client(api_key=self.gemini_key)
        return self._gemini

    def _gemini_complete(self, system: str, user: str, json_mode: bool, temperature: float) -> str:
        from google.genai import types

        client = self._gemini_client()
        config = types.GenerateContentConfig(
            system_instruction=system,
            temperature=temperature,
            response_mime_type="application/json" if json_mode else "text/plain",
        )
        resp = client.models.generate_content(
            model=self.GEMINI_MODEL, contents=user, config=config
        )
        text = resp.text
        if not text:
            raise RuntimeError("Gemini returned empty text.")
        return text

    # ------------------------------------------------------------------ Groq
    def _groq_client(self):
        if self._groq is None:
            from groq import Groq  # lazy import
            self._groq = Groq()
        return self._groq

    def _groq_complete(self, system: str, user: str, json_mode: bool, temperature: float) -> str:
        from groq import BadRequestError

        client = self._groq_client()
        env_model = os.environ.get("GROQ_MODEL", "").strip()
        models = [env_model] if env_model else []
        for m in self.GROQ_FALLBACK_MODELS:
            if m not in models:
                models.append(m)

        last_err: Optional[Exception] = None
        for model in models:
            kwargs = dict(
                model=model,
                messages=[
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
                temperature=temperature,
                max_completion_tokens=self.GROQ_MAX_TOKENS,
            )
            if json_mode:
                kwargs["response_format"] = {"type": "json_object"}
            try:
                completion = client.chat.completions.create(**kwargs)
                return completion.choices[0].message.content or ""
            except BadRequestError as e:
                # Recover Groq's pre-validator failed_generation payload when possible.
                payload = getattr(e, "body", None)
                if isinstance(payload, dict):
                    err = payload.get("error", {})
                    if isinstance(err, dict) and err.get("code") == "json_validate_failed":
                        gen = err.get("failed_generation")
                        if isinstance(gen, str) and gen.strip():
                            return gen
                last_err = e
            except Exception as e:
                last_err = e
        raise last_err if last_err else RuntimeError("Groq completion failed.")

    # ------------------------------------------------------------------ public
    def complete(
        self,
        system: str,
        user: str,
        json_mode: bool = False,
        temperature: float = 0.8,
    ) -> str:
        """Return a completion string, preferring Gemini and falling back to Groq."""
        last_error: Optional[Exception] = None

        if self.gemini_key:
            try:
                return self._gemini_complete(system, user, json_mode, temperature)
            except Exception as e:
                last_error = e
                print(f"[llm] Gemini failed ({type(e).__name__}: {str(e)[:120]}); "
                      "falling back to Groq.")

        if self.groq_key:
            try:
                return self._groq_complete(system, user, json_mode, temperature)
            except Exception as e:
                last_error = e
                print(f"[llm] Groq failed ({type(e).__name__}: {str(e)[:120]}).")

        raise RuntimeError(f"All LLM providers failed. Last error: {last_error}")


if __name__ == "__main__":
    from dotenv import load_dotenv

    load_dotenv()
    llm = LLMClient()
    out = llm.complete(
        system="You are a terse assistant.",
        user="Reply with exactly: OK",
    )
    print("Result:", repr(out.strip()[:80]))
