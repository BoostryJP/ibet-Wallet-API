"""
Copyright BOOSTRY Co., Ltd.

Licensed under the Apache License, Version 2.0 (the "License");
you may not use this file except in compliance with the License.

You may obtain a copy of the License at
http://www.apache.org/licenses/LICENSE-2.0

Unless required by applicable law or agreed to in writing,
software distributed under the License is distributed on an "AS IS" BASIS,
WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.

See the License for the specific language governing permissions and
limitations under the License.

SPDX-License-Identifier: Apache-2.0
"""

from datetime import datetime
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import db_async_session
from app.main import app
from app.model.db import (
    IDXTransfer,
    IDXTransferApproval,
    IDXTransferSourceEventType,
    Listing,
)


@pytest.fixture
def client() -> TestClient:
    """Allow database-mocked API tests to run without shared service fixtures."""
    return TestClient(app)


class TestTransferHistoryCount:
    """Verify count query reuse through all three transfer history endpoints."""

    token_address = "0x" + "1" * 40
    account_address = "0x" + "2" * 40

    @pytest.mark.parametrize("method", ["GET", "POST", "ALL"])
    @pytest.mark.parametrize("empty", [False, True])
    @pytest.mark.parametrize(
        ("filters", "filtered"),
        [
            pytest.param({}, False, id="no-filters"),
            pytest.param({"source_event": "Transfer"}, True, id="source-event"),
            pytest.param({"data": ""}, True, id="empty-data"),
            pytest.param({"transaction_hash": ""}, True, id="transaction-hash"),
            pytest.param({"from_address": account_address}, True, id="from-address"),
            pytest.param({"to_address": account_address}, True, id="to-address"),
            pytest.param(
                {"created_from": "2026-11-30T00:00:00Z"}, True, id="created-from"
            ),
            pytest.param({"created_to": "2026-11-30T00:00:00Z"}, True, id="created-to"),
            pytest.param({"value": 0}, True, id="zero-value"),
            pytest.param({"value": 0, "value_operator": 1}, True, id="value-gte"),
            pytest.param({"value": 0, "value_operator": 2}, True, id="value-lte"),
            pytest.param({"value_operator": 1}, False, id="operator-without-value"),
            pytest.param({"offset": 0, "limit": 10}, False, id="pagination"),
        ],
    )
    def test_normal_count_queries(
        self,
        client: TestClient,
        monkeypatch: pytest.MonkeyPatch,
        method: str,
        empty: bool,
        filters: dict[str, Any],
        filtered: bool,
    ):
        self._assert_count_queries(
            client, monkeypatch, method, empty, filters, filtered
        )

    def _assert_count_queries(
        self,
        client: TestClient,
        monkeypatch: pytest.MonkeyPatch,
        method: str,
        empty: bool,
        filters: dict[str, Any],
        filtered: bool,
    ):
        total = 0 if empty else 1
        count = 0 if filtered else total
        session = AsyncMock(spec=AsyncSession)
        listing_result = MagicMock()
        listing_result.first.return_value = Listing(token_address=self.token_address)
        history_result = MagicMock()
        transfers: list[IDXTransfer] = (
            []
            if count == 0
            else [
                IDXTransfer(
                    transaction_hash="0x" + "3" * 64,
                    token_address=self.token_address,
                    from_address=self.account_address,
                    to_address="0x" + "4" * 40,
                    value=10,
                    source_event=IDXTransferSourceEventType.TRANSFER,
                    data=None,
                    message=None,
                    created=datetime(2026, 11, 30),
                )
            ]
        )
        history_result.all.return_value = transfers
        session.scalars.side_effect = (
            [history_result] if method == "ALL" else [listing_result, history_result]
        )
        session.scalar.side_effect = [total, count] if filtered else [total]

        # Mock only the database dependency; exercise routing and response validation.
        monkeypatch.setitem(app.dependency_overrides, db_async_session, lambda: session)
        url = (
            "/Token/TransferHistory"
            if method == "ALL"
            else f"/Token/{self.token_address}/TransferHistory"
        )
        if method != "POST":
            response = client.get(url, params=filters)
        else:
            response = client.post(url + "/Search", json=filters)

        assert response.status_code == 200
        assert response.json() == {
            "meta": {"code": 200, "message": "OK"},
            "data": {
                "result_set": {
                    "count": count,
                    "total": total,
                    "offset": filters.get("offset"),
                    "limit": filters.get("limit"),
                },
                "transfer_history": (
                    []
                    if count == 0
                    else [
                        {
                            "transaction_hash": "0x" + "3" * 64,
                            "token_address": self.token_address,
                            "from_address": self.account_address,
                            "to_address": "0x" + "4" * 40,
                            "value": 10,
                            "source_event": "Transfer",
                            "data": None,
                            "message": None,
                            "created": "2026/11/30 09:00:00",
                        }
                    ]
                ),
            },
        }
        assert session.scalar.await_count == (2 if filtered else 1)
        assert session.scalars.await_count == (1 if method == "ALL" else 2)

    @pytest.mark.parametrize("method", ["GET", "POST", "ALL"])
    @pytest.mark.parametrize("filtered", [False, True])
    def test_normal_scoped_count_queries(
        self,
        client: TestClient,
        monkeypatch: pytest.MonkeyPatch,
        method: str,
        filtered: bool,
    ):
        # Account scope affects total and must not force a second count by itself.
        filters: dict[str, Any] = (
            {"account_tag": "test"}
            if method != "POST"
            else {
                "account_address_list": [self.account_address],
                "sort_item": "created",
            }
        )
        if filtered:
            filters["value"] = 0
        self._assert_count_queries(
            client, monkeypatch, method, False, filters, filtered
        )

    def test_normal_all_token_filter(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ):
        self._assert_count_queries(
            client,
            monkeypatch,
            "ALL",
            False,
            {"token_address": self.token_address},
            True,
        )

    @pytest.mark.parametrize(
        "filters",
        [
            {"value": 0, "value_operator": None},
            {"value": None},
        ],
    )
    def test_normal_search_ignored_value_filter(
        self,
        client: TestClient,
        monkeypatch: pytest.MonkeyPatch,
        filters: dict[str, Any],
    ):
        # Preserve Search compatibility when the value comparison is disabled.
        self._assert_count_queries(client, monkeypatch, "POST", False, filters, False)


class TestTransferApprovalHistoryCount:
    """Verify count reuse for transfer approval histories and their search filters."""

    token_address = "0x" + "1" * 40
    account_address = "0x" + "2" * 40

    @pytest.mark.parametrize("method", ["GET", "POST"])
    @pytest.mark.parametrize("empty", [False, True])
    @pytest.mark.parametrize(
        ("filters", "filtered"),
        [
            pytest.param({}, False, id="no-filters"),
            pytest.param({"from_address": ""}, True, id="empty-from-address"),
            pytest.param({"to_address": account_address}, True, id="to-address"),
            pytest.param({"value": 0}, True, id="zero-value"),
            pytest.param({"value": 0, "value_operator": 1}, True, id="value-gte"),
            pytest.param({"value": 0, "value_operator": 2}, True, id="value-lte"),
            pytest.param({"value_operator": 1}, False, id="operator-without-value"),
        ],
    )
    def test_normal_count_queries(
        self,
        client: TestClient,
        monkeypatch: pytest.MonkeyPatch,
        method: str,
        empty: bool,
        filters: dict[str, Any],
        filtered: bool,
    ):
        self._assert_count_queries(
            client, monkeypatch, method, empty, filters, filtered
        )

    def _assert_count_queries(
        self,
        client: TestClient,
        monkeypatch: pytest.MonkeyPatch,
        method: str,
        empty: bool,
        filters: dict[str, Any],
        filtered: bool,
    ):
        total = 0 if empty else 3
        count = 0 if empty else (1 if filtered else total)
        session = AsyncMock(spec=AsyncSession)
        listing_result = MagicMock()
        listing_result.first.return_value = Listing(token_address=self.token_address)
        history_result = MagicMock()
        history_result.all.return_value = list[IDXTransferApproval]()
        session.scalars.side_effect = [listing_result, history_result]
        session.scalar.side_effect = [total, count] if filtered else [total]

        # A zero-sized page verifies total and count independently of returned rows.
        request_data = {**filters, "offset": 0, "limit": 0}
        monkeypatch.setitem(app.dependency_overrides, db_async_session, lambda: session)
        url = f"/Token/{self.token_address}/TransferApprovalHistory"
        if method == "GET":
            response = client.get(url, params=request_data)
        else:
            response = client.post(url + "/Search", json=request_data)

        assert response.status_code == 200
        assert response.json() == {
            "meta": {"code": 200, "message": "OK"},
            "data": {
                "result_set": {"count": count, "total": total, "offset": 0, "limit": 0},
                "transfer_approval_history": [],
            },
        }
        assert session.scalar.await_count == (2 if filtered else 1)
        assert session.scalars.await_count == 2

    @pytest.mark.parametrize("method", ["GET", "POST"])
    @pytest.mark.parametrize("filtered", [False, True])
    def test_normal_scoped_count_queries(
        self,
        client: TestClient,
        monkeypatch: pytest.MonkeyPatch,
        method: str,
        filtered: bool,
    ):
        # Account scope is already included in the total query.
        filters: dict[str, Any] = (
            {"account_tag": "test"}
            if method == "GET"
            else {
                "account_address_list": [self.account_address],
                "sort_item": "created",
            }
        )
        if filtered:
            filters["value"] = 0
        self._assert_count_queries(
            client, monkeypatch, method, False, filters, filtered
        )

    @pytest.mark.parametrize(
        "field",
        [
            "application_datetime_from",
            "application_datetime_to",
            "application_blocktimestamp_from",
            "application_blocktimestamp_to",
            "approval_datetime_from",
            "approval_datetime_to",
            "approval_blocktimestamp_from",
            "approval_blocktimestamp_to",
        ],
    )
    def test_normal_search_datetime_filter(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch, field: str
    ):
        self._assert_count_queries(
            client, monkeypatch, "POST", False, {field: "2026-11-30T00:00:00Z"}, True
        )

    def test_normal_search_ignored_value_filter(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ):
        self._assert_count_queries(
            client,
            monkeypatch,
            "POST",
            False,
            {"value": 0, "value_operator": None},
            False,
        )
