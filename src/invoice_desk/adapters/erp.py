"""Reads the ERP over HTTP and absorbs its short failures."""

import time
from collections.abc import Callable
from urllib.parse import quote

import httpx
from pydantic import TypeAdapter

from invoice_desk.application.ports import TemporaryFailure
from invoice_desk.domain.models import PostedInvoice, PurchaseOrder, Receipt, Supplier

TIMEOUT_SECONDS = 5.0
_LONGEST_WAIT = 5.0
_SUPPLIERS = TypeAdapter(tuple[Supplier, ...])
_RECEIPTS = TypeAdapter(tuple[Receipt, ...])
_POSTED = TypeAdapter(tuple[PostedInvoice, ...])


class HttpErp:
    """`client` carries the ERP address and the timeout."""

    def __init__(
        self,
        client: httpx.Client,
        attempts: int = 4,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._client = client
        self._attempts = attempts
        self._sleep = sleep

    def find_supplier(self, name: str) -> Supplier | None:
        found = _SUPPLIERS.validate_json(self._get("/suppliers", name=name).content)
        if len(found) > 1:
            raise LookupError(f"the ERP has {len(found)} suppliers named {name!r}")
        return found[0] if found else None

    def purchase_order(self, po_number: str) -> PurchaseOrder | None:
        response = self._get(f"/purchase-orders/{quote(po_number, safe='')}", may_be_missing=True)
        if response.status_code == httpx.codes.NOT_FOUND:
            return None
        return PurchaseOrder.model_validate_json(response.content)

    def receipts(self, po_number: str) -> tuple[Receipt, ...]:
        response = self._get(f"/purchase-orders/{quote(po_number, safe='')}/receipts")
        return _RECEIPTS.validate_json(response.content)

    def posted_invoices(self, supplier_id: str) -> tuple[PostedInvoice, ...]:
        response = self._get(f"/suppliers/{quote(supplier_id, safe='')}/invoices")
        return _POSTED.validate_json(response.content)

    def _get(self, path: str, may_be_missing: bool = False, **params: str) -> httpx.Response:
        for attempt in range(1, self._attempts + 1):
            retry_after = None
            try:
                response = self._client.get(path, params=params or None)
            except httpx.TransportError as error:
                problem = type(error).__name__
            else:
                if not (response.is_server_error or response.status_code == 429):
                    if not (may_be_missing and response.status_code == httpx.codes.NOT_FOUND):
                        response.raise_for_status()
                    return response
                problem = f"HTTP {response.status_code}"
                retry_after = response.headers.get("Retry-After")
            if attempt < self._attempts:
                self._sleep(_wait_seconds(attempt, retry_after))
        raise TemporaryFailure(f"the ERP failed {self._attempts} times, last with {problem}")


def _wait_seconds(attempt: int, retry_after: str | None) -> float:
    if retry_after and retry_after.isdecimal():
        return min(float(retry_after), _LONGEST_WAIT)
    return min(0.5 * 2 ** (attempt - 1), _LONGEST_WAIT)
