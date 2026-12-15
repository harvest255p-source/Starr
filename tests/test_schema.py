from sqlalchemy import create_engine, inspect
from app.models import Base

def test_initial_schema_has_required_financial_and_project_tables():
    engine=create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    names=set(inspect(engine).get_table_names())
    required={"users","admins","projects","templates","template_versions","template_purchases","deployments","subscriptions","plans","wallet_accounts","wallet_ledger","payments","payment_receipts","referrals","referral_rewards","promo_codes","promo_redemptions","channels","news_posts","notifications","smm_categories","smm_services","smm_orders","stars_products","stars_purchases","support_tickets","audit_logs","system_settings"}
    assert required <= names
    assert len(names) >= 30
    engine.dispose()
