# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Intacct accounting API adapter (REST, OAuth2 client credentials).

AR documents post as invoices, AP documents as bills, commitments and approved change orders as
purchasing documents (memo documents: committed cost, no ledger posting). The platform record id
travels in the document's reference field, so a retry after a lost response finds the document
the first attempt created instead of creating a second one.

Object paths and the token route are UNSOURCED against the vendor's current public reference;
they are kept in ``PATHS`` and in the connection settings (``intacct_paths``) so a deployment
corrects them without a code change. Hosts come from the server settings, never from code.
"""

from __future__ import annotations

import time
from typing import Any

from app.config import get_settings
from app.modules.accounting_sync.postings import CHANGE_ORDER, COMMITMENT, SyncContact, SyncDocument, money
from app.modules.accounting_sync.providers.base import (
    OAuthTokens,
    ProviderAdapter,
    ProviderError,
    PushResult,
    RemotePayment,
)

# UNSOURCED: verify against the vendor reference before the first live connection.
PATHS = {
    "token": "oauth2/token",
    "query": "services/core/query",
    "customer": "objects/accounts-receivable/customer",
    "vendor": "objects/accounts-payable/vendor",
    "project": "objects/projects/project",
    "ar_invoice": "objects/accounts-receivable/invoice",
    "ap_bill": "objects/accounts-payable/bill",
    "commitment": "objects/purchasing/document",
    "change_order": "objects/purchasing/document",
}
# UNSOURCED document type names of the purchasing transaction definitions; set per tenant.
DEFAULT_DOCUMENT_TYPES = {COMMITMENT: "Purchase Order", CHANGE_ORDER: "Purchase Order Change"}


def _host(sandbox: bool) -> str:
    name = "intacct_sandbox_api_host" if sandbox else "intacct_api_host"
    value = str(getattr(get_settings(), name, "") or "").strip()
    if not value:
        raise ProviderError(f"Intacct is not configured on this server: set {name.upper()}", retryable=False)
    return value.rstrip("/")


class IntacctAdapter(ProviderAdapter):
    """Push invoices, bills, commitments, customers and vendors."""

    provider = "intacct"
    supports_memo = True
    needs_consent = False
    paths: dict[str, str]
    document_types: dict[str, str]

    def __init__(self, *args: Any, **kw: Any) -> None:
        super().__init__(*args, **kw)
        self.paths = dict(PATHS)
        self.document_types = dict(DEFAULT_DOCUMENT_TYPES)

    def configure(self, settings: dict[str, Any]) -> None:
        """Apply the connection's path and document-type overrides."""
        self.paths.update({k: str(v) for k, v in (settings.get("intacct_paths") or {}).items() if k in PATHS})
        self.document_types.update(
            {
                k: str(v)
                for k, v in (settings.get("intacct_document_types") or {}).items()
                if k in DEFAULT_DOCUMENT_TYPES
            }
        )

    def authorization_url(self, redirect_uri: str, state: str) -> str:
        raise ProviderError("Intacct uses client credentials: save the keys, no browser consent", retryable=False)

    async def ensure_token(self) -> None:
        if not self.ctx.tokens.expired:
            return
        async with self._client() as client:
            resp = await client.post(
                f"{_host(self.ctx.sandbox)}/{self.paths['token']}",
                data={"grant_type": "client_credentials", "scope": self.ctx.tenant_id},
                auth=(self.ctx.client_id, self.ctx.client_secret),
                headers={"Accept": "application/json"},
            )
        if resp.status_code >= 400:
            raise ProviderError(
                f"Token request failed ({resp.status_code})", retryable=False, status_code=resp.status_code
            )
        body = resp.json()
        self.ctx.tokens = OAuthTokens(
            access_token=body["access_token"], expires_at=time.time() + float(body.get("expires_in") or 1800)
        )
        self.tokens_changed = True

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.ctx.tokens.access_token}",
            "Accept": "application/json",
            "Content-Type": "application/json",
        }

    def _url(self, path: str) -> str:
        return f"{_host(self.ctx.sandbox)}/{path.lstrip('/')}"

    def _error_reason(self, resp: Any) -> str:
        try:
            err = resp.json().get("ia::result", {}).get("ia::error") or resp.json().get("error") or {}
        except ValueError:
            err = {}
        text = err.get("message") if isinstance(err, dict) else str(err)
        return f"Intacct {resp.status_code}: {text or resp.text[:300]}"

    async def _find(self, obj: str, field: str, value: str) -> dict[str, Any] | None:
        data = await self.request(
            "POST",
            self.paths["query"],
            json={"object": obj, "fields": ["key", "id", "total"], "filters": [{"$eq": {field: value}}], "size": 1},
        )
        rows = data.get("ia::result") or []
        return rows[0] if rows else None

    async def push_contact(self, contact: SyncContact, external_id: str | None) -> PushResult:
        kind = "customer" if contact.kind == "customer" else "vendor"
        key = external_id
        if not key:
            found = await self._find(self.paths[kind], "name", contact.name[:100])
            if found:
                return PushResult(external_id=str(found["key"]))
        body: dict[str, Any] = {"name": contact.name[:100]}
        if contact.email:
            body["email"] = contact.email
        if key:
            data = await self.request("PATCH", f"{self.paths[kind]}/{key}", json=body)
        else:
            data = await self.request("POST", self.paths[kind], json=body)
        row = data.get("ia::result") or {}
        return PushResult(external_id=str(row.get("key") or key))

    async def ensure_tracking(self, project_code: str, project_name: str) -> str:
        pid = (project_code or project_name)[:20]
        found = await self._find(self.paths["project"], "id", pid)
        if found:
            return str(found["key"])
        data = await self.request("POST", self.paths["project"], json={"id": pid, "name": (project_name or pid)[:80]})
        return str((data.get("ia::result") or {})["key"])

    def document_body(self, doc: SyncDocument, contact_external_id: str) -> dict[str, Any]:
        """The JSON of an invoice, bill or purchasing document (exposed for contract tests)."""
        mapping = self.ctx.mapping
        project = self.ctx.tracking.get(doc.project_code or doc.project_name)
        lines = []
        for ln in doc.lines:
            row: dict[str, Any] = {
                "memo": ln.description[:200],
                "txnAmount": f"{money(ln.net):.2f}",
                "glAccount": {"id": mapping.account(ln.category)[0]},
            }
            if project:
                row["dimensions"] = {"project": {"key": project}}
            tax_key = mapping.tax_key(ln.tax_code, doc.tax_direction)
            if tax_key:
                row["taxDetail"] = {"id": tax_key}
            lines.append(row)
        body: dict[str, Any] = {
            "referenceNumber": doc.record_id,
            "documentNumber": doc.number[:40],
            "postingDate": doc.doc_date.isoformat(),
            "currency": {"txnCurrency": doc.currency},
            "lines": lines,
        }
        if doc.is_memo:
            body["documentType"] = self.document_types[doc.record_type]
            body["vendor"] = {"key": contact_external_id}
            if doc.reference:
                body["description"] = f"Change to {doc.reference}"
        else:
            body["customer" if doc.is_sales else "vendor"] = {"key": contact_external_id}
            if doc.due_date:
                body["dueDate"] = doc.due_date.isoformat()
        return body

    async def push_document(
        self, doc: SyncDocument, contact_external_id: str, external_id: str | None, external_version: str | None
    ) -> PushResult:
        path = self.paths[doc.record_type]
        body = self.document_body(doc, contact_external_id)
        key = external_id
        if not key:
            # A retry after a lost response must not create a second document.
            found = await self._find(path, "referenceNumber", doc.record_id)
            key = str(found["key"]) if found else None
        # UNSOURCED whether the API honours the header; the lookup above is the guarantee.
        headers = {"Idempotency-Key": f"{doc.record_type}-{doc.record_id}-{doc.payload_hash()[:16]}"}
        if key:
            data = await self.request("PATCH", f"{path}/{key}", json=body, headers=headers)
        else:
            data = await self.request("POST", path, json=body, headers=headers)
        row = data.get("ia::result") or {}
        if not row.get("key") and not key:
            raise ProviderError(f"Intacct returned no key for {doc.number}", retryable=False)
        total = row.get("totalTxnAmount") or row.get("total")
        return PushResult(
            external_id=str(row.get("key") or key),
            remote_total=money(total) if total is not None else None,
        )

    async def pull_payments(self, document_ids: dict[str, str], since: str | None) -> list[RemotePayment]:
        """Payment status is not pulled yet; the reconciliation report covers totals."""
        return []
