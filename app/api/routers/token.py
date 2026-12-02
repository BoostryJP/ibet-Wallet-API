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

from datetime import datetime, timezone
from typing import TYPE_CHECKING, Annotated, Optional, Sequence

from fastapi import APIRouter, Path, Query
from pydantic import UUID4
from sqlalchemy import String, and_, asc, case, cast, desc, func, or_, select
from sqlalchemy.engine import Row
from sqlalchemy.orm import aliased

from app import config, log
from app.contracts import AsyncContract
from app.database import DBAsyncSession
from app.errors import DataNotExistsError, InvalidParameterError, ServiceUnavailable
from app.model.db import (
    AccountTag,
    IDXLockedPosition,
    IDXPosition,
    IDXTransfer,
    IDXTransferApproval,
    IDXTransferSourceEventType,
    Listing,
    TokenHolder as TokenHolderModel,
    TokenHolderBatchStatus,
    TokenHoldersList,
)
from app.model.schema import (
    CreateTokenHoldersCollectionRequest,
    CreateTokenHoldersCollectionResponse,
    ListAllTokenHoldersQuery,
    ListAllTransferApprovalHistoryQuery,
    ListAllTransferHistoryQuery,
    ListTokenTransferHistoryQuery,
    RetrieveTokenHoldersCountQuery,
    SearchTokenHoldersRequest,
    SearchTokenHoldersSortItem,
    SearchTransferApprovalHistoryRequest,
    SearchTransferApprovalHistorySortItem,
    SearchTransferHistoryRequest,
    SearchTransferHistorySortItem,
    TokenHoldersCollectionResponse,
    TokenHoldersCountResponse,
    TokenHoldersResponse,
    TokenStatusResponse,
    TransferApprovalHistoriesResponse,
    TransferHistoriesResponse,
)
from app.model.schema.base import (
    GenericSuccessResponse,
    ResultSet,
    SortOrder,
    Success200MetaModel,
    SuccessResponse,
    TokenType,
    ValueOperator,
)
from app.model.schema.token import (
    TokenHolder as TokenHolderSchema,
    TokenHoldersCollectionBatchStatus,
    TokenHoldersCollectionHolder,
    TransferApprovalHistory as TransferApprovalHistorySchema,
    TransferDataMessage as TransferDataMessageSchema,
    TransferHistory as TransferHistorySchema,
    TransferSourceEvent,
    TransferWithMessage as TransferWithMessageSchema,
)
from app.model.type import EthereumAddress
from app.utils.asyncio_utils import SemaphoreTaskGroup
from app.utils.docs_utils import get_routers_responses
from app.utils.fastapi_utils import json_response
from app.utils.web3_utils import AsyncWeb3Wrapper

LOG = log.get_logger()
async_web3 = AsyncWeb3Wrapper()

router = APIRouter(prefix="", tags=["token_info"])

_TRANSFER_HISTORY_RESPONSE_COLUMNS = (
    IDXTransfer.transaction_hash,
    IDXTransfer.token_address,
    IDXTransfer.from_address,
    IDXTransfer.to_address,
    IDXTransfer.value,
    IDXTransfer.source_event,
    IDXTransfer.data,
    IDXTransfer.message,
    IDXTransfer.created,
)


def _serialize_transfer_history(
    transaction_hash: str | None,
    token_address: str | None,
    from_address: str | None,
    to_address: str | None,
    value: int | None,
    source_event: IDXTransferSourceEventType,
    data: dict[str, object] | None,
    message: str | None,
    created: datetime,
) -> dict[str, object]:
    assert created is not None
    return {
        "transaction_hash": transaction_hash,
        "token_address": token_address,
        "from_address": from_address,
        "to_address": to_address,
        "value": value,
        "source_event": source_event,
        "data": data,
        "message": message,
        "created": IDXTransfer.format_timestamp(created),
    }


# GET: /Token/{token_address}/Status
@router.get(
    "/Token/{token_address}/Status",
    summary="Token Status",
    operation_id="TokenStatus",
    response_model=GenericSuccessResponse[TokenStatusResponse],
    responses=get_routers_responses(
        DataNotExistsError, InvalidParameterError, ServiceUnavailable
    ),
)
async def get_token_status(
    token_address: Annotated[EthereumAddress, Path(description="Token address")],
):
    """Retrieve a token's current name, issuer, status, and transferability from contracts.

    The token must be registered in TokenList.
    Tokens do not need to be registered with this wallet service. `status=false` indicates a suspended token; `transferable` indicates whether transfers are enabled.

    Errors:
    - 400 `InvalidParameterError` (code 88): the token address is invalid.
    - 404 `DataNotExistsError` (code 30): the token or its attributes cannot be resolved.
    - 503 `ServiceUnavailable` (code 503): contract access is temporarily unavailable.
    """
    try:
        # TokenList-Contractへの接続
        list_contract = AsyncContract.get_contract(
            "TokenList", str(config.TOKEN_LIST_CONTRACT_ADDRESS)
        )

        # TokenList-Contractからトークンの情報を取得する
        token = await AsyncContract.call_function(
            contract=list_contract,
            function_name="getTokenByAddress",
            args=(token_address,),
            default_returns=(config.ZERO_ADDRESS, "", config.ZERO_ADDRESS),
        )
        token_template = token[1]
        owner_address = token[2]

        # Token-Contractへの接続
        token_contract = AsyncContract.get_contract(token_template, token_address)
        async with SemaphoreTaskGroup(max_concurrency=3) as tg:
            name_task = tg.create_task(
                AsyncContract.call_function(
                    contract=token_contract,
                    function_name="name",
                    args=(),
                    expected_type=str,
                )
            )
            status_task = tg.create_task(
                AsyncContract.call_function(
                    contract=token_contract,
                    function_name="status",
                    args=(),
                    expected_type=bool,
                )
            )
            transferable_task = tg.create_task(
                AsyncContract.call_function(
                    contract=token_contract,
                    function_name="transferable",
                    args=(),
                    expected_type=bool,
                )
            )
        name = name_task.result()
        status = status_task.result()
        transferable = transferable_task.result()
    except* ServiceUnavailable:
        raise ServiceUnavailable("Service is temporarily unavailable") from None
    except* Exception:
        raise DataNotExistsError("token_address: %s" % token_address)

    response_json = {
        "token_template": token_template,
        "owner_address": owner_address,
        "name": name,
        "status": status,
        "transferable": transferable,
    }
    if TYPE_CHECKING:
        _ = GenericSuccessResponse[TokenStatusResponse](
            meta=Success200MetaModel(code=200, message="OK"),
            data=TokenStatusResponse(
                token_template=TokenType(token_template),
                owner_address=owner_address,
                name=name,
                status=status,
                transferable=transferable,
            ),
        )
    return json_response({**SuccessResponse.default(), "data": response_json})


# GET: /Token/{token_address}/Holders
@router.get(
    "/Token/{token_address}/Holders",
    summary="Token holders",
    operation_id="TokenHolders",
    response_model=GenericSuccessResponse[TokenHoldersResponse],
    responses=get_routers_responses(DataNotExistsError, InvalidParameterError),
)
async def get_token_holders(
    async_session: DBAsyncSession,
    token_address: Annotated[EthereumAddress, Path(description="Token address")],
    request_query: Annotated[ListAllTokenHoldersQuery, Query()],
):
    """List holders of a token registered with this service, including private listings.

    A holder must have a positive balance, pending transfer, exchange balance, exchange commitment, or locked quantity.
    `locked` sums locks per account. Numeric filters apply only when both the value and its operator are supplied.
    Results are ordered by the time each holder position was created, newest first.
    `result_set.total` counts holders after the account-tag restriction; `count` applies the remaining filters, before pagination.

    Errors:
    - 400 `InvalidParameterError` (code 88): the request is invalid.
    - 404 `DataNotExistsError` (code 30): the token is not registered with this service.
    """
    # Check if it is a valid token
    listed_token = (
        await async_session.scalars(
            select(Listing).where(Listing.token_address == token_address).limit(1)
        )
    ).first()
    if listed_token is None:
        raise DataNotExistsError("token_address: %s" % token_address)

    limit = request_query.limit
    offset = request_query.offset

    # Retrieve Token Holders List
    locked_position_summary = (
        select(
            IDXLockedPosition.token_address,
            IDXLockedPosition.account_address,
            func.sum(IDXLockedPosition.value).label("locked"),
        )
        .where(IDXLockedPosition.token_address == token_address)
        .group_by(
            IDXLockedPosition.token_address,
            IDXLockedPosition.account_address,
        )
        .subquery()
    )
    stmt = (
        select(IDXPosition, func.coalesce(locked_position_summary.c.locked, 0))
        .outerjoin(
            locked_position_summary,
            and_(
                locked_position_summary.c.token_address == IDXPosition.token_address,
                locked_position_summary.c.account_address
                == IDXPosition.account_address,
            ),
        )
        .where(IDXPosition.token_address == token_address)
        .where(
            or_(
                IDXPosition.balance > 0,
                IDXPosition.pending_transfer > 0,
                IDXPosition.exchange_balance > 0,
                IDXPosition.exchange_commitment > 0,
                locked_position_summary.c.locked > 0,
            )
        )
    )
    if request_query.account_tag is not None:
        position_account = aliased(AccountTag)
        lock_position_account = aliased(AccountTag)
        stmt = stmt.outerjoin(
            position_account,
            IDXPosition.account_address == position_account.account_address,
        ).outerjoin(
            lock_position_account,
            locked_position_summary.c.account_address
            == lock_position_account.account_address,
        )
        stmt = stmt.where(
            or_(
                position_account.account_tag == request_query.account_tag,
                lock_position_account.account_tag == request_query.account_tag,
            )
        )

    has_filters = any(
        (
            request_query.account_tag is not None,
            request_query.exclude_owner is True,
            request_query.amount is not None
            and request_query.amount_operator is not None,
            request_query.pending_transfer is not None
            and request_query.pending_transfer_operator is not None,
            request_query.exchange_balance is not None
            and request_query.exchange_balance_operator is not None,
            request_query.exchange_commitment is not None
            and request_query.exchange_commitment_operator is not None,
            request_query.locked is not None
            and request_query.locked_operator is not None,
        )
    )

    if has_filters:
        total = await async_session.scalar(
            select(func.count()).select_from(
                stmt.with_only_columns(1).order_by(None).subquery()
            )
        )
    else:
        total = None

    if request_query.exclude_owner is True:
        stmt = stmt.where(IDXPosition.account_address != listed_token.owner_address)
    if request_query.amount is not None and request_query.amount_operator is not None:
        match request_query.amount_operator:
            case ValueOperator.EQUAL:
                stmt = stmt.where(IDXPosition.balance == request_query.amount)
            case ValueOperator.GTE:
                stmt = stmt.where(IDXPosition.balance >= request_query.amount)
            case ValueOperator.LTE:
                stmt = stmt.where(IDXPosition.balance <= request_query.amount)
    if (
        request_query.pending_transfer is not None
        and request_query.pending_transfer_operator is not None
    ):
        match request_query.pending_transfer_operator:
            case ValueOperator.EQUAL:
                stmt = stmt.where(
                    IDXPosition.pending_transfer == request_query.pending_transfer
                )
            case ValueOperator.GTE:
                stmt = stmt.where(
                    IDXPosition.pending_transfer >= request_query.pending_transfer
                )
            case ValueOperator.LTE:
                stmt = stmt.where(
                    IDXPosition.pending_transfer <= request_query.pending_transfer
                )
    if (
        request_query.exchange_balance is not None
        and request_query.exchange_balance_operator is not None
    ):
        match request_query.exchange_balance_operator:
            case ValueOperator.EQUAL:
                stmt = stmt.where(
                    IDXPosition.exchange_balance == request_query.exchange_balance
                )
            case ValueOperator.GTE:
                stmt = stmt.where(
                    IDXPosition.exchange_balance >= request_query.exchange_balance
                )
            case ValueOperator.LTE:
                stmt = stmt.where(
                    IDXPosition.exchange_balance <= request_query.exchange_balance
                )
    if (
        request_query.exchange_commitment is not None
        and request_query.exchange_commitment_operator is not None
    ):
        match request_query.exchange_commitment_operator:
            case ValueOperator.EQUAL:
                stmt = stmt.where(
                    IDXPosition.exchange_commitment == request_query.exchange_commitment
                )
            case ValueOperator.GTE:
                stmt = stmt.where(
                    IDXPosition.exchange_commitment >= request_query.exchange_commitment
                )
            case ValueOperator.LTE:
                stmt = stmt.where(
                    IDXPosition.exchange_commitment <= request_query.exchange_commitment
                )
    if request_query.locked is not None and request_query.locked_operator is not None:
        match request_query.locked_operator:
            case ValueOperator.EQUAL:
                stmt = stmt.where(
                    locked_position_summary.c.locked == request_query.locked
                )
            case ValueOperator.GTE:
                stmt = stmt.where(
                    locked_position_summary.c.locked >= request_query.locked
                )
            case ValueOperator.LTE:
                stmt = stmt.where(
                    locked_position_summary.c.locked <= request_query.locked
                )

    count = await async_session.scalar(
        select(func.count()).select_from(
            stmt.with_only_columns(1).order_by(None).subquery()
        )
    )
    if total is None:
        total = count

    # Pagination
    if limit is not None:
        stmt = stmt.limit(limit)
    if offset is not None:
        stmt = stmt.offset(offset)

    holders: Sequence[Row[tuple[IDXPosition, int]]] = (
        await async_session.execute(stmt.order_by(desc(IDXPosition.created)))
    ).all()

    resp_body = {
        "result_set": {
            "count": count,
            "offset": offset,
            "limit": limit,
            "total": total,
        },
        "token_holder_list": [
            {
                "token_address": holder[0].token_address,
                "account_address": holder[0].account_address,
                "amount": holder[0].balance if holder[0].balance else 0,
                "pending_transfer": (
                    holder[0].pending_transfer if holder[0].pending_transfer else 0
                ),
                "exchange_balance": (
                    holder[0].exchange_balance if holder[0].exchange_balance else 0
                ),
                "exchange_commitment": (
                    holder[0].exchange_commitment
                    if holder[0].exchange_commitment
                    else 0
                ),
                "locked": holder[1] if holder[1] else 0,
            }
            for holder in holders
        ],
    }

    if TYPE_CHECKING:
        _ = GenericSuccessResponse[TokenHoldersResponse](
            meta=Success200MetaModel(code=200, message="OK"),
            data=TokenHoldersResponse(
                result_set=ResultSet(
                    count=count,
                    offset=offset,
                    limit=limit,
                    total=total,
                ),
                token_holder_list=[
                    TokenHolderSchema(
                        token_address=holder[0].token_address,
                        account_address=holder[0].account_address,
                        amount=holder[0].balance if holder[0].balance else 0,
                        pending_transfer=holder[0].pending_transfer
                        if holder[0].pending_transfer
                        else 0,
                        exchange_balance=holder[0].exchange_balance
                        if holder[0].exchange_balance
                        else 0,
                        exchange_commitment=holder[0].exchange_commitment
                        if holder[0].exchange_commitment
                        else 0,
                        locked=holder[1] if holder[1] else 0,
                    )
                    for holder in holders
                ],
            ),
        )
    return json_response({**SuccessResponse.default(), "data": resp_body})


# POST: /Token/{token_address}/Holders/Search
@router.post(
    "/Token/{token_address}/Holders/Search",
    summary="Search Token holders",
    operation_id="SearchTokenHolders",
    response_model=GenericSuccessResponse[TokenHoldersResponse],
    responses=get_routers_responses(DataNotExistsError, InvalidParameterError),
)
async def search_token_holders(
    async_session: DBAsyncSession,
    data: SearchTokenHoldersRequest,
    token_address: Annotated[EthereumAddress, Path(description="Token address")],
):
    """Search holders of a token registered with this service using a request body.

    Private listings are also eligible. Only holders with a positive balance component or lock are considered.
    `account_address_list` restricts accounts; an empty list imposes no account restriction.
    Numeric filters require both a value and an operator. The `locked` filter compares each individual lock quantity, not the account total; the returned `locked` amount sums only matching locks.
    Selecting `account_address_list` as the sort item follows the supplied address order; with an empty list it falls back to creation time.
    `result_set.total` counts holders after the account-list restriction; `count` applies the remaining filters, before pagination.

    Errors:
    - 400 `InvalidParameterError` (code 88): the request is invalid.
    - 404 `DataNotExistsError` (code 30): the token is not registered with this service.
    """
    # Check if the token exists in the list
    listed_token = (
        await async_session.scalars(
            select(Listing).where(Listing.token_address == token_address).limit(1)
        )
    ).first()
    if listed_token is None:
        raise DataNotExistsError("token_address: %s" % token_address)

    limit = data.limit
    offset = data.offset
    # Get token holders
    # add order_by id to bridge the difference between postgres and mysql
    stmt = (
        select(IDXPosition, func.coalesce(func.sum(IDXLockedPosition.value), 0))
        .outerjoin(
            IDXLockedPosition,
            and_(
                IDXLockedPosition.token_address == token_address,
                IDXLockedPosition.account_address == IDXPosition.account_address,
            ),
        )
        .where(IDXPosition.token_address == token_address)
        .where(
            or_(
                IDXPosition.balance > 0,
                IDXPosition.pending_transfer > 0,
                IDXPosition.exchange_balance > 0,
                IDXPosition.exchange_commitment > 0,
                IDXLockedPosition.value > 0,
            )
        )
        .group_by(
            IDXPosition.token_address,
            IDXPosition.account_address,
            IDXLockedPosition.account_address,
        )
    )
    if len(data.account_address_list) > 0:
        stmt = stmt.where(
            or_(
                IDXPosition.account_address.in_(data.account_address_list),
                IDXLockedPosition.account_address.in_(data.account_address_list),
            )
        )
    total = await async_session.scalar(
        select(func.count()).select_from(
            stmt.with_only_columns(1).order_by(None).subquery()
        )
    )

    if data.exclude_owner is True:
        stmt = stmt.where(IDXPosition.account_address != listed_token.owner_address)
    if data.amount is not None and data.amount_operator is not None:
        match data.amount_operator:
            case ValueOperator.EQUAL:
                stmt = stmt.where(IDXPosition.balance == data.amount)
            case ValueOperator.GTE:
                stmt = stmt.where(IDXPosition.balance >= data.amount)
            case ValueOperator.LTE:
                stmt = stmt.where(IDXPosition.balance <= data.amount)
    if data.pending_transfer is not None and data.pending_transfer_operator is not None:
        match data.pending_transfer_operator:
            case ValueOperator.EQUAL:
                stmt = stmt.where(IDXPosition.pending_transfer == data.pending_transfer)
            case ValueOperator.GTE:
                stmt = stmt.where(IDXPosition.pending_transfer >= data.pending_transfer)
            case ValueOperator.LTE:
                stmt = stmt.where(IDXPosition.pending_transfer <= data.pending_transfer)
    if data.exchange_balance is not None and data.exchange_balance_operator is not None:
        match data.exchange_balance_operator:
            case ValueOperator.EQUAL:
                stmt = stmt.where(IDXPosition.exchange_balance == data.exchange_balance)
            case ValueOperator.GTE:
                stmt = stmt.where(IDXPosition.exchange_balance >= data.exchange_balance)
            case ValueOperator.LTE:
                stmt = stmt.where(IDXPosition.exchange_balance <= data.exchange_balance)
    if (
        data.exchange_commitment is not None
        and data.exchange_commitment_operator is not None
    ):
        match data.exchange_commitment_operator:
            case ValueOperator.EQUAL:
                stmt = stmt.where(
                    IDXPosition.exchange_commitment == data.exchange_commitment
                )
            case ValueOperator.GTE:
                stmt = stmt.where(
                    IDXPosition.exchange_commitment >= data.exchange_commitment
                )
            case ValueOperator.LTE:
                stmt = stmt.where(
                    IDXPosition.exchange_commitment <= data.exchange_commitment
                )
    if data.locked is not None and data.locked_operator is not None:
        match data.locked_operator:
            case ValueOperator.EQUAL:
                stmt = stmt.where(IDXLockedPosition.value == data.locked)
            case ValueOperator.GTE:
                stmt = stmt.where(IDXLockedPosition.value >= data.locked)
            case ValueOperator.LTE:
                stmt = stmt.where(IDXLockedPosition.value <= data.locked)

    count = await async_session.scalar(
        select(func.count()).select_from(
            stmt.with_only_columns(1).order_by(None).subquery()
        )
    )

    # Sort
    sort_item = data.sort_item
    sort_order = data.sort_order

    def _order(order: SortOrder):
        return asc if order == SortOrder.ASC else desc

    if (
        sort_item == SearchTokenHoldersSortItem.account_address_list
        and len(data.account_address_list) > 0
    ):
        stmt = stmt.order_by(
            _order(sort_order)(
                case(
                    {
                        account_address: i
                        for i, account_address in enumerate(data.account_address_list)
                    },
                    value=IDXPosition.account_address,
                )
            )
        )
    elif sort_item == SearchTokenHoldersSortItem.locked:
        stmt = stmt.order_by(
            _order(sort_order)(func.coalesce(func.sum(IDXLockedPosition.value), 0))
        )
    elif sort_item == SearchTokenHoldersSortItem.amount:
        stmt = stmt.order_by(_order(sort_order)(IDXPosition.balance))
    else:
        if sort_item == SearchTokenHoldersSortItem.account_address_list:
            sort_item = SearchTokenHoldersSortItem.created
        sort_attr = getattr(IDXPosition, sort_item.value)
        stmt = stmt.order_by(_order(sort_order)(sort_attr))

    # NOTE: Set secondary sort for consistent results
    if sort_item != SearchTokenHoldersSortItem.created:
        stmt = stmt.order_by(desc(IDXPosition.created))

    # Pagination
    if limit is not None:
        stmt = stmt.limit(limit)
    if offset is not None:
        stmt = stmt.offset(offset)

    holders: Sequence[Row[tuple[IDXPosition, int]]] = (
        await async_session.execute(stmt)
    ).all()

    resp_body = {
        "result_set": {
            "count": count,
            "offset": offset,
            "limit": limit,
            "total": total,
        },
        "token_holder_list": [
            {
                "token_address": holder[0].token_address,
                "account_address": holder[0].account_address,
                "amount": holder[0].balance if holder[0].balance else 0,
                "pending_transfer": (
                    holder[0].pending_transfer if holder[0].pending_transfer else 0
                ),
                "exchange_balance": (
                    holder[0].exchange_balance if holder[0].exchange_balance else 0
                ),
                "exchange_commitment": (
                    holder[0].exchange_commitment
                    if holder[0].exchange_commitment
                    else 0
                ),
                "locked": holder[1] if holder[1] else 0,
            }
            for holder in holders
        ],
    }

    if TYPE_CHECKING:
        _ = GenericSuccessResponse[TokenHoldersResponse](
            meta=Success200MetaModel(code=200, message="OK"),
            data=TokenHoldersResponse(
                result_set=ResultSet(
                    count=count,
                    offset=offset,
                    limit=limit,
                    total=total,
                ),
                token_holder_list=[
                    TokenHolderSchema(
                        token_address=holder[0].token_address,
                        account_address=holder[0].account_address,
                        amount=holder[0].balance if holder[0].balance else 0,
                        pending_transfer=holder[0].pending_transfer
                        if holder[0].pending_transfer
                        else 0,
                        exchange_balance=holder[0].exchange_balance
                        if holder[0].exchange_balance
                        else 0,
                        exchange_commitment=holder[0].exchange_commitment
                        if holder[0].exchange_commitment
                        else 0,
                        locked=holder[1] if holder[1] else 0,
                    )
                    for holder in holders
                ],
            ),
        )
    return json_response({**SuccessResponse.default(), "data": resp_body})


# GET: /Token/{token_address}/Holders/Count
@router.get(
    "/Token/{token_address}/Holders/Count",
    summary="Token holders count",
    operation_id="TokenHoldersCount",
    response_model=GenericSuccessResponse[TokenHoldersCountResponse],
    responses=get_routers_responses(DataNotExistsError, InvalidParameterError),
)
async def get_token_holders_count(
    async_session: DBAsyncSession,
    token_address: Annotated[EthereumAddress, Path(description="Token address")],
    request_query: Annotated[RetrieveTokenHoldersCountQuery, Query()],
):
    """Count holders of a token registered with this service, including private listings.

    A holder must have a positive balance, pending transfer, exchange balance, exchange commitment, or locked quantity.
    Optional account-tag and issuer-exclusion filters apply. The result counts accounts, not token quantities.

    Errors:
    - 400 `InvalidParameterError` (code 88): the request is invalid.
    - 404 `DataNotExistsError` (code 30): the token is not registered with this service.
    """
    # Check if it is a valid token
    listed_token = (
        await async_session.scalars(
            select(Listing).where(Listing.token_address == token_address).limit(1)
        )
    ).first()
    if listed_token is None:
        raise DataNotExistsError("token_address: %s" % token_address)

    # Retrieve Token Holders
    locked_position_summary = (
        select(
            IDXLockedPosition.token_address,
            IDXLockedPosition.account_address,
            func.sum(IDXLockedPosition.value).label("locked"),
        )
        .where(IDXLockedPosition.token_address == token_address)
        .group_by(
            IDXLockedPosition.token_address,
            IDXLockedPosition.account_address,
        )
        .subquery()
    )
    stmt = (
        select(IDXPosition, func.coalesce(locked_position_summary.c.locked, 0))
        .outerjoin(
            locked_position_summary,
            and_(
                locked_position_summary.c.token_address == IDXPosition.token_address,
                locked_position_summary.c.account_address
                == IDXPosition.account_address,
            ),
        )
        .where(IDXPosition.token_address == token_address)
        .where(
            or_(
                IDXPosition.balance > 0,
                IDXPosition.pending_transfer > 0,
                IDXPosition.exchange_balance > 0,
                IDXPosition.exchange_commitment > 0,
                locked_position_summary.c.locked > 0,
            )
        )
    )
    if request_query.account_tag is not None:
        position_account = aliased(AccountTag)
        lock_position_account = aliased(AccountTag)
        stmt = stmt.outerjoin(
            position_account,
            IDXPosition.account_address == position_account.account_address,
        ).outerjoin(
            lock_position_account,
            locked_position_summary.c.account_address
            == lock_position_account.account_address,
        )
        stmt = stmt.where(
            or_(
                position_account.account_tag == request_query.account_tag,
                lock_position_account.account_tag == request_query.account_tag,
            )
        )
    if request_query.exclude_owner is True:
        stmt = stmt.where(IDXPosition.account_address != listed_token.owner_address)

    _count = (
        await async_session.scalar(
            select(func.count()).select_from(
                stmt.with_only_columns(1).order_by(None).subquery()
            )
        )
        or 0
    )

    resp_body = {"count": _count}

    if TYPE_CHECKING:
        _ = GenericSuccessResponse[TokenHoldersCountResponse](
            meta=Success200MetaModel(code=200, message="OK"),
            data=TokenHoldersCountResponse(count=_count),
        )
    return json_response({**SuccessResponse.default(), "data": resp_body})


# POST: /Token/{token_address}/Holders/Collection
@router.post(
    "/Token/{token_address}/Holders/Collection",
    summary="Execute Batch Getting Token Holders At Specific BlockNumber",
    operation_id="TokenHoldersCollection",
    response_model=GenericSuccessResponse[CreateTokenHoldersCollectionResponse],
    responses=get_routers_responses(DataNotExistsError, InvalidParameterError),
)
async def create_token_holders_collection(
    async_session: DBAsyncSession,
    data: CreateTokenHoldersCollectionRequest,
    token_address: Annotated[EthereumAddress, Path(description="Token address")],
):
    """Request asynchronous collection of token holders at a historical block.

    The token must be registered with this service, including private listings. `block_number` must be between 1 and the node's current block number, inclusive, and `list_id` must be a previously unused UUID v4.
    A new request returns `status="pending"`, which means the holder list is not yet ready.
    If a non-failed collection already exists for the token and block, its `list_id` and status are returned instead. Always use the returned ID for subsequent retrieval.
    Poll the collection retrieval endpoint until `status="done"`; `failed` indicates collection failure.

    Errors:
    - 400 `InvalidParameterError` (code 88): the request is invalid, the block is outside the allowed range, or `list_id` has already been used.
    - 404 `DataNotExistsError` (code 30): the token is not registered with this service.
    """
    list_id = str(data.list_id)
    block_number = data.block_number

    # ブロックナンバーのチェック
    if block_number > await async_web3.eth.block_number or block_number < 1:
        raise InvalidParameterError("Block number must be current or past one.")

    # 取扱トークンチェック
    # NOTE:非公開トークンも取扱対象とする
    listed_token = (
        await async_session.scalars(
            select(Listing).where(Listing.token_address == token_address).limit(1)
        )
    ).first()
    if listed_token is None:
        raise DataNotExistsError("token_address: %s" % token_address)

    # list_idの衝突チェック
    _same_list_id_record = (
        await async_session.scalars(
            select(TokenHoldersList).where(TokenHoldersList.list_id == list_id).limit(1)
        )
    ).first()
    if _same_list_id_record is not None:
        raise InvalidParameterError("list_id must be unique.")

    _same_combi_record = (
        await async_session.scalars(
            select(TokenHoldersList)
            .where(TokenHoldersList.token_address == token_address)
            .where(TokenHoldersList.block_number == block_number)
            .where(TokenHoldersList.batch_status != TokenHolderBatchStatus.FAILED)
            .limit(1)
        )
    ).first()

    if _same_combi_record is not None:
        # 同じブロックナンバー・トークンアドレスのコレクションが、PENDINGかDONEで既に存在する場合、
        # そのlist_idとstatusを返却する。
        if TYPE_CHECKING:
            # TODO: Migrate token_holders_list.batch_status to NOT NULL and update ORM typing.
            assert _same_combi_record.batch_status is not None
            _ = GenericSuccessResponse[CreateTokenHoldersCollectionResponse](
                meta=Success200MetaModel(code=200, message="OK"),
                data=CreateTokenHoldersCollectionResponse(
                    list_id=data.list_id,
                    status=TokenHoldersCollectionBatchStatus(
                        _same_combi_record.batch_status
                    ),
                ),
            )
        return json_response(
            {
                **SuccessResponse.default(),
                "data": {
                    "list_id": _same_combi_record.list_id,
                    "status": _same_combi_record.batch_status,
                },
            }
        )
    else:
        token_holder_list = TokenHoldersList(
            list_id=list_id,
            batch_status=TokenHolderBatchStatus.PENDING.value,
            block_number=block_number,
            token_address=token_address,
        )
        async_session.add(token_holder_list)
        await async_session.commit()

        if TYPE_CHECKING:
            # TODO: Migrate token_holders_list.batch_status to NOT NULL and update ORM typing.
            assert token_holder_list.batch_status is not None
            _ = GenericSuccessResponse[CreateTokenHoldersCollectionResponse](
                meta=Success200MetaModel(code=200, message="OK"),
                data=CreateTokenHoldersCollectionResponse(
                    list_id=data.list_id,
                    status=TokenHoldersCollectionBatchStatus(
                        token_holder_list.batch_status
                    ),
                ),
            )
        return json_response(
            {
                **SuccessResponse.default(),
                "data": {
                    "list_id": token_holder_list.list_id,
                    "status": token_holder_list.batch_status,
                },
            }
        )


# GET: /Token/{token_address}/Holders/Collection/{list_id}
@router.get(
    "/Token/{token_address}/Holders/Collection/{list_id}",
    summary="Token Holder At Specific BlockNumber",
    operation_id="TokenHoldersList",
    response_model=GenericSuccessResponse[TokenHoldersCollectionResponse],
    responses=get_routers_responses(DataNotExistsError, InvalidParameterError),
)
async def get_token_holders_collection(
    async_session: DBAsyncSession,
    token_address: Annotated[EthereumAddress, Path(description="Token address")],
    list_id: UUID4 = Path(
        description="Unique id to be assigned to each token holder list."
        "This must be Version4 UUID.",
        examples=["cfd83622-34dc-4efe-a68b-2cc275d3d824"],
    ),
):
    """Retrieve the status and holders of a historical collection.

    `status` is `pending`, `done`, or `failed`. Treat the holder list as complete only when the status is `done`.
    Holders are ordered by account address ascending.

    Errors:
    - 400 `InvalidParameterError` (code 88): the request is invalid or `list_id` belongs to another token.
    - 404 `DataNotExistsError` (code 30): the token is not registered with this service or the collection ID does not exist.
    """
    # 取扱トークンチェック
    # NOTE:非公開トークンも取扱対象とする
    listed_token = (
        await async_session.scalars(
            select(Listing).where(Listing.token_address == token_address).limit(1)
        )
    ).first()
    if listed_token is None:
        raise DataNotExistsError("token_address: %s" % token_address)

    # 既存レコードの存在チェック
    _same_list_id_record: Optional[TokenHoldersList] = (
        await async_session.scalars(
            select(TokenHoldersList)
            .where(TokenHoldersList.list_id == str(list_id))
            .limit(1)
        )
    ).first()

    if not _same_list_id_record:
        raise DataNotExistsError("list_id: %s" % str(list_id))
    if _same_list_id_record.token_address != token_address:
        description = "list_id: %s is not collection for token_address: %s" % (
            str(list_id),
            token_address,
        )
        raise InvalidParameterError(description=description)

    _token_holders: Sequence[TokenHolderModel] = (
        await async_session.scalars(
            select(TokenHolderModel)
            .where(TokenHolderModel.holder_list == _same_list_id_record.id)
            .order_by(asc(TokenHolderModel.account_address))
        )
    ).all()
    token_holders = [_token_holder.json() for _token_holder in _token_holders]

    if TYPE_CHECKING:
        # TODO: Migrate token_holders_list.batch_status to NOT NULL and update ORM typing.
        assert _same_list_id_record.batch_status is not None
        _ = GenericSuccessResponse[TokenHoldersCollectionResponse](
            meta=Success200MetaModel(code=200, message="OK"),
            data=TokenHoldersCollectionResponse(
                status=TokenHoldersCollectionBatchStatus(
                    _same_list_id_record.batch_status
                ),
                holders=[
                    TokenHoldersCollectionHolder(
                        account_address=token_holder.account_address,
                        hold_balance=token_holder.hold_balance
                        if token_holder.hold_balance is not None
                        else 0,
                        locked_balance=token_holder.locked_balance
                        if token_holder.locked_balance is not None
                        else 0,
                    )
                    for token_holder in _token_holders
                ],
            ),
        )
    return json_response(
        {
            **SuccessResponse.default(),
            "data": {
                "status": _same_list_id_record.batch_status,
                "holders": token_holders,
            },
        }
    )


# GET: /Token/TransferHistory
@router.get(
    "/Token/TransferHistory",
    summary="List all transfer history",
    operation_id="ListAllTransferHistory",
    response_model=GenericSuccessResponse[TransferHistoriesResponse],
    responses=get_routers_responses(DataNotExistsError, InvalidParameterError),
)
async def list_all_transfer_histories(
    async_session: DBAsyncSession,
    request_query: Annotated[ListAllTransferHistoryQuery, Query()],
):
    """List transfer history across tokens.

    `account_tag` matches either sender or recipient. Address, event, transaction, timestamp, and quantity filters can further restrict results.
    Numeric filtering requires both `value` and `value_operator`. Results are ordered by history ID ascending.
    `result_set.total` counts records after the tag restriction; `count` applies the remaining filters, before pagination.

    Errors:
    - 400 `InvalidParameterError` (code 88): the query is invalid.
    """

    # Base query
    stmt = select(*_TRANSFER_HISTORY_RESPONSE_COLUMNS).select_from(IDXTransfer)
    if request_query.account_tag is not None:
        from_address_tag = aliased(AccountTag)
        to_address_tag = aliased(AccountTag)
        stmt = stmt.outerjoin(
            from_address_tag,
            IDXTransfer.from_address == from_address_tag.account_address,
        ).outerjoin(
            to_address_tag, IDXTransfer.to_address == to_address_tag.account_address
        )
        stmt = stmt.where(
            or_(
                from_address_tag.account_tag == request_query.account_tag,
                to_address_tag.account_tag == request_query.account_tag,
            )
        )

    total = await async_session.scalar(
        stmt.with_only_columns(func.count(), maintain_column_froms=True).order_by(None)
    )

    # Filter
    if request_query.source_event is not None:
        stmt = stmt.where(IDXTransfer.source_event == request_query.source_event.value)
    if request_query.data is not None:
        stmt = stmt.where(
            cast(IDXTransfer.data, String).like("%" + request_query.data + "%")
        )
    if request_query.token_address is not None:
        stmt = stmt.where(
            IDXTransfer.token_address.like("%" + request_query.token_address + "%")
        )
    if request_query.transaction_hash is not None:
        stmt = stmt.where(
            IDXTransfer.transaction_hash == request_query.transaction_hash
        )
    if request_query.from_address is not None:
        stmt = stmt.where(IDXTransfer.from_address == request_query.from_address)
    if request_query.to_address is not None:
        stmt = stmt.where(IDXTransfer.to_address == request_query.to_address)
    if request_query.created_from is not None:
        stmt = stmt.where(IDXTransfer.created >= request_query.created_from)
    if request_query.created_to is not None:
        stmt = stmt.where(IDXTransfer.created <= request_query.created_to)
    if request_query.value is not None and request_query.value_operator is not None:
        match request_query.value_operator:
            case ValueOperator.EQUAL:
                stmt = stmt.where(IDXTransfer.value == request_query.value)
            case ValueOperator.GTE:
                stmt = stmt.where(IDXTransfer.value >= request_query.value)
            case ValueOperator.LTE:
                stmt = stmt.where(IDXTransfer.value <= request_query.value)

    count = await async_session.scalar(
        stmt.with_only_columns(func.count(), maintain_column_froms=True).order_by(None)
    )

    # Sort
    stmt = stmt.order_by(IDXTransfer.id)

    # Pagination
    if request_query.offset is not None:
        stmt = stmt.offset(request_query.offset)
    if request_query.limit is not None:
        stmt = stmt.limit(request_query.limit)

    transfer_history = (await async_session.execute(stmt)).tuples().all()

    resp_data = [_serialize_transfer_history(*row) for row in transfer_history]
    data = {
        "result_set": {
            "count": count,
            "offset": request_query.offset,
            "limit": request_query.limit,
            "total": total,
        },
        "transfer_history": resp_data,
    }

    if TYPE_CHECKING:
        type_checked_transfer_history: list[
            TransferHistorySchema | TransferWithMessageSchema
        ] = []
        for (
            transaction_hash,
            token_address_value,
            from_address_value,
            to_address_value,
            value,
            source_event_value,
            data_value,
            message_value,
            created_value,
        ) in transfer_history:
            source_event = TransferSourceEvent(source_event_value)
            # TODO: Migrate transfer.transaction_hash/token_address/from_address/to_address/value/created to NOT NULL and update ORM typing.
            assert transaction_hash is not None
            assert token_address_value is not None
            assert from_address_value is not None
            assert to_address_value is not None
            assert value is not None
            # TODO: Once (source_event, message) constraints are enforced in DB schema and ORM typing, remove this runtime guard.
            match message_value:
                case "garnishment" | "inheritance" | "force_unlock" | "ibet_wst_bridge":
                    message = message_value
                case _:
                    message = None
            if (
                source_event == TransferSourceEvent.Transfer
                or source_event == TransferSourceEvent.Reallocation
            ):
                type_checked_transfer_history.append(
                    TransferHistorySchema(
                        transaction_hash=transaction_hash,
                        token_address=token_address_value,
                        from_address=from_address_value,
                        to_address=to_address_value,
                        value=value,
                        message=message,
                        created=IDXTransfer.format_timestamp(created_value),
                        source_event=source_event,
                        data=None,
                    )
                )
            else:
                transfer_data: TransferDataMessageSchema | dict[str, str]
                # TODO: Once transfer.data JSON constraints are enforced in DB schema and ORM typing, remove this runtime guard.
                if data_value is not None:
                    message_in_data = data_value.get("message")
                    match message_in_data:
                        case "garnishment":
                            transfer_data = TransferDataMessageSchema(
                                message="garnishment"
                            )
                        case "inheritance":
                            transfer_data = TransferDataMessageSchema(
                                message="inheritance"
                            )
                        case "force_unlock":
                            transfer_data = TransferDataMessageSchema(
                                message="force_unlock"
                            )
                        case "ibet_wst_bridge":
                            transfer_data = TransferDataMessageSchema(
                                message="ibet_wst_bridge"
                            )
                        case _:
                            transfer_data = {}
                else:
                    transfer_data = {}
                type_checked_transfer_history.append(
                    TransferWithMessageSchema(
                        transaction_hash=transaction_hash,
                        token_address=token_address_value,
                        from_address=from_address_value,
                        to_address=to_address_value,
                        value=value,
                        message=message,
                        created=IDXTransfer.format_timestamp(created_value),
                        source_event=source_event,
                        data=transfer_data,
                    )
                )
        _ = GenericSuccessResponse[TransferHistoriesResponse](
            meta=Success200MetaModel(code=200, message="OK"),
            data=TransferHistoriesResponse(
                result_set=ResultSet(
                    count=count,
                    offset=request_query.offset,
                    limit=request_query.limit,
                    total=total,
                ),
                transfer_history=type_checked_transfer_history,
            ),
        )
    return json_response({**SuccessResponse.default(), "data": data})


# GET: /Token/{token_address}/TransferHistory
@router.get(
    "/Token/{token_address}/TransferHistory",
    summary="List token transfer history",
    operation_id="ListTokenTransferHistory",
    response_model=GenericSuccessResponse[TransferHistoriesResponse],
    responses=get_routers_responses(DataNotExistsError, InvalidParameterError),
)
async def list_token_transfer_histories(
    async_session: DBAsyncSession,
    token_address: Annotated[EthereumAddress, Path(description="Token address")],
    request_query: Annotated[ListTokenTransferHistoryQuery, Query()],
):
    """List transfer history for a token registered with this service, including private listings.

    `account_tag` matches either sender or recipient. Numeric filtering requires both `value` and `value_operator`.
    Results are ordered by history ID ascending.
    `result_set.total` counts token records after the tag restriction; `count` applies the remaining filters, before pagination.

    Errors:
    - 400 `InvalidParameterError` (code 88): the request is invalid.
    - 404 `DataNotExistsError` (code 30): the token is not registered with this service.
    """
    # Check if it is a valid token
    listed_token = (
        await async_session.scalars(
            select(Listing).where(Listing.token_address == token_address).limit(1)
        )
    ).first()
    if listed_token is None:
        raise DataNotExistsError("token_address: %s" % token_address)

    # Base query
    stmt = (
        select(*_TRANSFER_HISTORY_RESPONSE_COLUMNS)
        .select_from(IDXTransfer)
        .where(IDXTransfer.token_address == token_address)
    )

    # Filter
    if request_query.account_tag is not None:
        from_address_tag = aliased(AccountTag)
        to_address_tag = aliased(AccountTag)
        stmt = stmt.outerjoin(
            from_address_tag,
            IDXTransfer.from_address == from_address_tag.account_address,
        ).outerjoin(
            to_address_tag, IDXTransfer.to_address == to_address_tag.account_address
        )
        stmt = stmt.where(
            or_(
                from_address_tag.account_tag == request_query.account_tag,
                to_address_tag.account_tag == request_query.account_tag,
            )
        )

    total = await async_session.scalar(
        stmt.with_only_columns(func.count(), maintain_column_froms=True).order_by(None)
    )

    if request_query.source_event is not None:
        stmt = stmt.where(IDXTransfer.source_event == request_query.source_event.value)
    if request_query.data is not None:
        stmt = stmt.where(
            cast(IDXTransfer.data, String).like("%" + request_query.data + "%")
        )
    if request_query.transaction_hash is not None:
        stmt = stmt.where(
            IDXTransfer.transaction_hash == request_query.transaction_hash
        )
    if request_query.from_address is not None:
        stmt = stmt.where(IDXTransfer.from_address == request_query.from_address)
    if request_query.to_address is not None:
        stmt = stmt.where(IDXTransfer.to_address == request_query.to_address)
    if request_query.created_from is not None:
        stmt = stmt.where(IDXTransfer.created >= request_query.created_from)
    if request_query.created_to is not None:
        stmt = stmt.where(IDXTransfer.created <= request_query.created_to)
    if request_query.value is not None and request_query.value_operator is not None:
        match request_query.value_operator:
            case ValueOperator.EQUAL:
                stmt = stmt.where(IDXTransfer.value == request_query.value)
            case ValueOperator.GTE:
                stmt = stmt.where(IDXTransfer.value >= request_query.value)
            case ValueOperator.LTE:
                stmt = stmt.where(IDXTransfer.value <= request_query.value)

    count = await async_session.scalar(
        stmt.with_only_columns(func.count(), maintain_column_froms=True).order_by(None)
    )

    # Sort
    stmt = stmt.order_by(IDXTransfer.id)

    # Pagination
    if request_query.offset is not None:
        stmt = stmt.offset(request_query.offset)
    if request_query.limit is not None:
        stmt = stmt.limit(request_query.limit)

    transfer_history = (await async_session.execute(stmt)).tuples().all()

    resp_data = [_serialize_transfer_history(*row) for row in transfer_history]
    data = {
        "result_set": {
            "count": count,
            "offset": request_query.offset,
            "limit": request_query.limit,
            "total": total,
        },
        "transfer_history": resp_data,
    }

    if TYPE_CHECKING:
        type_checked_transfer_history: list[
            TransferHistorySchema | TransferWithMessageSchema
        ] = []
        for (
            transaction_hash,
            token_address_value,
            from_address_value,
            to_address_value,
            value,
            source_event_value,
            data_value,
            message_value,
            created_value,
        ) in transfer_history:
            source_event = TransferSourceEvent(source_event_value)
            # TODO: Migrate transfer.transaction_hash/token_address/from_address/
            # to_address/value to NOT NULL and update ORM typing.
            assert transaction_hash is not None
            assert token_address_value is not None
            assert from_address_value is not None
            assert to_address_value is not None
            assert value is not None
            created = IDXTransfer.format_timestamp(created_value)
            # TODO: Once (source_event, message) constraints are enforced in DB schema and ORM typing, remove this runtime guard.
            match message_value:
                case "garnishment" | "inheritance" | "force_unlock" | "ibet_wst_bridge":
                    message = message_value
                case _:
                    message = None
            # Explicit comparisons narrow both enum members in the response union.
            if (
                source_event == TransferSourceEvent.Transfer
                or source_event == TransferSourceEvent.Reallocation
            ):
                type_checked_transfer_history.append(
                    TransferHistorySchema(
                        transaction_hash=transaction_hash,
                        token_address=token_address_value,
                        from_address=from_address_value,
                        to_address=to_address_value,
                        value=value,
                        message=message,
                        created=created,
                        source_event=source_event,
                        data=None,
                    )
                )
            else:
                transfer_data: TransferDataMessageSchema | dict[str, str]
                # TODO: Once transfer.data JSON constraints are enforced in DB schema and ORM typing, remove this runtime guard.
                if data_value is not None:
                    message_in_data = data_value.get("message")
                    match message_in_data:
                        case "garnishment":
                            transfer_data = TransferDataMessageSchema(
                                message="garnishment"
                            )
                        case "inheritance":
                            transfer_data = TransferDataMessageSchema(
                                message="inheritance"
                            )
                        case "force_unlock":
                            transfer_data = TransferDataMessageSchema(
                                message="force_unlock"
                            )
                        case "ibet_wst_bridge":
                            transfer_data = TransferDataMessageSchema(
                                message="ibet_wst_bridge"
                            )
                        case _:
                            transfer_data = {
                                key: str(value) for key, value in data_value.items()
                            }
                else:
                    transfer_data = {}
                type_checked_transfer_history.append(
                    TransferWithMessageSchema(
                        transaction_hash=transaction_hash,
                        token_address=token_address_value,
                        from_address=from_address_value,
                        to_address=to_address_value,
                        value=value,
                        message=message,
                        created=created,
                        source_event=source_event,
                        data=transfer_data,
                    )
                )
        _ = GenericSuccessResponse[TransferHistoriesResponse](
            meta=Success200MetaModel(code=200, message="OK"),
            data=TransferHistoriesResponse(
                result_set=ResultSet(
                    count=count,
                    offset=request_query.offset,
                    limit=request_query.limit,
                    total=total,
                ),
                transfer_history=type_checked_transfer_history,
            ),
        )
    return json_response({**SuccessResponse.default(), "data": data})


# POST: /Token/{token_address}/TransferHistory/Search
@router.post(
    "/Token/{token_address}/TransferHistory/Search",
    summary="Search Token Transfer History",
    operation_id="SearchTokenTransferHistory",
    response_model=GenericSuccessResponse[TransferHistoriesResponse],
    responses=get_routers_responses(DataNotExistsError, InvalidParameterError),
)
async def search_transfer_histories(
    async_session: DBAsyncSession,
    data: SearchTransferHistoryRequest,
    token_address: Annotated[EthereumAddress, Path(description="Token address")],
):
    """Search transfer history for a token registered with this service using a request body.

    Private listings are also eligible. A nonempty `account_address_list` matches either sender or recipient.
    Numeric filtering requires both `value` and `value_operator`; datetime bounds are inclusive.
    Address-list sort modes use the supplied address order, falling back to history ID when the list is empty.
    `result_set.total` counts token records after the account-list restriction; `count` applies the remaining filters, before pagination.

    Errors:
    - 400 `InvalidParameterError` (code 88): the request is invalid.
    - 404 `DataNotExistsError` (code 30): the token is not registered with this service.
    """
    # 取扱トークンチェック
    listed_token = (
        await async_session.scalars(
            select(Listing).where(Listing.token_address == token_address).limit(1)
        )
    ).first()
    if listed_token is None:
        raise DataNotExistsError("token_address: %s" % token_address)

    # 移転履歴取得
    stmt = (
        select(*_TRANSFER_HISTORY_RESPONSE_COLUMNS)
        .select_from(IDXTransfer)
        .where(IDXTransfer.token_address == token_address)
    )
    if len(data.account_address_list) > 0:
        stmt = stmt.where(
            or_(
                IDXTransfer.from_address.in_(data.account_address_list),
                IDXTransfer.to_address.in_(data.account_address_list),
            )
        )
    total = await async_session.scalar(
        stmt.with_only_columns(func.count(), maintain_column_froms=True).order_by(None)
    )

    if data.source_event is not None:
        stmt = stmt.where(IDXTransfer.source_event == data.source_event.value)
    if data.data is not None:
        stmt = stmt.where(cast(IDXTransfer.data, String).like("%" + data.data + "%"))
    if data.transaction_hash is not None:
        stmt = stmt.where(IDXTransfer.transaction_hash == data.transaction_hash)
    if data.from_address is not None:
        stmt = stmt.where(IDXTransfer.from_address == data.from_address)
    if data.to_address is not None:
        stmt = stmt.where(IDXTransfer.to_address == data.to_address)
    if data.created_from is not None:
        stmt = stmt.where(
            IDXTransfer.created >= data.created_from.astimezone(timezone.utc)
        )
    if data.created_to is not None:
        stmt = stmt.where(
            IDXTransfer.created <= data.created_to.astimezone(timezone.utc)
        )
    if data.value is not None and data.value_operator is not None:
        match data.value_operator:
            case ValueOperator.EQUAL:
                stmt = stmt.where(IDXTransfer.value == data.value)
            case ValueOperator.GTE:
                stmt = stmt.where(IDXTransfer.value >= data.value)
            case ValueOperator.LTE:
                stmt = stmt.where(IDXTransfer.value <= data.value)

    count = await async_session.scalar(
        stmt.with_only_columns(func.count(), maintain_column_froms=True).order_by(None)
    )

    sort_item = data.sort_item
    sort_order = data.sort_order

    def _order(order: SortOrder):
        return asc if order == SortOrder.ASC else desc

    if (
        sort_item == SearchTransferHistorySortItem.from_account_address_list
        and len(data.account_address_list) > 0
    ):
        stmt = stmt.order_by(
            _order(sort_order)(
                case(
                    {
                        account_address: i
                        for i, account_address in enumerate(data.account_address_list)
                    },
                    value=IDXTransfer.from_address,
                )
            )
        )
    elif (
        sort_item == SearchTransferHistorySortItem.to_account_address_list
        and len(data.account_address_list) > 0
    ):
        stmt = stmt.order_by(
            _order(sort_order)(
                case(
                    {
                        account_address: i
                        for i, account_address in enumerate(data.account_address_list)
                    },
                    value=IDXTransfer.to_address,
                )
            )
        )
    else:
        if sort_item in (
            SearchTransferHistorySortItem.from_account_address_list,
            SearchTransferHistorySortItem.to_account_address_list,
        ):
            sort_item = SearchTransferHistorySortItem.id
        sort_attr = getattr(IDXTransfer, sort_item.value)
        stmt = stmt.order_by(_order(sort_order)(sort_attr))

    # NOTE: Set secondary sort for consistent results
    if sort_item != SearchTransferHistorySortItem.id:
        stmt = stmt.order_by(IDXTransfer.id)

    if data.offset is not None:
        stmt = stmt.offset(data.offset)
    if data.limit is not None:
        stmt = stmt.limit(data.limit)
    transfer_history = (await async_session.execute(stmt)).tuples().all()

    resp_data = [_serialize_transfer_history(*row) for row in transfer_history]
    resp_body = {
        "result_set": {
            "count": count,
            "offset": data.offset,
            "limit": data.limit,
            "total": total,
        },
        "transfer_history": resp_data,
    }

    if TYPE_CHECKING:
        type_checked_transfer_history: list[
            TransferHistorySchema | TransferWithMessageSchema
        ] = []
        for (
            transaction_hash,
            token_address_value,
            from_address_value,
            to_address_value,
            value,
            source_event_value,
            data_value,
            message_value,
            created_value,
        ) in transfer_history:
            source_event = TransferSourceEvent(source_event_value)
            # TODO: Migrate transfer.transaction_hash/token_address/from_address/
            # to_address/value to NOT NULL and update ORM typing.
            assert transaction_hash is not None
            assert token_address_value is not None
            assert from_address_value is not None
            assert to_address_value is not None
            assert value is not None
            created = IDXTransfer.format_timestamp(created_value)
            # TODO: Once (source_event, message) constraints are enforced in DB schema and ORM typing, remove this runtime guard.
            match message_value:
                case "garnishment" | "inheritance" | "force_unlock" | "ibet_wst_bridge":
                    message = message_value
                case _:
                    message = None
            # Explicit comparisons narrow both enum members in the response union.
            if (
                source_event == TransferSourceEvent.Transfer
                or source_event == TransferSourceEvent.Reallocation
            ):
                type_checked_transfer_history.append(
                    TransferHistorySchema(
                        transaction_hash=transaction_hash,
                        token_address=token_address_value,
                        from_address=from_address_value,
                        to_address=to_address_value,
                        value=value,
                        message=message,
                        created=created,
                        source_event=source_event,
                        data=None,
                    )
                )
            else:
                transfer_data: TransferDataMessageSchema | dict[str, str]
                # TODO: Once transfer.data JSON constraints are enforced in DB schema and ORM typing, remove this runtime guard.
                if data_value is not None:
                    message_in_data = data_value.get("message")
                    match message_in_data:
                        case "garnishment":
                            transfer_data = TransferDataMessageSchema(
                                message="garnishment"
                            )
                        case "inheritance":
                            transfer_data = TransferDataMessageSchema(
                                message="inheritance"
                            )
                        case "force_unlock":
                            transfer_data = TransferDataMessageSchema(
                                message="force_unlock"
                            )
                        case "ibet_wst_bridge":
                            transfer_data = TransferDataMessageSchema(
                                message="ibet_wst_bridge"
                            )
                        case _:
                            transfer_data = {
                                key: str(value) for key, value in data_value.items()
                            }
                else:
                    transfer_data = {}
                type_checked_transfer_history.append(
                    TransferWithMessageSchema(
                        transaction_hash=transaction_hash,
                        token_address=token_address_value,
                        from_address=from_address_value,
                        to_address=to_address_value,
                        value=value,
                        message=message,
                        created=created,
                        source_event=source_event,
                        data=transfer_data,
                    )
                )
        _ = GenericSuccessResponse[TransferHistoriesResponse](
            meta=Success200MetaModel(code=200, message="OK"),
            data=TransferHistoriesResponse(
                result_set=ResultSet(
                    count=count,
                    offset=data.offset,
                    limit=data.limit,
                    total=total,
                ),
                transfer_history=type_checked_transfer_history,
            ),
        )
    return json_response({**SuccessResponse.default(), "data": resp_body})


# GET: /Token/{token_address}/TransferApprovalHistory
@router.get(
    "/Token/{token_address}/TransferApprovalHistory",
    summary="Token Transfer Approval History",
    operation_id="ListTokenTransferApprovalHistory",
    response_model=GenericSuccessResponse[TransferApprovalHistoriesResponse],
    responses=get_routers_responses(DataNotExistsError, InvalidParameterError),
)
async def list_all_transfer_approval_histories(
    async_session: DBAsyncSession,
    token_address: Annotated[EthereumAddress, Path(description="Token address")],
    request_query: Annotated[ListAllTransferApprovalHistoryQuery, Query()],
):
    """List transfer-approval history for a token registered with this service, including private listings.

    `account_tag` matches either sender or recipient; `from_address` and `to_address` use partial matching.
    Numeric filtering requires both `value` and `value_operator`. Results are ordered by exchange address and application ID ascending.
    `result_set.total` counts token records after the tag restriction; `count` applies the remaining filters, before pagination.

    Errors:
    - 400 `InvalidParameterError` (code 88): the request is invalid.
    - 404 `DataNotExistsError` (code 30): the token is not registered with this service.
    """
    # Check if it is a valid token
    _listed_token = (
        await async_session.scalars(
            select(Listing).where(Listing.token_address == token_address).limit(1)
        )
    ).first()
    if _listed_token is None:
        raise DataNotExistsError(f"token_address: {token_address}")

    # Retrieve Transfer Approval Histories
    stmt = (
        select(IDXTransferApproval)
        .where(IDXTransferApproval.token_address == token_address)
        .order_by(
            IDXTransferApproval.exchange_address, IDXTransferApproval.application_id
        )
    )
    if request_query.account_tag is not None:
        from_address_tag = aliased(AccountTag)
        to_address_tag = aliased(AccountTag)
        stmt = stmt.outerjoin(
            from_address_tag,
            IDXTransferApproval.from_address == from_address_tag.account_address,
        ).outerjoin(
            to_address_tag,
            IDXTransferApproval.to_address == to_address_tag.account_address,
        )
        stmt = stmt.where(
            or_(
                from_address_tag.account_tag == request_query.account_tag,
                to_address_tag.account_tag == request_query.account_tag,
            )
        )
    total = await async_session.scalar(
        stmt.with_only_columns(func.count()).order_by(None)
    )

    if request_query.from_address is not None:
        stmt = stmt.where(
            IDXTransferApproval.from_address.like(
                "%" + request_query.from_address + "%"
            )
        )
    if request_query.to_address is not None:
        stmt = stmt.where(
            IDXTransferApproval.to_address.like("%" + request_query.to_address + "%")
        )
    if request_query.value is not None and request_query.value_operator is not None:
        match request_query.value_operator:
            case ValueOperator.EQUAL:
                stmt = stmt.where(IDXTransferApproval.value == request_query.value)
            case ValueOperator.GTE:
                stmt = stmt.where(IDXTransferApproval.value >= request_query.value)
            case ValueOperator.LTE:
                stmt = stmt.where(IDXTransferApproval.value <= request_query.value)

    count = await async_session.scalar(
        stmt.with_only_columns(func.count()).order_by(None)
    )

    # Pagination
    if request_query.offset is not None:
        stmt = stmt.offset(request_query.offset)
    if request_query.limit is not None:
        stmt = stmt.limit(request_query.limit)
    transfer_approval_history: Sequence[IDXTransferApproval] = (
        await async_session.scalars(stmt)
    ).all()

    # TODO: Build transfer_approval_history responses without relying on
    # empty-string datetime sentinels.
    resp_data = [
        transfer_approval_event.json()
        for transfer_approval_event in transfer_approval_history
    ]
    data = {
        "result_set": {
            "count": count,
            "offset": request_query.offset,
            "limit": request_query.limit,
            "total": total,
        },
        "transfer_approval_history": resp_data,
    }

    if TYPE_CHECKING:
        type_checked_transfer_approval_history: list[TransferApprovalHistorySchema] = []
        for transfer_approval_event in transfer_approval_history:
            token_address_value = transfer_approval_event.token_address
            application_id = transfer_approval_event.application_id
            from_address_value = transfer_approval_event.from_address
            to_address_value = transfer_approval_event.to_address
            value = transfer_approval_event.value
            application_datetime_value = transfer_approval_event.application_datetime
            application_blocktimestamp_value = (
                transfer_approval_event.application_blocktimestamp
            )
            approval_datetime_value = transfer_approval_event.approval_datetime
            approval_blocktimestamp_value = (
                transfer_approval_event.approval_blocktimestamp
            )
            # TODO: Migrate transfer_approval.token_address/application_id/from_address/
            # to_address/value/application_datetime/application_blocktimestamp to NOT NULL and update ORM typing.
            assert token_address_value is not None
            assert application_id is not None
            assert from_address_value is not None
            assert to_address_value is not None
            assert value is not None
            assert application_datetime_value is not None
            assert application_blocktimestamp_value is not None
            application_datetime = IDXTransferApproval.format_datetime(
                application_datetime_value
            )
            application_blocktimestamp = IDXTransferApproval.format_datetime(
                application_blocktimestamp_value
            )
            approval_datetime = IDXTransferApproval.format_datetime(
                approval_datetime_value
            )
            approval_blocktimestamp = IDXTransferApproval.format_datetime(
                approval_blocktimestamp_value
            )
            type_checked_transfer_approval_history.append(
                TransferApprovalHistorySchema(
                    token_address=token_address_value,
                    exchange_address=transfer_approval_event.exchange_address,
                    application_id=application_id,
                    from_address=from_address_value,
                    to_address=to_address_value,
                    value=value,
                    application_datetime=application_datetime,
                    application_blocktimestamp=application_blocktimestamp,
                    approval_datetime=approval_datetime,
                    approval_blocktimestamp=approval_blocktimestamp,
                    cancelled=transfer_approval_event.cancelled,
                    transfer_approved=transfer_approval_event.transfer_approved,
                )
            )
        _ = GenericSuccessResponse[TransferApprovalHistoriesResponse](
            meta=Success200MetaModel(code=200, message="OK"),
            data=TransferApprovalHistoriesResponse(
                result_set=ResultSet(
                    count=count,
                    offset=request_query.offset,
                    limit=request_query.limit,
                    total=total,
                ),
                transfer_approval_history=type_checked_transfer_approval_history,
            ),
        )
    return json_response({**SuccessResponse.default(), "data": data})


# POST: /Token/{token_address}/TransferApprovalHistory/Search
@router.post(
    "/Token/{token_address}/TransferApprovalHistory/Search",
    summary="Search Token Transfer Approval History",
    operation_id="SearchTokenTransferApprovalHistory",
    response_model=GenericSuccessResponse[TransferApprovalHistoriesResponse],
    responses=get_routers_responses(DataNotExistsError, InvalidParameterError),
)
async def search_transfer_approval_histories(
    async_session: DBAsyncSession,
    data: SearchTransferApprovalHistoryRequest,
    token_address: Annotated[EthereumAddress, Path(description="Token address")],
):
    """Search transfer-approval history for a token registered with this service using a request body.

    Private listings are also eligible. A nonempty `account_address_list` matches either sender or recipient.
    Application and approval datetime bounds are inclusive; equivalent timestamps with different UTC offsets select the same time range. Numeric filtering requires both `value` and `value_operator`.
    `result_set.total` counts token records after the account-list restriction; `count` applies the remaining filters, before pagination.
    Results are primarily ordered by exchange address and application ID ascending; `sort_item` and `sort_order` apply only within ties.

    Errors:
    - 400 `InvalidParameterError` (code 88): the request is invalid.
    - 404 `DataNotExistsError` (code 30): the token is not registered with this service.
    """
    # Check that it is a listed token
    _listed_token = (
        await async_session.scalars(
            select(Listing).where(Listing.token_address == token_address).limit(1)
        )
    ).first()
    if _listed_token is None:
        raise DataNotExistsError(f"token_address: {token_address}")

    # Get transfer approval data
    stmt = (
        select(IDXTransferApproval)
        .where(IDXTransferApproval.token_address == token_address)
        .order_by(
            IDXTransferApproval.exchange_address, IDXTransferApproval.application_id
        )
    )
    if len(data.account_address_list) > 0:
        stmt = stmt.where(
            or_(
                IDXTransferApproval.from_address.in_(data.account_address_list),
                IDXTransferApproval.to_address.in_(data.account_address_list),
            )
        )
    total = await async_session.scalar(
        stmt.with_only_columns(func.count()).order_by(None)
    )

    if data.application_datetime_from is not None:
        stmt = stmt.where(
            IDXTransferApproval.application_datetime
            >= data.application_datetime_from.astimezone(timezone.utc)
        )
    if data.application_datetime_to is not None:
        stmt = stmt.where(
            IDXTransferApproval.application_datetime
            <= data.application_datetime_to.astimezone(timezone.utc)
        )
    if data.application_blocktimestamp_from is not None:
        stmt = stmt.where(
            IDXTransferApproval.application_blocktimestamp
            >= data.application_blocktimestamp_from.astimezone(timezone.utc)
        )
    if data.application_blocktimestamp_to is not None:
        stmt = stmt.where(
            IDXTransferApproval.application_blocktimestamp
            <= data.application_blocktimestamp_to.astimezone(timezone.utc)
        )
    if data.approval_datetime_from is not None:
        stmt = stmt.where(
            IDXTransferApproval.approval_datetime
            >= data.approval_datetime_from.astimezone(timezone.utc)
        )
    if data.approval_datetime_to is not None:
        stmt = stmt.where(
            IDXTransferApproval.approval_datetime
            <= data.approval_datetime_to.astimezone(timezone.utc)
        )
    if data.approval_blocktimestamp_from is not None:
        stmt = stmt.where(
            IDXTransferApproval.approval_blocktimestamp
            >= data.approval_blocktimestamp_from.astimezone(timezone.utc)
        )
    if data.approval_blocktimestamp_to is not None:
        stmt = stmt.where(
            IDXTransferApproval.approval_blocktimestamp
            <= data.approval_blocktimestamp_to.astimezone(timezone.utc)
        )
    if data.from_address is not None:
        stmt = stmt.where(
            IDXTransferApproval.from_address.like("%" + data.from_address + "%")
        )
    if data.to_address is not None:
        stmt = stmt.where(
            IDXTransferApproval.to_address.like("%" + data.to_address + "%")
        )
    if data.value is not None and data.value_operator is not None:
        match data.value_operator:
            case ValueOperator.EQUAL:
                stmt = stmt.where(IDXTransferApproval.value == data.value)
            case ValueOperator.GTE:
                stmt = stmt.where(IDXTransferApproval.value >= data.value)
            case ValueOperator.LTE:
                stmt = stmt.where(IDXTransferApproval.value <= data.value)

    count = await async_session.scalar(
        stmt.with_only_columns(func.count()).order_by(None)
    )

    sort_item = data.sort_item
    sort_order = data.sort_order

    def _order(order: SortOrder):
        return asc if order == SortOrder.ASC else desc

    if (
        sort_item == SearchTransferApprovalHistorySortItem.from_account_address_list
        and len(data.account_address_list) > 0
    ):
        stmt = stmt.order_by(
            _order(sort_order)(
                case(
                    {
                        account_address: i
                        for i, account_address in enumerate(data.account_address_list)
                    },
                    value=IDXTransferApproval.from_address,
                )
            )
        )
    elif (
        sort_item == SearchTransferApprovalHistorySortItem.to_account_address_list
        and len(data.account_address_list) > 0
    ):
        stmt = stmt.order_by(
            _order(sort_order)(
                case(
                    {
                        account_address: i
                        for i, account_address in enumerate(data.account_address_list)
                    },
                    value=IDXTransferApproval.to_address,
                )
            )
        )
    else:
        if sort_item in (
            SearchTransferApprovalHistorySortItem.from_account_address_list,
            SearchTransferApprovalHistorySortItem.to_account_address_list,
        ):
            sort_item = SearchTransferApprovalHistorySortItem.application_id
        sort_attr = getattr(IDXTransferApproval, sort_item.value)
        stmt = stmt.order_by(_order(sort_order)(sort_attr))

    # NOTE: Set secondary sort for consistent results
    if sort_item != SearchTransferApprovalHistorySortItem.application_id:
        stmt = stmt.order_by(IDXTransferApproval.application_id)

    # パラメータを設定
    if data.offset is not None:
        stmt = stmt.offset(data.offset)
    if data.limit is not None:
        stmt = stmt.limit(data.limit)
    transfer_approval_history: Sequence[IDXTransferApproval] = (
        await async_session.scalars(stmt)
    ).all()

    # TODO: Build transfer_approval_history responses without relying on
    # empty-string datetime sentinels.
    resp_data = [
        transfer_approval_event.json()
        for transfer_approval_event in transfer_approval_history
    ]
    resp_body = {
        "result_set": {
            "count": count,
            "offset": data.offset,
            "limit": data.limit,
            "total": total,
        },
        "transfer_approval_history": resp_data,
    }

    if TYPE_CHECKING:
        type_checked_transfer_approval_history: list[TransferApprovalHistorySchema] = []
        for transfer_approval_event in transfer_approval_history:
            token_address_value = transfer_approval_event.token_address
            application_id = transfer_approval_event.application_id
            from_address_value = transfer_approval_event.from_address
            to_address_value = transfer_approval_event.to_address
            value = transfer_approval_event.value
            application_datetime_value = transfer_approval_event.application_datetime
            application_blocktimestamp_value = (
                transfer_approval_event.application_blocktimestamp
            )
            approval_datetime_value = transfer_approval_event.approval_datetime
            approval_blocktimestamp_value = (
                transfer_approval_event.approval_blocktimestamp
            )
            # TODO: Migrate transfer_approval.token_address/application_id/from_address/
            # to_address/value/application_datetime/application_blocktimestamp to NOT NULL and update ORM typing.
            assert token_address_value is not None
            assert application_id is not None
            assert from_address_value is not None
            assert to_address_value is not None
            assert value is not None
            assert application_datetime_value is not None
            assert application_blocktimestamp_value is not None
            application_datetime = IDXTransferApproval.format_datetime(
                application_datetime_value
            )
            application_blocktimestamp = IDXTransferApproval.format_datetime(
                application_blocktimestamp_value
            )
            approval_datetime = IDXTransferApproval.format_datetime(
                approval_datetime_value
            )
            approval_blocktimestamp = IDXTransferApproval.format_datetime(
                approval_blocktimestamp_value
            )
            type_checked_transfer_approval_history.append(
                TransferApprovalHistorySchema(
                    token_address=token_address_value,
                    exchange_address=transfer_approval_event.exchange_address,
                    application_id=application_id,
                    from_address=from_address_value,
                    to_address=to_address_value,
                    value=value,
                    application_datetime=application_datetime,
                    application_blocktimestamp=application_blocktimestamp,
                    approval_datetime=approval_datetime,
                    approval_blocktimestamp=approval_blocktimestamp,
                    cancelled=transfer_approval_event.cancelled,
                    transfer_approved=transfer_approval_event.transfer_approved,
                )
            )
        _ = GenericSuccessResponse[TransferApprovalHistoriesResponse](
            meta=Success200MetaModel(code=200, message="OK"),
            data=TransferApprovalHistoriesResponse(
                result_set=ResultSet(
                    count=count,
                    offset=data.offset,
                    limit=data.limit,
                    total=total,
                ),
                transfer_approval_history=type_checked_transfer_approval_history,
            ),
        )
    return json_response({**SuccessResponse.default(), "data": resp_body})
