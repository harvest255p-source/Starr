from abc import ABC, abstractmethod
class PaymentNotConfigured(RuntimeError): pass
class PaymentProvider(ABC):
    @abstractmethod
    async def create_invoice(self,user_id:int,amount_uzs:int,order_id:str)->dict: ...
    @abstractmethod
    def verify_webhook(self,body:bytes,headers:dict)->dict: ...
