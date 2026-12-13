"""번역 엔진 (SS-3): DeepL(주), Google(대체).

외부로 나가는 것은 번역할 텍스트뿐이다 (CON-2).
"""
from __future__ import annotations

from typing import Any, Optional, Protocol, Tuple

TARGET_LANG = "KO"


class TranslationError(Exception):
    """엔진 호출 실패. permanent=True면 이번 실행 동안 다시 시도해도 소용없는 오류(키 오류, 한도 초과)."""
    def __init__(self, message: str, permanent: bool = False):
        super().__init__(message)
        self.permanent = permanent


class Engine(Protocol):
    name: str
    def translate(self, text: str) -> str: ...


class DeepLEngine:
    name = "deepl"
    _PERMANENT = {"QuotaExceededException", "AuthorizationException"}

    def __init__(self, api_key: str, translator: Any = None, formality: str = ""):
        if translator is None:
            import deepl                      # 무료 키(:fx)는 SDK가 알아서 무료 주소를 사용
            translator = deepl.Translator(api_key)
        self._tr = translator
        self.formality = formality            # "" / "prefer_more" / "prefer_less" (미지원 언어면 DeepL이 무시)
        self.context_ok = True                # context 거절되면 이번 실행에서는 끔
        self.formality_ok = True
        self.context_chars_sent = 0

    def translate(self, text: str) -> str:
        try:
            return self._tr.translate_text(text, target_lang=TARGET_LANG).text
        except Exception as e:
            raise TranslationError(f"{type(e).__name__}: {e}",
                                   permanent=type(e).__name__ in self._PERMANENT) from e

    def translate_many(self, texts: list, context: str = "") -> list:
        """여러 문장을 요청 한 번으로 번역한다 (왕복 시간 절약).

        context: 앞선 문장(원문). 번역 문맥 참고용. 옵션이 거절되면 그 옵션만 끄고 한 번 더 시도한다.
        """
        extra = {}
        if context and self.context_ok:
            extra["context"] = context
        if self.formality and self.formality_ok:
            extra["formality"] = self.formality
        while True:
            try:
                res = self._tr.translate_text(texts, target_lang=TARGET_LANG, **extra)
                break
            except Exception as e:
                name = type(e).__name__
                if name in self._PERMANENT:
                    raise TranslationError(f"{name}: {e}", permanent=True) from e
                if "context" in extra and (isinstance(e, TypeError) or "context" in str(e).lower()):
                    self.context_ok = False; extra.pop("context"); continue
                if "formality" in extra and (isinstance(e, TypeError) or "formality" in str(e).lower()):
                    self.formality_ok = False; extra.pop("formality"); continue
                raise TranslationError(f"{name}: {e}") from e
        if "context" in extra:
            self.context_chars_sent += len(context)
        return [r.text for r in (res if isinstance(res, list) else [res])]

    def get_usage(self) -> Optional[Tuple[int, int]]:
        """(이번 달 사용 글자 수, 한도). 조회 실패 시 None."""
        try:
            u = self._tr.get_usage().character
            return int(u.count), int(u.limit)
        except Exception:
            return None


class AzureEngine:
    """Azure AI Translator (REST v3.0). 무료 등급(F0)은 매달 200만 자. 라이브러리 없이 표준 HTTP만 사용."""
    name = "azure"
    ENDPOINT = "https://api.cognitive.microsofttranslator.com/translate?api-version=3.0&from=en&to=ko"

    def __init__(self, api_key: str, region: str = "", post: Any = None, timeout: float = 6.0):
        self.key, self.region, self.timeout = api_key.strip(), region.strip(), timeout
        self._post = post or self._http_post

    def _http_post(self, url: str, headers: dict, body: bytes, timeout: float) -> Tuple[int, bytes]:
        import urllib.request, urllib.error
        req = urllib.request.Request(url, data=body, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()

    def translate_many(self, texts: list) -> list:
        import json
        headers = {"Ocp-Apim-Subscription-Key": self.key, "Content-Type": "application/json; charset=UTF-8"}
        if self.region:
            headers["Ocp-Apim-Subscription-Region"] = self.region
        body = json.dumps([{"Text": t} for t in texts], ensure_ascii=False).encode("utf-8")
        try:
            status, raw = self._post(self.ENDPOINT, headers, body, self.timeout)
        except Exception as e:
            raise TranslationError(f"{type(e).__name__}: {e}") from e
        if status == 200:
            try:
                data = json.loads(raw)
                outs = [item["translations"][0]["text"] for item in data]
            except (ValueError, KeyError, IndexError, TypeError) as e:
                raise TranslationError(f"응답 형식 오류: {e}") from e
            if len(outs) != len(texts) or not all(outs):
                raise TranslationError("빈 번역 결과")
            return outs
        msg = ""
        try:
            msg = json.loads(raw).get("error", {}).get("message", "")
        except Exception:
            pass
        # 키·지역 오류(401/403)와 무료 한도 초과(403, 429 중 한도 문구)는 이번 실행에서 재시도해도 소용없음
        permanent = status in (401, 403) or (status == 429 and "quota" in msg.lower())
        raise TranslationError(f"HTTP {status} {msg}".strip(), permanent=permanent)

    def translate(self, text: str) -> str:
        return self.translate_many([text])[0]


class GoogleEngine:
    name = "google"

    def __init__(self, translator: Any = None):
        if translator is None:
            from deep_translator import GoogleTranslator
            translator = GoogleTranslator(source="auto", target=TARGET_LANG.lower())
        self._tr = translator

    def translate(self, text: str) -> str:
        try:
            out = self._tr.translate(text)
        except Exception as e:
            raise TranslationError(f"{type(e).__name__}: {e}") from e
        if not out:
            raise TranslationError("빈 번역 결과")
        return out
