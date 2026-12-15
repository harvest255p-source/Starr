from datetime import datetime, timezone
from sqlalchemy import (String, Integer, BigInteger, Boolean, DateTime, ForeignKey, Text, UniqueConstraint, CheckConstraint, Index, JSON)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

def utcnow(): return datetime.now(timezone.utc)
class Base(DeclarativeBase): pass

class User(Base):
    __tablename__="users"
    id: Mapped[int]=mapped_column(Integer, primary_key=True)
    telegram_id: Mapped[int]=mapped_column(BigInteger, unique=True, index=True)
    username: Mapped[str|None]=mapped_column(String(64), nullable=True)
    full_name: Mapped[str]=mapped_column(String(160), default="")
    is_verified: Mapped[bool]=mapped_column(Boolean, default=False)
    captcha_verified: Mapped[bool]=mapped_column(Boolean, default=False)
    is_blocked: Mapped[bool]=mapped_column(Boolean, default=False)
    referred_by_id: Mapped[int|None]=mapped_column(ForeignKey("users.id"), nullable=True)
    pending_action: Mapped[str|None]=mapped_column(String(40), nullable=True)
    pending_amount: Mapped[int|None]=mapped_column(BigInteger, nullable=True)
    created_at: Mapped[datetime]=mapped_column(DateTime(timezone=True), default=utcnow)

class Admin(Base):
    __tablename__="admins"
    id: Mapped[int]=mapped_column(Integer, primary_key=True)
    telegram_id: Mapped[int]=mapped_column(BigInteger, unique=True, index=True)
    role: Mapped[str]=mapped_column(String(30), default="owner")
    created_at: Mapped[datetime]=mapped_column(DateTime(timezone=True), default=utcnow)

class Plan(Base):
    __tablename__="plans"
    id: Mapped[int]=mapped_column(Integer, primary_key=True)
    code: Mapped[str]=mapped_column(String(24), unique=True)
    title: Mapped[str]=mapped_column(String(80))
    price_uzs: Mapped[int]=mapped_column(BigInteger)
    max_bots: Mapped[int]=mapped_column(Integer)
    storage_mb: Mapped[int]=mapped_column(Integer)
    log_retention_days: Mapped[int]=mapped_column(Integer)
    parallel_deploys: Mapped[int]=mapped_column(Integer, default=1)
    is_active: Mapped[bool]=mapped_column(Boolean, default=True)

class Subscription(Base):
    __tablename__="subscriptions"
    id: Mapped[int]=mapped_column(Integer, primary_key=True)
    user_id: Mapped[int]=mapped_column(ForeignKey("users.id"), index=True)
    plan_id: Mapped[int]=mapped_column(ForeignKey("plans.id"))
    status: Mapped[str]=mapped_column(String(20), default="active", index=True)
    started_at: Mapped[datetime]=mapped_column(DateTime(timezone=True), default=utcnow)
    expires_at: Mapped[datetime]=mapped_column(DateTime(timezone=True), index=True)
    amount_paid_uzs: Mapped[int]=mapped_column(BigInteger, default=0)
    idempotency_key: Mapped[str]=mapped_column(String(160), unique=True)
    renewal_opt_in: Mapped[bool]=mapped_column(Boolean, default=False)
    last_notice_key: Mapped[str|None]=mapped_column(String(80), nullable=True)

class WalletAccount(Base):
    __tablename__="wallet_accounts"
    id: Mapped[int]=mapped_column(Integer, primary_key=True)
    user_id: Mapped[int]=mapped_column(ForeignKey("users.id"), unique=True, index=True)
    balance_uzs: Mapped[int]=mapped_column(BigInteger, default=0)
    updated_at: Mapped[datetime]=mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
    __table_args__=(CheckConstraint("balance_uzs >= 0", name="ck_wallet_nonnegative"),)

class WalletLedger(Base):
    __tablename__="wallet_ledger"
    id: Mapped[int]=mapped_column(Integer, primary_key=True)
    transaction_id: Mapped[str]=mapped_column(String(36), unique=True)
    idempotency_key: Mapped[str]=mapped_column(String(160), unique=True)
    user_id: Mapped[int]=mapped_column(ForeignKey("users.id"), index=True)
    amount_uzs: Mapped[int]=mapped_column(BigInteger)
    old_balance_uzs: Mapped[int]=mapped_column(BigInteger)
    new_balance_uzs: Mapped[int]=mapped_column(BigInteger)
    direction: Mapped[str]=mapped_column(String(8))
    reason: Mapped[str]=mapped_column(String(120))
    created_at: Mapped[datetime]=mapped_column(DateTime(timezone=True), default=utcnow)
    __table_args__=(CheckConstraint("amount_uzs > 0", name="ck_ledger_amount_positive"),CheckConstraint("direction IN ('credit','debit')", name="ck_ledger_direction"))

class Payment(Base):
    __tablename__="payments"
    id: Mapped[int]=mapped_column(Integer, primary_key=True)
    user_id: Mapped[int]=mapped_column(ForeignKey("users.id"), index=True)
    amount_uzs: Mapped[int]=mapped_column(BigInteger)
    currency: Mapped[str]=mapped_column(String(8), default="UZS")
    provider: Mapped[str]=mapped_column(String(40), default="manual")
    provider_payment_id: Mapped[str|None]=mapped_column(String(160), nullable=True, unique=True)
    idempotency_key: Mapped[str]=mapped_column(String(160), unique=True)
    status: Mapped[str]=mapped_column(String(20), default="pending", index=True)
    created_at: Mapped[datetime]=mapped_column(DateTime(timezone=True), default=utcnow)
    reviewed_at: Mapped[datetime|None]=mapped_column(DateTime(timezone=True), nullable=True)
    reviewed_by: Mapped[int|None]=mapped_column(BigInteger, nullable=True)
    reject_reason: Mapped[str|None]=mapped_column(Text, nullable=True)

class PaymentReceipt(Base):
    __tablename__="payment_receipts"
    id: Mapped[int]=mapped_column(Integer, primary_key=True)
    payment_id: Mapped[int]=mapped_column(ForeignKey("payments.id"), unique=True)
    telegram_file_id: Mapped[str]=mapped_column(String(255))
    file_unique_id: Mapped[str]=mapped_column(String(255), index=True)
    created_at: Mapped[datetime]=mapped_column(DateTime(timezone=True), default=utcnow)

class Project(Base):
    __tablename__="projects"
    id: Mapped[int]=mapped_column(Integer, primary_key=True)
    owner_id: Mapped[int]=mapped_column(ForeignKey("users.id"), index=True)
    name: Mapped[str]=mapped_column(String(120))
    bot_username: Mapped[str|None]=mapped_column(String(64), nullable=True, unique=True, index=True)
    bot_token_enc: Mapped[str|None]=mapped_column(Text, nullable=True)
    source_path: Mapped[str|None]=mapped_column(Text, nullable=True)
    bot_type: Mapped[str]=mapped_column(String(40), default="custom")
    template_id: Mapped[int|None]=mapped_column(ForeignKey("templates.id"), nullable=True)
    status: Mapped[str]=mapped_column(String(24), default="draft", index=True)
    created_at: Mapped[datetime]=mapped_column(DateTime(timezone=True), default=utcnow)

class Deployment(Base):
    __tablename__="deployments"
    id: Mapped[int]=mapped_column(Integer, primary_key=True)
    project_id: Mapped[int]=mapped_column(ForeignKey("projects.id"), index=True)
    user_id: Mapped[int]=mapped_column(ForeignKey("users.id"), index=True)
    provider_deployment_id: Mapped[str|None]=mapped_column(String(160), nullable=True, unique=True)
    status: Mapped[str]=mapped_column(String(24), default="queued", index=True)
    plan_code: Mapped[str]=mapped_column(String(24))
    idempotency_key: Mapped[str]=mapped_column(String(160), unique=True)
    created_at: Mapped[datetime]=mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime]=mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

class DeploymentLog(Base):
    __tablename__="deployment_logs"
    id: Mapped[int]=mapped_column(Integer, primary_key=True)
    deployment_id: Mapped[int]=mapped_column(ForeignKey("deployments.id"), index=True)
    level: Mapped[str]=mapped_column(String(12), default="INFO")
    message: Mapped[str]=mapped_column(Text)
    created_at: Mapped[datetime]=mapped_column(DateTime(timezone=True), default=utcnow)

class Template(Base):
    __tablename__="templates"
    id: Mapped[int]=mapped_column(Integer, primary_key=True)
    slug: Mapped[str]=mapped_column(String(50), unique=True)
    title: Mapped[str]=mapped_column(String(100))
    description: Mapped[str]=mapped_column(Text, default="")
    price_uzs: Mapped[int]=mapped_column(BigInteger, default=0)
    current_version: Mapped[str]=mapped_column(String(24), default="1.0.0")
    is_active: Mapped[bool]=mapped_column(Boolean, default=True)

class TemplateVersion(Base):
    __tablename__="template_versions"
    id: Mapped[int]=mapped_column(Integer, primary_key=True)
    template_id: Mapped[int]=mapped_column(ForeignKey("templates.id"), index=True)
    version: Mapped[str]=mapped_column(String(24))
    changelog: Mapped[str]=mapped_column(Text, default="")
    created_at: Mapped[datetime]=mapped_column(DateTime(timezone=True), default=utcnow)
    __table_args__=(UniqueConstraint("template_id","version"),)

class TemplatePurchase(Base):
    __tablename__="template_purchases"
    id: Mapped[int]=mapped_column(Integer, primary_key=True)
    user_id: Mapped[int]=mapped_column(ForeignKey("users.id"), index=True)
    template_id: Mapped[int]=mapped_column(ForeignKey("templates.id"), index=True)
    version: Mapped[str]=mapped_column(String(24))
    amount_uzs: Mapped[int]=mapped_column(BigInteger)
    purchased_at: Mapped[datetime]=mapped_column(DateTime(timezone=True), default=utcnow)
    __table_args__=(UniqueConstraint("user_id","template_id","version"),)

class Referral(Base):
    __tablename__="referrals"
    id: Mapped[int]=mapped_column(Integer, primary_key=True)
    inviter_id: Mapped[int]=mapped_column(ForeignKey("users.id"), index=True)
    invitee_id: Mapped[int]=mapped_column(ForeignKey("users.id"), unique=True, index=True)
    status: Mapped[str]=mapped_column(String(24), default="pending")
    created_at: Mapped[datetime]=mapped_column(DateTime(timezone=True), default=utcnow)

class ReferralReward(Base):
    __tablename__="referral_rewards"
    id: Mapped[int]=mapped_column(Integer, primary_key=True)
    referral_id: Mapped[int]=mapped_column(ForeignKey("referrals.id"), unique=True)
    inviter_id: Mapped[int]=mapped_column(ForeignKey("users.id"), index=True)
    amount_uzs: Mapped[int]=mapped_column(BigInteger)
    ledger_id: Mapped[int]=mapped_column(ForeignKey("wallet_ledger.id"), unique=True)
    created_at: Mapped[datetime]=mapped_column(DateTime(timezone=True), default=utcnow)

class PromoCode(Base):
    __tablename__="promo_codes"
    id: Mapped[int]=mapped_column(Integer, primary_key=True)
    code: Mapped[str]=mapped_column(String(48), unique=True)
    reward_uzs: Mapped[int]=mapped_column(BigInteger, default=0)
    discount_percent: Mapped[int]=mapped_column(Integer, default=0)
    max_uses: Mapped[int]=mapped_column(Integer, default=1)
    per_user_limit: Mapped[int]=mapped_column(Integer, default=1)
    expires_at: Mapped[datetime|None]=mapped_column(DateTime(timezone=True), nullable=True)
    services: Mapped[list|None]=mapped_column(JSON, nullable=True)
    is_active: Mapped[bool]=mapped_column(Boolean, default=True)
    created_at: Mapped[datetime]=mapped_column(DateTime(timezone=True), default=utcnow)

class PromoRedemption(Base):
    __tablename__="promo_redemptions"
    id: Mapped[int]=mapped_column(Integer, primary_key=True)
    promo_id: Mapped[int]=mapped_column(ForeignKey("promo_codes.id"), index=True)
    user_id: Mapped[int]=mapped_column(ForeignKey("users.id"), index=True)
    use_number: Mapped[int]=mapped_column(Integer, default=1)
    created_at: Mapped[datetime]=mapped_column(DateTime(timezone=True), default=utcnow)
    __table_args__=(UniqueConstraint("promo_id","user_id","use_number"),)

class Channel(Base):
    __tablename__="channels"
    id: Mapped[int]=mapped_column(Integer, primary_key=True)
    chat_id: Mapped[str]=mapped_column(String(80), unique=True)
    url: Mapped[str]=mapped_column(String(255))
    title: Mapped[str]=mapped_column(String(120), default="Kanal")
    is_active: Mapped[bool]=mapped_column(Boolean, default=True)
    created_at: Mapped[datetime]=mapped_column(DateTime(timezone=True), default=utcnow)

class NewsPost(Base):
    __tablename__="news_posts"
    id: Mapped[int]=mapped_column(Integer, primary_key=True)
    text: Mapped[str]=mapped_column(Text)
    status: Mapped[str]=mapped_column(String(20), default="draft")
    scheduled_at: Mapped[datetime|None]=mapped_column(DateTime(timezone=True), nullable=True)
    published_at: Mapped[datetime|None]=mapped_column(DateTime(timezone=True), nullable=True)
    created_by: Mapped[int]=mapped_column(BigInteger)

class Notification(Base):
    __tablename__="notifications"
    id: Mapped[int]=mapped_column(Integer, primary_key=True)
    user_id: Mapped[int|None]=mapped_column(ForeignKey("users.id"), nullable=True, index=True)
    kind: Mapped[str]=mapped_column(String(40))
    dedupe_key: Mapped[str]=mapped_column(String(160), unique=True)
    payload: Mapped[dict]=mapped_column(JSON, default=dict)
    status: Mapped[str]=mapped_column(String(20), default="pending")
    created_at: Mapped[datetime]=mapped_column(DateTime(timezone=True), default=utcnow)

class SMMCategory(Base):
    __tablename__="smm_categories"
    id: Mapped[int]=mapped_column(Integer, primary_key=True)
    name: Mapped[str]=mapped_column(String(100))
    active: Mapped[bool]=mapped_column(Boolean, default=True)

class SMMService(Base):
    __tablename__="smm_services"
    id: Mapped[int]=mapped_column(Integer, primary_key=True)
    category_id: Mapped[int]=mapped_column(ForeignKey("smm_categories.id"), index=True)
    name: Mapped[str]=mapped_column(String(120))
    description: Mapped[str]=mapped_column(Text, default="")
    price_uzs: Mapped[int]=mapped_column(BigInteger)
    min_qty: Mapped[int]=mapped_column(Integer, default=1)
    max_qty: Mapped[int]=mapped_column(Integer, default=1000)
    mode: Mapped[str]=mapped_column(String(32), default="manual")
    api_service_id: Mapped[str|None]=mapped_column(String(80), nullable=True)
    api_config_enc: Mapped[str|None]=mapped_column(Text, nullable=True)
    image_file_id: Mapped[str|None]=mapped_column(String(255), nullable=True)
    active: Mapped[bool]=mapped_column(Boolean, default=True)

class SMMOrder(Base):
    __tablename__="smm_orders"
    id: Mapped[int]=mapped_column(Integer, primary_key=True)
    user_id: Mapped[int]=mapped_column(ForeignKey("users.id"), index=True)
    service_id: Mapped[int]=mapped_column(ForeignKey("smm_services.id"))
    target: Mapped[str]=mapped_column(String(500))
    quantity: Mapped[int]=mapped_column(Integer)
    total_uzs: Mapped[int]=mapped_column(BigInteger)
    status: Mapped[str]=mapped_column(String(20), default="pending")
    provider_order_id: Mapped[str|None]=mapped_column(String(100), nullable=True)
    created_at: Mapped[datetime]=mapped_column(DateTime(timezone=True), default=utcnow)

class StarsProduct(Base):
    __tablename__="stars_products"
    id: Mapped[int]=mapped_column(Integer, primary_key=True)
    title: Mapped[str]=mapped_column(String(100))
    description: Mapped[str]=mapped_column(Text, default="")
    price_stars: Mapped[int]=mapped_column(Integer)
    stock: Mapped[int]=mapped_column(Integer, default=-1)
    digital_payload: Mapped[str|None]=mapped_column(Text, nullable=True)
    active: Mapped[bool]=mapped_column(Boolean, default=True)

class StarsPurchase(Base):
    __tablename__="stars_purchases"
    id: Mapped[int]=mapped_column(Integer, primary_key=True)
    user_id: Mapped[int]=mapped_column(ForeignKey("users.id"), index=True)
    product_id: Mapped[int]=mapped_column(ForeignKey("stars_products.id"))
    payload: Mapped[str]=mapped_column(String(120), unique=True)
    charge_id: Mapped[str|None]=mapped_column(String(160), unique=True, nullable=True)
    amount_stars: Mapped[int]=mapped_column(Integer)
    currency: Mapped[str]=mapped_column(String(8), default="XTR")
    status: Mapped[str]=mapped_column(String(20), default="pending")
    created_at: Mapped[datetime]=mapped_column(DateTime(timezone=True), default=utcnow)

class SupportTicket(Base):
    __tablename__="support_tickets"
    id: Mapped[int]=mapped_column(Integer, primary_key=True)
    user_id: Mapped[int]=mapped_column(ForeignKey("users.id"), index=True)
    subject: Mapped[str]=mapped_column(String(160))
    message: Mapped[str]=mapped_column(Text)
    status: Mapped[str]=mapped_column(String(20), default="open")
    created_at: Mapped[datetime]=mapped_column(DateTime(timezone=True), default=utcnow)

class AuditLog(Base):
    __tablename__="audit_logs"
    id: Mapped[int]=mapped_column(Integer, primary_key=True)
    actor_telegram_id: Mapped[int]=mapped_column(BigInteger, index=True)
    action: Mapped[str]=mapped_column(String(80))
    target_type: Mapped[str]=mapped_column(String(40), default="")
    target_id: Mapped[str]=mapped_column(String(80), default="")
    details: Mapped[dict]=mapped_column(JSON, default=dict)
    created_at: Mapped[datetime]=mapped_column(DateTime(timezone=True), default=utcnow)

class SystemSetting(Base):
    __tablename__="system_settings"
    id: Mapped[int]=mapped_column(Integer, primary_key=True)
    key: Mapped[str]=mapped_column(String(80), unique=True)
    value: Mapped[str]=mapped_column(Text)

class CaptchaSession(Base):
    __tablename__="captcha_sessions"
    id: Mapped[int]=mapped_column(Integer, primary_key=True)
    user_id: Mapped[int]=mapped_column(ForeignKey("users.id"), index=True)
    code_hash: Mapped[str]=mapped_column(String(64))
    expires_at: Mapped[datetime]=mapped_column(DateTime(timezone=True))
    attempts: Mapped[int]=mapped_column(Integer, default=0)
    completed: Mapped[bool]=mapped_column(Boolean, default=False)

Index("ix_payments_user_created", Payment.user_id, Payment.created_at)
Index("ix_deployments_user_status", Deployment.user_id, Deployment.status)
