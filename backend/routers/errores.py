"""Failures seen by the visitor's browser that the backend can't detect by itself."""
import logging

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel, Field

from alerts import redact_path
from rate_limit import rate_limit

log = logging.getLogger(__name__)

router = APIRouter(prefix="/errores", tags=["errores"])


class ErrorNavegador(BaseModel):
    accion: str = Field(..., max_length=300)   # "POST /opiniones" or "JavaScript"
    estado: int | None = None                  # HTTP status; 0 = no answer
    detalle: str = Field(default="", max_length=3000)
    pagina: str = Field(default="", max_length=300)


@router.post(
    "",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(rate_limit("errores", limit=20, window=60))],
)
def reportar_error(payload: ErrorNavegador) -> None:
    # Public endpoint: the content is unverified.
    log.error(
        "Navegador: %s (estado %s) en %s\n\n%s",
        redact_path(payload.accion), payload.estado, redact_path(payload.pagina), payload.detalle,
    )
