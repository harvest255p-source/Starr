import hashlib, hmac, json, time, base64
from cryptography.fernet import Fernet, InvalidToken
from app.config import settings

def _fernet():
    key=settings.encryption_key.strip()
    if key:
        return Fernet(key.encode())
    if not settings.app_secret:
        raise RuntimeError("APP_SECRET/ENCRYPTION_KEY must be configured")
    derived=base64.urlsafe_b64encode(hashlib.sha256(settings.app_secret.encode()).digest())
    return Fernet(derived)

def encrypt_secret(value: str) -> str:
    if not value: raise ValueError("Secret may not be empty")
    return _fernet().encrypt(value.encode()).decode()

def decrypt_secret(value: str) -> str:
    try: return _fernet().decrypt(value.encode()).decode()
    except InvalidToken as exc: raise ValueError("Encrypted value cannot be decrypted with current key") from exc

def verify_telegram_init_data(init_data: str, bot_token: str, max_age_seconds: int=86400) -> dict:
    if not init_data or not bot_token: raise ValueError("Missing Telegram initData or bot token")
    from urllib.parse import parse_qsl
    values=dict(parse_qsl(init_data, keep_blank_values=True))
    received=values.pop("hash", None)
    if not received: raise ValueError("Missing initData hash")
    check="\n".join(f"{k}={v}" for k,v in sorted(values.items()))
    secret=hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
    expected=hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, received): raise ValueError("Invalid Telegram initData signature")
    auth_date=int(values.get("auth_date", "0"))
    if auth_date <= 0 or time.time()-auth_date > max_age_seconds: raise ValueError("Expired Telegram initData")
    user=json.loads(values.get("user", "{}"))
    if not isinstance(user, dict) or not user.get("id"): raise ValueError("Invalid Telegram user")
    return user

def is_admin(telegram_id: int) -> bool:
    return telegram_id in settings.admin_id_list and len(settings.admin_id_list)==2
