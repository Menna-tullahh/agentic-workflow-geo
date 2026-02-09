from pydantic import BaseModel
from typing import Optional

class FinalConfirmExtract(BaseModel):
    confirm: Optional[bool] = None
    cancel: bool = False
    restart: bool = False