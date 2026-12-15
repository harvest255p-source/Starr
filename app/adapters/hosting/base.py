from abc import ABC, abstractmethod
from dataclasses import dataclass

@dataclass
class DeployResult:
    provider_id: str
    status: str
    message: str=""

class HostingNotConfigured(RuntimeError): pass
class HostingAdapter(ABC):
    name="abstract"
    @abstractmethod
    async def deploy(self, project_id:int, source_path:str|None, env:dict[str,str]) -> DeployResult: ...
    @abstractmethod
    async def stop(self, provider_id:str) -> bool: ...
    @abstractmethod
    async def restart(self, provider_id:str) -> bool: ...
    @abstractmethod
    async def status(self, provider_id:str) -> str: ...
    async def logs(self, provider_id:str, limit:int=100) -> list[str]: return []
