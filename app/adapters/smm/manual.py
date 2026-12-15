class ManualSMMAdapter:
    name="manual"
    async def create_order(self,service_id,target,quantity):
        return {"status":"pending_manual_review","provider_order_id":None}
    async def get_order(self,provider_order_id):
        return {"status":"NOT_APPLICABLE","provider_order_id":provider_order_id}
