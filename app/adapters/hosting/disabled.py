from app.adapters.hosting.base import HostingAdapter, HostingNotConfigured

class DisabledHostingAdapter(HostingAdapter):
    name="disabled"
    async def deploy(self, project_id, source_path, env):
        raise HostingNotConfigured("Hosting provider is NOT_CONFIGURED. Supply provider name, official API docs and credentials.")
    async def stop(self, provider_id): raise HostingNotConfigured("Hosting provider is NOT_CONFIGURED")
    async def restart(self, provider_id): raise HostingNotConfigured("Hosting provider is NOT_CONFIGURED")
    async def status(self, provider_id): return "NOT_CONFIGURED"

def get_hosting_adapter(): return DisabledHostingAdapter()
