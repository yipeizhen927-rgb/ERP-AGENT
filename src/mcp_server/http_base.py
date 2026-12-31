
import json
from typing import Optional

import httpx
from .server_config import ERP_BASE_URL,HTTP_TIMEOUT,HTTP_MAX_CONNECTIONS
class ERPHttpClient:
    _instance = None
    _client = None
    
    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance
    @property
    def client(self):
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(
                base_url=ERP_BASE_URL,
                timeout=httpx.Timeout(HTTP_TIMEOUT),
                limits=httpx.Limits(
                    max_connections=HTTP_MAX_CONNECTIONS,
                    max_keepalive_connections=10,
                ),
                headers={"Content-Type": "application/json"}
            )
        return self._client
    async def post(self,path:str,json_data:Optional[dict] = None,params:Optional[dict] = None):
        if params:
            params = {k:v for k,v in params.items() if v is not None}
        response = await self.client.post(path,json=json_data,params=params)
        return self._handle_response(response)
        
    
    async def put(self,path:str,json_data:Optional[dict] = None,params:Optional[dict] = None):
        if params:
            params = {k:v for k,v in params.items() if v is not None}
        response =await self.client.put(path,json=json_data,params=params)
        return self._handle_response(response)
    
    async def patch(self,path:str,params:Optional[dict] = None):
        if params:
            params = {k:v for k,v in params.items() if v is not None}
        response = await self.client.patch(path,params=params)
        return self._handle_response(response)
    
    async def delete(self,path:str):
        response = await self.client.delete(path)
        return self._handle_response(response)

    async def get(self,path:str,params:Optional[dict] = None):
        if params:
            params = {k:v for k,v in params.items() if v is not None}

        response = await self.client.get(path,params=params)
        return self._handle_response(response)
    def _handle_response(self,response):
        try:
            data = response.json()
    
            if response.status_code == 200:
                return data
            else:
                return{
                "code":response.status_code,
                "message":f"HTTP Error:{response.status_code}",
                "data":data
                }
        except json.JSONDecodeError:
            return {
                "code":response.status_code,
                "message":f"Response not JSON:{response.text[:500]}",
                "data":None
            }
    async def close(self):
        if self._client and not self._client.is_closed:
            await self._client.aclose()

erp_client = ERPHttpClient()

    
        
        
            

        









