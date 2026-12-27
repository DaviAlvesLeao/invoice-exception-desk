"""HTTP API of the mock ERP. Every route is read-only."""

import asyncio
import os
from datetime import datetime
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, FastAPI, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, StringConstraints

from invoice_desk.domain.models import (
    Contract,
    Email,
    PostedInvoice,
    PurchaseOrder,
    Receipt,
    Supplier,
)
from mock_erp.chaos import ChaosConfig, Sleep, make_chaos
from mock_erp.store import ErpStore, NotFoundError

SearchText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class EmailSummary(BaseModel):
    email_id: str
    sent_at: datetime
    sender: str
    recipient: str
    subject: str


def create_app(data_path: Path, chaos: ChaosConfig, sleep: Sleep = asyncio.sleep) -> FastAPI:
    store = ErpStore.load(data_path)
    app = FastAPI(title="Mock ERP", description="Synthetic data. Slow and flaky on purpose.")
    router = APIRouter(dependencies=[Depends(make_chaos(chaos, sleep))])

    @app.exception_handler(NotFoundError)
    async def not_found(_request: Request, error: NotFoundError) -> JSONResponse:
        return JSONResponse({"detail": str(error)}, status_code=404)

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @router.get("/suppliers")
    async def find_suppliers(name: str) -> list[Supplier]:
        return store.suppliers_named(name)

    @router.get("/suppliers/{supplier_id}/contract")
    async def get_contract(supplier_id: str) -> Contract:
        return store.contract(supplier_id)

    @router.get("/suppliers/{supplier_id}/invoices")
    async def list_posted_invoices(supplier_id: str) -> list[PostedInvoice]:
        return store.posted_invoices(supplier_id)

    @router.get("/suppliers/{supplier_id}/emails")
    async def search_emails(
        supplier_id: str,
        q: Annotated[SearchText, Query()],
        limit: Annotated[int, Query(ge=1, le=50)] = 10,
    ) -> list[EmailSummary]:
        found = store.search_emails(supplier_id, q, limit)
        return [EmailSummary.model_validate(email, from_attributes=True) for email in found]

    @router.get("/purchase-orders/{po_number}")
    async def get_purchase_order(po_number: str) -> PurchaseOrder:
        return store.purchase_order(po_number)

    @router.get("/purchase-orders/{po_number}/receipts")
    async def list_receipts(po_number: str) -> list[Receipt]:
        return store.receipts(po_number)

    @router.get("/emails/{email_id}")
    async def get_email(email_id: str) -> Email:
        return store.email(email_id)

    app.include_router(router)
    return app


def create_app_from_env() -> FastAPI:
    """Factory for `uvicorn --factory`."""
    path = Path(os.environ.get("ERP_DATA_PATH", "data/generated/erp.json"))
    return create_app(path, ChaosConfig.from_env(os.environ))
