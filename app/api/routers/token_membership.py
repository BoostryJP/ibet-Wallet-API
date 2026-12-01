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

from typing import TYPE_CHECKING, Annotated, Optional, Sequence

from fastapi import APIRouter, Path, Query, Request
from sqlalchemy import desc, func, select

from app import config, log
from app.contracts import AsyncContract
from app.database import DBAsyncSession
from app.errors import (
    DataNotExistsError,
    InvalidParameterError,
    NotSupportedError,
    ServiceUnavailable,
)
from app.model.blockchain import MembershipToken as MembershipTokenBlockchain
from app.model.db import IDXMembershipToken, Listing
from app.model.schema import (
    ListAllMembershipTokenAddressesResponse,
    ListAllMembershipTokensQuery,
    ListAllMembershipTokensResponse,
    MembershipTokensQuery,
    MembershipTokensSortItem,
    RetrieveMembershipTokenResponse,
)
from app.model.schema.base import (
    GenericSuccessResponse,
    MembershipToken as MembershipTokenSchema,
    ResultSet,
    SortOrder,
    Success200MetaModel,
    SuccessResponse,
    TokenType,
)
from app.model.type import EthereumAddress
from app.utils.docs_utils import get_routers_responses
from app.utils.fastapi_utils import json_response

LOG = log.get_logger()

router = APIRouter(prefix="/Token/Membership", tags=["token_info"])


# GET: /Token/Membership
@router.get(
    "",
    summary="Token detail list of Membership tokens",
    operation_id="MembershipTokens",
    response_model=GenericSuccessResponse[ListAllMembershipTokensResponse],
    responses=get_routers_responses(NotSupportedError, InvalidParameterError),
)
async def list_all_membership_tokens(
    async_session: DBAsyncSession,
    req: Request,
    request_query: Annotated[ListAllMembershipTokensQuery, Query()],
):
    """List membership token details for public tokens registered with this service.

    Filters and sorting are applied before `offset` and `limit`. No matches produces an empty list.
    `result_set.count` is the number of matches before pagination; `total` is the number before attribute filters (after any `address_list` restriction).

    Errors:
    - 400 `InvalidParameterError` (code 88): the query is invalid.
    - 404 `NotSupportedError` (code 10): membership token support is disabled for this service.
    """
    if config.MEMBERSHIP_TOKEN_ENABLED is False:
        raise NotSupportedError(method="GET", url=req.url.path)

    owner_address: Optional[str] = request_query.owner_address
    name: Optional[str] = request_query.name
    symbol: Optional[str] = request_query.symbol
    company_name: Optional[str] = request_query.company_name
    tradable_exchange: Optional[str] = request_query.tradable_exchange
    status: Optional[bool] = request_query.status
    transferable: Optional[bool] = request_query.transferable
    initial_offering_status: Optional[bool] = request_query.initial_offering_status

    sort_item = request_query.sort_item
    sort_order = request_query.sort_order  # default: asc
    offset = request_query.offset
    limit = request_query.limit

    # 取扱トークンリストを取得
    # 公開属性によるフィルタリングを行うためJOIN
    stmt = (
        select(IDXMembershipToken)
        .join(Listing, Listing.token_address == IDXMembershipToken.token_address)
        .where(Listing.is_public == True)
    )
    if len(request_query.address_list):
        stmt = stmt.where(
            IDXMembershipToken.token_address.in_(request_query.address_list)
        )
    total = await async_session.scalar(
        stmt.with_only_columns(func.count()).order_by(None)
    )

    # Search Filter
    if owner_address is not None:
        stmt = stmt.where(IDXMembershipToken.owner_address == owner_address)
    if name is not None:
        stmt = stmt.where(IDXMembershipToken.name.contains(name))
    if symbol is not None:
        stmt = stmt.where(IDXMembershipToken.symbol.contains(symbol))
    if company_name is not None:
        stmt = stmt.where(IDXMembershipToken.company_name.contains(company_name))
    if tradable_exchange is not None:
        stmt = stmt.where(IDXMembershipToken.tradable_exchange == tradable_exchange)
    if status is not None:
        stmt = stmt.where(IDXMembershipToken.status == status)
    if transferable is not None:
        stmt = stmt.where(IDXMembershipToken.transferable == transferable)
    if initial_offering_status is not None:
        stmt = stmt.where(
            IDXMembershipToken.initial_offering_status == initial_offering_status
        )
    count = await async_session.scalar(
        stmt.with_only_columns(func.count()).order_by(None)
    )

    if sort_item == MembershipTokensSortItem.created:
        sort_attr = getattr(Listing, sort_item.value)
    else:
        sort_attr = getattr(IDXMembershipToken, sort_item.value)

    if sort_order == SortOrder.ASC:
        stmt = stmt.order_by(sort_attr)
    else:  # DESC
        stmt = stmt.order_by(desc(sort_attr))
    if sort_item != MembershipTokensSortItem.created:
        # NOTE: Set secondary sort for consistent results
        stmt = stmt.order_by(Listing.created)

    # Pagination
    if limit is not None:
        stmt = stmt.limit(limit)
    if offset is not None:
        stmt = stmt.offset(offset)

    _token_list: Sequence[IDXMembershipToken] = (
        await async_session.scalars(stmt)
    ).all()

    membership_tokens = [
        MembershipTokenBlockchain.from_model(_token) for _token in _token_list
    ]
    tokens = [token.__dict__ for token in membership_tokens]
    data = {
        "result_set": {
            "count": count,
            "offset": offset,
            "limit": limit,
            "total": total,
        },
        "tokens": tokens,
    }

    if TYPE_CHECKING:
        _ = GenericSuccessResponse[ListAllMembershipTokensResponse](
            meta=Success200MetaModel(code=200, message="OK"),
            data=ListAllMembershipTokensResponse(
                result_set=ResultSet(
                    count=count,
                    offset=offset,
                    limit=limit,
                    total=total,
                ),
                tokens=[
                    MembershipTokenSchema.from_blockchain_token(token)
                    for token in membership_tokens
                ],
            ),
        )
    return json_response({**SuccessResponse.default(), "data": data})


# GET: /Token/Membership/Addresses
@router.get(
    "/Addresses",
    summary="List of Membership token address",
    operation_id="MembershipTokenAddresses",
    response_model=GenericSuccessResponse[ListAllMembershipTokenAddressesResponse],
    responses=get_routers_responses(NotSupportedError),
)
async def list_all_membership_token_addresses(
    async_session: DBAsyncSession,
    req: Request,
    request_query: Annotated[MembershipTokensQuery, Query()],
):
    """List membership token addresses for public tokens registered with this service.

    Filters and sorting are applied before `offset` and `limit`. No matches produces an empty list.
    `result_set.count` is the number of matches before pagination; `total` is the number before attribute filters.

    Errors:
    - 400 `InvalidParameterError` (code 88): the query is invalid.
    - 404 `NotSupportedError` (code 10): membership token support is disabled for this service.
    """
    if config.MEMBERSHIP_TOKEN_ENABLED is False:
        raise NotSupportedError(method="GET", url=req.url.path)

    owner_address: Optional[str] = request_query.owner_address
    name: Optional[str] = request_query.name
    symbol: Optional[str] = request_query.symbol
    company_name: Optional[str] = request_query.company_name
    tradable_exchange: Optional[str] = request_query.tradable_exchange
    status: Optional[bool] = request_query.status
    transferable: Optional[bool] = request_query.transferable
    initial_offering_status: Optional[bool] = request_query.initial_offering_status

    sort_item = request_query.sort_item
    sort_order = request_query.sort_order
    offset = request_query.offset
    limit = request_query.limit

    # 取扱トークンリストを取得
    # 公開属性によるフィルタリングを行うためJOIN
    stmt = (
        select(IDXMembershipToken)
        .join(Listing, Listing.token_address == IDXMembershipToken.token_address)
        .where(Listing.is_public == True)
    )
    total = await async_session.scalar(
        stmt.with_only_columns(func.count()).order_by(None)
    )

    # Search Filter
    if owner_address is not None:
        stmt = stmt.where(IDXMembershipToken.owner_address == owner_address)
    if name is not None:
        stmt = stmt.where(IDXMembershipToken.name.contains(name))
    if symbol is not None:
        stmt = stmt.where(IDXMembershipToken.symbol.contains(symbol))
    if company_name is not None:
        stmt = stmt.where(IDXMembershipToken.company_name.contains(company_name))
    if tradable_exchange is not None:
        stmt = stmt.where(IDXMembershipToken.tradable_exchange == tradable_exchange)
    if status is not None:
        stmt = stmt.where(IDXMembershipToken.status == status)
    if transferable is not None:
        stmt = stmt.where(IDXMembershipToken.transferable == transferable)
    if initial_offering_status is not None:
        stmt = stmt.where(
            IDXMembershipToken.initial_offering_status == initial_offering_status
        )
    count = await async_session.scalar(
        stmt.with_only_columns(func.count()).order_by(None)
    )

    if sort_item == MembershipTokensSortItem.created:
        sort_attr = getattr(Listing, sort_item.value)
    else:
        sort_attr = getattr(IDXMembershipToken, sort_item.value)

    if sort_order == SortOrder.ASC:
        stmt = stmt.order_by(sort_attr)
    else:  # DESC
        stmt = stmt.order_by(desc(sort_attr))
    if sort_item != MembershipTokensSortItem.created:
        # NOTE: Set secondary sort for consistent results
        stmt = stmt.order_by(Listing.created)

    # Pagination
    if limit is not None:
        stmt = stmt.limit(limit)
    if offset is not None:
        stmt = stmt.offset(offset)

    _token_list: Sequence[IDXMembershipToken] = (
        await async_session.scalars(stmt)
    ).all()

    data = {
        "result_set": {
            "count": count,
            "offset": offset,
            "limit": limit,
            "total": total,
        },
        "address_list": [_token.token_address for _token in _token_list],
    }

    if TYPE_CHECKING:
        _ = GenericSuccessResponse[ListAllMembershipTokenAddressesResponse](
            meta=Success200MetaModel(code=200, message="OK"),
            data=ListAllMembershipTokenAddressesResponse(
                result_set=ResultSet(
                    count=count,
                    offset=offset,
                    limit=limit,
                    total=total,
                ),
                address_list=[token.token_address for token in _token_list],
            ),
        )
    return json_response({**SuccessResponse.default(), "data": data})


# GET: /Token/Membership/{token_address}
@router.get(
    "/{token_address}",
    summary="Membership token details",
    operation_id="MembershipTokenDetails",
    response_model=GenericSuccessResponse[RetrieveMembershipTokenResponse],
    responses=get_routers_responses(NotSupportedError, DataNotExistsError),
)
async def retrieve_membership_token(
    async_session: DBAsyncSession,
    req: Request,
    token_address: Annotated[EthereumAddress, Path(description="Token address")],
):
    """Retrieve membership token attributes for a token registered with this service.

    Private listings are also eligible. The address must identify the expected token type in the configured TokenList contract.
    Returned attributes may lag behind recent on-chain changes.

    Errors:
    - 400 `InvalidParameterError` (code 88): the token address is invalid.
    - 404 `NotSupportedError` (code 10): membership token support is disabled for this service.
    - 404 `DataNotExistsError` (code 30): the token is not registered with this service, has a different token type, or its details cannot be retrieved.
    """
    if config.MEMBERSHIP_TOKEN_ENABLED is False:
        raise NotSupportedError(method="GET", url=req.url.path)

    # 取扱トークンチェック
    # NOTE:非公開トークンも取扱対象とする
    listed_token = (
        await async_session.scalars(
            select(Listing).where(Listing.token_address == token_address).limit(1)
        )
    ).first()
    if listed_token is None:
        raise DataNotExistsError("token_address: %s" % token_address)

    list_contract = AsyncContract.get_contract(
        contract_name="TokenList", address=config.TOKEN_LIST_CONTRACT_ADDRESS or ""
    )
    token: tuple[str, str, str] = await AsyncContract.call_function(
        contract=list_contract,
        function_name="getTokenByAddress",
        args=(token_address,),
        default_returns=(config.ZERO_ADDRESS, "", config.ZERO_ADDRESS),
    )
    token_template = token[1]

    if token_template != TokenType.IbetMembership:
        raise DataNotExistsError("token_address: %s" % token_address)

    try:
        token_detail: MembershipTokenBlockchain = await MembershipTokenBlockchain.get(
            async_session, token_address
        )
    except ServiceUnavailable as e:
        LOG.notice(str(e))
        raise DataNotExistsError("token_address: %s" % token_address) from None
    except Exception as e:
        LOG.error(e)
        raise DataNotExistsError("token_address: %s" % token_address) from None

    if TYPE_CHECKING:
        _ = GenericSuccessResponse[RetrieveMembershipTokenResponse](
            meta=Success200MetaModel(code=200, message="OK"),
            data=RetrieveMembershipTokenResponse(
                root=MembershipTokenSchema.from_blockchain_token(token_detail)
            ),
        )
    return json_response({**SuccessResponse.default(), "data": token_detail.__dict__})
