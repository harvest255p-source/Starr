from sqlalchemy import select, func
from app.models import User, Project, Template, TemplatePurchase, Subscription, Plan, Deployment, AuditLog
from app.security import decrypt_secret
from app.adapters.hosting.disabled import get_hosting_adapter
from app.adapters.hosting.base import HostingNotConfigured
from app.services.wallet import debit, credit
from app.config import settings
from datetime import datetime, timezone

class DeployBlocked(RuntimeError): pass

async def deploy_preflight(session,user_id:int,project_id:int,idempotency_key:str):
    user=await session.get(User,user_id)
    if not user or not user.is_verified or user.is_blocked: raise DeployBlocked("User is not verified or is blocked")
    project=await session.scalar(select(Project).where(Project.id==project_id,Project.owner_id==user_id))
    if not project: raise DeployBlocked("Project not found or not owned by this user")
    sub=await session.scalar(select(Subscription).where(Subscription.user_id==user_id,Subscription.status=="active",Subscription.expires_at>datetime.now(timezone.utc)).order_by(Subscription.expires_at.desc()))
    if not sub: raise DeployBlocked("Active plan required")
    plan=await session.get(Plan,sub.plan_id)
    active=await session.scalar(select(func.count(Deployment.id)).where(Deployment.user_id==user_id,Deployment.status.in_(["running","queued","deploying"])))
    if active>=plan.max_bots: raise DeployBlocked("Plan bot limit reached")
    if project.template_id:
        template=await session.get(Template,project.template_id)
        if not template: raise DeployBlocked("Template not found")
        purchase=await session.scalar(select(TemplatePurchase).where(TemplatePurchase.user_id==user_id,TemplatePurchase.template_id==template.id,TemplatePurchase.version==template.current_version))
        if not purchase: raise DeployBlocked("Template purchase is required")
    from app.models import WalletAccount
    wallet=await session.scalar(select(WalletAccount).where(WalletAccount.user_id==user_id))
    if not wallet or wallet.balance_uzs<settings.deploy_min_balance_uzs: raise DeployBlocked("Wallet does not meet deployment reserve requirement")
    return project,sub,plan

async def deploy_project(session,user_id:int,project_id:int,idempotency_key:str,source_path:str|None=None):
    existing=await session.scalar(select(Deployment).where(Deployment.idempotency_key==idempotency_key))
    if existing: return existing
    project,sub,plan=await deploy_preflight(session,user_id,project_id,idempotency_key)
    adapter=get_hosting_adapter()
    # Do not debit for a provider that is known to be unavailable.
    if adapter.name=="disabled": raise HostingNotConfigured("Hosting deployment is NOT_CONFIGURED; no money was charged")
    deployment=Deployment(project_id=project.id,user_id=user_id,status="queued",plan_code=plan.code,idempotency_key=idempotency_key)
    session.add(deployment); await session.flush()
    debited=False
    try:
        # Reserve only a configured, nonzero deployment fee. Subscription is the main hosting fee.
        deployment.status="deploying"; await session.flush()
        result=await adapter.deploy(project.id,source_path or project.source_path,{})
        deployment.provider_deployment_id=result.provider_id; deployment.status=result.status
        project.status=result.status
    except Exception:
        deployment.status="failed"; project.status="failed"
        raise
    await session.flush(); return deployment
