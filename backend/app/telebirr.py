from __future__ import annotations

import base64
import logging
import random
import re
import string
import time
from datetime import UTC, datetime
from typing import Any
from urllib.parse import parse_qs, quote, urlencode, urlparse

import httpx
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding

from app.config import get_settings
from app.errors import AppError
from app.models import ParkingSession

logger = logging.getLogger(__name__)

_TOKEN_CACHE: dict[str, tuple[str, float]] = {}


class TelebirrPaymentService:
    def assert_configured(self) -> None:
        settings = get_settings()
        missing = [
            name
            for name, value in {
                "TELEBIRR_FABRIC_APP_ID": settings.telebirr_fabric_app_id,
                "TELEBIRR_APP_SECRET": settings.telebirr_app_secret,
                "TELEBIRR_MERCHANT_APP_ID": settings.telebirr_merchant_app_id,
                "TELEBIRR_SHORT_CODE": settings.telebirr_short_code,
                "TELEBIRR_PRIVATE_KEY": settings.telebirr_private_key,
            }.items()
            if not str(value).strip()
        ]
        if missing:
            raise AppError(f"Telebirr is not configured ({missing[0]} missing).")

    def initialize(self, session: ParkingSession, force_new_reference: bool = False) -> dict[str, str | None]:
        self.assert_configured()
        merchant_reference = (
            self.sanitize_merch_order_id(session.merchant_reference)
            if session.merchant_reference and not force_new_reference
            else self.make_merchant_reference(session)
        )
        fabric_token = self.apply_fabric_token()
        prepay_id = self.create_order(session, merchant_reference, fabric_token)
        checkout_url = self.build_checkout_url(prepay_id)
        session.merchant_reference = merchant_reference
        session.prepay_id = prepay_id
        session.checkout_url = checkout_url
        session.receive_code = None
        session.chapa_reference = prepay_id
        return {
            "checkout_url": checkout_url,
            "prepay_id": prepay_id,
            "merchant_reference": merchant_reference,
        }

    def initialize_qr(self, session: ParkingSession) -> dict[str, str | None]:
        self.assert_configured()
        if self.is_pay_by_qr_code(session.receive_code) and session.merchant_reference:
            return {
                "receive_code": session.receive_code,
                "prepay_id": session.prepay_id,
                "merchant_reference": session.merchant_reference,
            }
        checkout = self.initialize(session, force_new_reference=True)
        pay_token = self.pay_token_from_checkout_url(str(checkout["checkout_url"]))
        receive_code = self.build_pay_by_qr_code_url(str(checkout["prepay_id"]), pay_token)
        session.receive_code = receive_code
        return {
            "receive_code": receive_code,
            "prepay_id": checkout["prepay_id"],
            "merchant_reference": checkout["merchant_reference"],
        }

    def is_pay_by_qr_code(self, receive_code: str | None) -> bool:
        return isinstance(receive_code, str) and "tradeType=PayByQrCode" in receive_code

    def verify(self, merch_order_id: str) -> dict[str, Any]:
        self.assert_configured()
        merch_order_id = self.sanitize_merch_order_id(merch_order_id)
        settings = get_settings()
        fabric_token = self.apply_fabric_token()
        payload = {
            "timestamp": str(int(time.time())),
            "nonce_str": self._nonce(),
            "method": "payment.queryorder",
            "version": "1.0",
            "biz_content": {
                "appid": settings.telebirr_merchant_app_id,
                "merch_code": settings.telebirr_short_code,
                "merch_order_id": merch_order_id,
            },
        }
        payload["sign_type"] = "SHA256WithRSA"
        payload["sign"] = self.sign_payload(payload)
        response = self._post(
            "/payment/v1/merchant/queryOrder",
            payload,
            headers={
                "X-APP-Key": settings.telebirr_fabric_app_id,
                "Authorization": fabric_token,
            },
            timeout=20,
        )
        json_body = self._json(response)
        if response.status_code >= 400:
            raise AppError("Telebirr query failed.")
        result = str(json_body.get("result") or "").upper()
        code = str(json_body.get("code") or "")
        if result != "SUCCESS" and code != "0":
            raise AppError(f"Telebirr query rejected: {json_body.get('msg') or 'unknown'}")
        biz = json_body.get("biz_content") if isinstance(json_body.get("biz_content"), dict) else {}
        trade_status = str(
            biz.get("trade_status") or biz.get("order_status") or biz.get("trans_status") or ""
        ).upper()
        paid_statuses = {"COMPLETED", "SUCCESS", "PAY_SUCCESS", "2"}
        normalized = "SUCCESS" if trade_status in paid_statuses else (trade_status or "PENDING")
        if str(biz.get("payment_order_status") or "").upper() in {"COMPLETED", "SUCCESS"}:
            normalized = "SUCCESS"
        amount_major = biz.get("total_amount", biz.get("trans_amount"))
        amount_cents = int(round(float(amount_major) * 100)) if self._is_number(amount_major) else None
        return {
            "status": normalized,
            "amount": amount_cents,
            "currency": str(biz.get("trans_currency") or "ETB"),
            "prepay_id": str(biz["prepay_id"]) if biz.get("prepay_id") else None,
            "merchant_reference": str(biz.get("merch_order_id") or merch_order_id),
            "raw": json_body,
        }

    def is_valid_notify_signature(self, payload: dict[str, Any]) -> bool:
        sign = payload.get("sign")
        if not isinstance(sign, str) or sign == "":
            return False
        public_key = self.normalize_public_key(get_settings().telebirr_public_key)
        if public_key == "":
            return True
        data = dict(payload)
        data.pop("sign", None)
        data.pop("sign_type", None)
        try:
            key = serialization.load_pem_public_key(public_key.encode("utf-8"))
            decoded = base64.b64decode(sign, validate=True)
            key.verify(decoded, self.build_sign_string(data).encode("utf-8"), padding.PKCS1v15(), hashes.SHA256())
            return True
        except Exception:
            logger.warning("Telebirr notify signature verification failed")
            return False

    def apply_fabric_token(self) -> str:
        settings = get_settings()
        cache_key = "|".join(
            [settings.telebirr_fabric_app_id, settings.telebirr_app_secret, settings.telebirr_base_url]
        )
        cached = _TOKEN_CACHE.get(cache_key)
        if cached and cached[1] > time.time() and cached[0]:
            return cached[0]
        response = self._post(
            "/payment/v1/token",
            {"appSecret": settings.telebirr_app_secret},
            headers={"X-APP-Key": settings.telebirr_fabric_app_id},
            timeout=20,
        )
        json_body = self._json(response)
        token = json_body.get("token")
        if response.status_code >= 400 or not isinstance(token, str) or token == "":
            raise AppError("Telebirr ApplyFabricToken failed.")
        if not token.startswith("Bearer "):
            token = f"Bearer {token}"
        ttl_seconds = 50 * 60
        expires_at = json_body.get("expirationDate")
        if isinstance(expires_at, str) and re.fullmatch(r"\d{14}", expires_at):
            try:
                expiry = datetime.strptime(expires_at, "%Y%m%d%H%M%S").replace(tzinfo=UTC)
                ttl_seconds = max(60, int((expiry - datetime.now(UTC)).total_seconds()))
            except ValueError:
                pass
        _TOKEN_CACHE[cache_key] = (token, time.time() + ttl_seconds)
        return token

    def create_order(self, session: ParkingSession, merch_order_id: str, fabric_token: str) -> str:
        settings = get_settings()
        amount = f"{(session.amount_cents or 0) / 100:.2f}"
        api_url = settings.api_url.rstrip("/")
        payload = {
            "timestamp": str(int(time.time())),
            "nonce_str": self._nonce(),
            "method": "payment.preorder",
            "version": "1.0",
            "biz_content": {
                "notify_url": f"{api_url}/telebirr/notify",
                "redirect_url": f"{api_url}/pay/{session.public_token}/return",
                "appid": settings.telebirr_merchant_app_id,
                "merch_code": settings.telebirr_short_code,
                "merch_order_id": merch_order_id,
                "trade_type": "Checkout",
                "title": self.safe_title(session.plate_number),
                "total_amount": amount,
                "trans_currency": str(session.currency or "ETB").upper(),
                "timeout_express": settings.telebirr_timeout_express or "120m",
                "business_type": "BuyGoods",
            },
        }
        payload["sign_type"] = "SHA256WithRSA"
        payload["sign"] = self.sign_payload(payload)
        response = self._post(
            "/payment/v1/merchant/preOrder",
            payload,
            headers={
                "X-APP-Key": settings.telebirr_fabric_app_id,
                "Authorization": fabric_token,
            },
            timeout=25,
        )
        json_body = self._json(response)
        biz = json_body.get("biz_content") if isinstance(json_body.get("biz_content"), dict) else {}
        prepay_id = biz.get("prepay_id") or json_body.get("prepayId")
        if response.status_code >= 400 or not isinstance(prepay_id, str) or prepay_id == "":
            raise AppError("Telebirr preOrder failed.")
        return prepay_id

    def pay_token_from_checkout_url(self, checkout_url: str) -> str:
        last_error: Exception | None = None
        for attempt in range(1, 4):
            try:
                response = self._get(checkout_url, timeout=25, follow_redirects=False)
                last_error = None
            except httpx.HTTPError as exc:
                last_error = exc
                response = None
            pay_token = self.pay_token_from_response(response)
            if pay_token:
                return pay_token
            if attempt < 3:
                time.sleep(0.4)
        if last_error is not None:
            raise AppError("Unable to reach Telebirr checkout.") from last_error
        raise AppError("Telebirr checkout did not return a pay token.")

    def pay_token_from_response(self, response: httpx.Response | None) -> str | None:
        if response is None:
            return None
        candidates = [response.headers.get("Location"), str(response.url)]
        for candidate in candidates:
            if not candidate:
                continue
            query = urlparse(candidate).query
            pay_token = parse_qs(query).get("pay_token", [None])[0]
            if pay_token:
                return pay_token
        return None

    def build_pay_by_qr_code_url(self, prepay_id: str, pay_token: str) -> str:
        settings = get_settings()
        return (
            "https://superapp.ethiomobilemoney.et:38443/customer/downloadPage/en.html"
            f"?businessType=h5Pay&tradeType=PayByQrCode"
            f"&appId={quote(settings.telebirr_merchant_app_id)}"
            f"&merchCode={quote(settings.telebirr_short_code)}"
            f"&prepayId={quote(prepay_id)}"
            f"&payToken={pay_token}"
            f"&language=en_US"
        )

    def build_checkout_url(self, prepay_id: str) -> str:
        settings = get_settings()
        fields = {
            "appid": settings.telebirr_merchant_app_id,
            "merch_code": settings.telebirr_short_code,
            "nonce_str": self._nonce(),
            "prepay_id": prepay_id,
            "timestamp": str(int(time.time())),
        }
        sign = self.sign_raw_string(self.build_sign_string(fields))
        query = urlencode(
            {
                **fields,
                "sign": sign,
                "sign_type": "SHA256WithRSA",
                "version": "1.0",
                "trade_type": "Checkout",
            },
            quote_via=quote,
        )
        base = settings.telebirr_web_base_url
        if base.endswith("?") or base.endswith("&"):
            return f"{base}{query}"
        return f"{base.rstrip('?')}?{query}"

    def sign_payload(self, payload: dict[str, Any]) -> str:
        data = dict(payload)
        data.pop("sign", None)
        data.pop("sign_type", None)
        return self.sign_raw_string(self.build_sign_string(data))

    def build_sign_string(self, data: dict[str, Any]) -> str:
        flat = self.flatten_for_sign(data)
        parts = [f"{key}={flat[key]}" for key in sorted(flat) if flat[key] not in {"", None}]
        return "&".join(parts)

    def flatten_for_sign(self, data: dict[str, Any], prefix: str = "") -> dict[str, str]:
        result: dict[str, str] = {}
        for key, value in data.items():
            full_key = str(key) if prefix == "" else f"{prefix}.{key}"
            if isinstance(value, dict):
                if key == "biz_content":
                    result.update(self.flatten_for_sign(value))
                else:
                    result.update(self.flatten_for_sign(value, full_key))
                continue
            if isinstance(value, bool):
                result[full_key] = "true" if value else "false"
            elif value is None:
                continue
            elif isinstance(value, (str, int, float)):
                result[full_key] = str(value)
        return result

    def sign_raw_string(self, string_to_sign: str) -> str:
        private_key = self.normalize_private_key(get_settings().telebirr_private_key)
        try:
            key = serialization.load_pem_private_key(private_key.encode("utf-8"), password=None)
        except Exception as exc:
            raise AppError("Telebirr private key is invalid.") from exc
        signature = key.sign(string_to_sign.encode("utf-8"), padding.PKCS1v15(), hashes.SHA256())
        return base64.b64encode(signature).decode("ascii")

    def normalize_private_key(self, key: str) -> str:
        key = key.strip().replace("\\n", "\n").replace("\r", "")
        if key == "":
            return ""
        is_pkcs1 = "BEGIN RSA PRIVATE KEY" in key
        body = re.sub(r"-----BEGIN [^-]+-----", "", key)
        body = re.sub(r"-----END [^-]+-----", "", body)
        body = re.sub(r"\s+", "", body)
        if body == "":
            return ""
        wrapped = "\n".join(body[index : index + 64] for index in range(0, len(body), 64))
        if is_pkcs1:
            return f"-----BEGIN RSA PRIVATE KEY-----\n{wrapped}\n-----END RSA PRIVATE KEY-----"
        pkcs8 = f"-----BEGIN PRIVATE KEY-----\n{wrapped}\n-----END PRIVATE KEY-----"
        try:
            serialization.load_pem_private_key(pkcs8.encode("utf-8"), password=None)
            return pkcs8
        except Exception:
            pass
        pkcs1 = f"-----BEGIN RSA PRIVATE KEY-----\n{wrapped}\n-----END RSA PRIVATE KEY-----"
        try:
            serialization.load_pem_private_key(pkcs1.encode("utf-8"), password=None)
            return pkcs1
        except Exception:
            return pkcs8

    def normalize_public_key(self, key: str) -> str:
        key = key.strip().replace("\\n", "\n").replace("\r", "")
        if key == "":
            return ""
        if "BEGIN" in key:
            return key
        body = re.sub(r"\s+", "", key)
        wrapped = "\n".join(body[index : index + 64] for index in range(0, len(body), 64))
        return f"-----BEGIN PUBLIC KEY-----\n{wrapped}\n-----END PUBLIC KEY-----"

    def make_merchant_reference(self, session: ParkingSession) -> str:
        suffix = "".join(random.choice(string.ascii_lowercase + string.digits) for _ in range(8))
        return f"pk{session.id:06d}{suffix}"

    def sanitize_merch_order_id(self, value: str) -> str:
        clean = re.sub(r"[^A-Za-z0-9]", "", value or "")
        if clean == "":
            raise AppError("Invalid Telebirr merch_order_id.")
        return clean

    def safe_title(self, plate: str) -> str:
        clean = re.sub(r"[^A-Za-z0-9_]", "", plate or "")
        return f"Parking_{clean}" if clean else "Parking"

    def _post(self, path: str, payload: dict[str, Any], headers: dict[str, str], timeout: int) -> httpx.Response:
        try:
            with self._client(timeout) as client:
                return client.post(f"{self._base_url()}{path}", json=payload, headers={**headers, "Accept": "application/json"})
        except httpx.HTTPError as exc:
            raise AppError("Unable to reach Telebirr.") from exc

    def _get(self, url: str, timeout: int, follow_redirects: bool) -> httpx.Response:
        with self._client(timeout, follow_redirects=follow_redirects) as client:
            return client.get(url)

    def _client(self, timeout: int, follow_redirects: bool = False) -> httpx.Client:
        return httpx.Client(timeout=httpx.Timeout(timeout, connect=5), follow_redirects=follow_redirects)

    def _base_url(self) -> str:
        return get_settings().telebirr_base_url.rstrip("/")

    def _json(self, response: httpx.Response) -> dict[str, Any]:
        try:
            data = response.json()
        except ValueError:
            return {}
        return data if isinstance(data, dict) else {}

    def _nonce(self) -> str:
        alphabet = string.ascii_lowercase + string.digits
        return "".join(random.choice(alphabet) for _ in range(32))

    def _is_number(self, value: Any) -> bool:
        try:
            float(value)
            return True
        except (TypeError, ValueError):
            return False
