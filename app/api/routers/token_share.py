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

from typing import TYPE_CHECKING, Annotated, Sequence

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
from app.model.blockchain import ShareToken as ShareTokenBlockchain
from app.model.db import IDXShareToken, Listing
from app.model.schema import (
    ListAllShareTokenAddressesResponse,
    ListAllShareTokensQuery,
    ListAllShareTokensResponse,
    RetrieveShareTokenResponse,
    ShareTokensQuery,
    ShareTokensSortItem,
)
from app.model.schema.base import (
    GenericSuccessResponse,
    ResultSet,
    ShareToken as ShareTokenSchema,
    SortOrder,
    Success200MetaModel,
    SuccessResponse,
    TokenType,
)
from app.model.type import EthereumAddress
from app.utils.docs_utils import get_routers_responses
from app.utils.fastapi_utils import json_response

LOG = log.get_logger()

router = APIRouter(prefix="/Token/Share", tags=["token_info"])


# GET: /Token/Share
@router.get(
    "",
    summary="Token detail list of Share tokens",
    operation_id="ShareTokens",
    response_model=GenericSuccessResponse[ListAllShareTokensResponse],
    responses=get_routers_responses(NotSupportedError, InvalidParameterError),
)
async def list_all_share_tokens(
    async_session: DBAsyncSession,
    req: Request,
    request_query: Annotated[ListAllShareTokensQuery, Query()],
):
    """List share token details for public tokens registered with this service.

    Filters and sorting are applied before `offset` and `limit`. No matches produces an empty list.
    `result_set.count` is the number of matches before pagination; `total` is the number before attribute filters (after any `address_list` restriction).

    Errors:
    - 400 `InvalidParameterError` (code 88): the query is invalid.
    - 404 `NotSupportedError` (code 10): share token support is disabled for this service.
    """
    if config.SHARE_TOKEN_ENABLED is False:
        raise NotSupportedError(method="GET", url=req.url.path)

    sort_item = request_query.sort_item
    sort_order = request_query.sort_order
    offset = request_query.offset
    limit = request_query.limit

    # Get list of available tokens
    # - JOIN Listing to filter public/private tokens
    stmt = (
        select(IDXShareToken)
        .join(Listing, Listing.token_address == IDXShareToken.token_address)
        .where(Listing.is_public == True)
    )
    if len(request_query.address_list):
        stmt = stmt.where(IDXShareToken.token_address.in_(request_query.address_list))
    total = await async_session.scalar(
        stmt.with_only_columns(func.count()).order_by(None)
    )

    # Search Filter
    if request_query.owner_address is not None:
        stmt = stmt.where(IDXShareToken.owner_address == request_query.owner_address)
    if request_query.name is not None:
        stmt = stmt.where(IDXShareToken.name.contains(request_query.name))
    if request_query.symbol is not None:
        stmt = stmt.where(IDXShareToken.symbol.contains(request_query.symbol))
    if request_query.company_name is not None:
        stmt = stmt.where(
            IDXShareToken.company_name.contains(request_query.company_name)
        )
    if request_query.tradable_exchange is not None:
        stmt = stmt.where(
            IDXShareToken.tradable_exchange == request_query.tradable_exchange
        )
    if request_query.status is not None:
        stmt = stmt.where(IDXShareToken.status == request_query.status)
    if request_query.personal_info_address is not None:
        stmt = stmt.where(
            IDXShareToken.personal_info_address == request_query.personal_info_address
        )
    if request_query.require_personal_info_registered is not None:
        stmt = stmt.where(
            IDXShareToken.require_personal_info_registered
            == request_query.require_personal_info_registered
        )
    if request_query.transferable is not None:
        stmt = stmt.where(IDXShareToken.transferable == request_query.transferable)
    if request_query.is_offering is not None:
        stmt = stmt.where(IDXShareToken.is_offering == request_query.is_offering)
    if request_query.transfer_approval_required is not None:
        stmt = stmt.where(
            IDXShareToken.transfer_approval_required
            == request_query.transfer_approval_required
        )
    if request_query.is_canceled is not None:
        stmt = stmt.where(IDXShareToken.is_canceled == request_query.is_canceled)
    count = await async_session.scalar(
        stmt.with_only_columns(func.count()).order_by(None)
    )

    if sort_item == ShareTokensSortItem.created:
        sort_attr = getattr(Listing, sort_item.value)
    else:
        sort_attr = getattr(IDXShareToken, sort_item.value)

    if sort_order == SortOrder.ASC:
        stmt = stmt.order_by(sort_attr)
    else:  # DESC
        stmt = stmt.order_by(desc(sort_attr))
    if sort_item != ShareTokensSortItem.created:
        # NOTE: Set secondary sort for consistent results
        stmt = stmt.order_by(Listing.created)

    # Pagination
    if limit is not None:
        stmt = stmt.limit(limit)
    if offset is not None:
        stmt = stmt.offset(offset)

    _token_list: Sequence[IDXShareToken] = (await async_session.scalars(stmt)).all()
    share_tokens = [ShareTokenBlockchain.from_model(_token) for _token in _token_list]
    tokens = [token.__dict__ for token in share_tokens]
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
        _ = GenericSuccessResponse[ListAllShareTokensResponse](
            meta=Success200MetaModel(code=200, message="OK"),
            data=ListAllShareTokensResponse(
                result_set=ResultSet(
                    count=count,
                    offset=offset,
                    limit=limit,
                    total=total,
                ),
                tokens=[
                    ShareTokenSchema.from_blockchain_token(token)
                    for token in share_tokens
                ],
            ),
        )
    return json_response({**SuccessResponse.default(), "data": data})


# GET: /Token/Share/Addresses
@router.get(
    "/Addresses",
    summary="List of Share token address",
    operation_id="ShareTokenAddresses",
    response_model=GenericSuccessResponse[ListAllShareTokenAddressesResponse],
    responses=get_routers_responses(NotSupportedError),
)
async def list_all_share_token_addresses(
    async_session: DBAsyncSession,
    req: Request,
    request_query: Annotated[ShareTokensQuery, Query()],
):
    """List share token addresses for public tokens registered with this service.

    Filters and sorting are applied before `offset` and `limit`. No matches produces an empty list.
    `result_set.count` is the number of matches before pagination; `total` is the number before attribute filters.

    Errors:
    - 400 `InvalidParameterError` (code 88): the query is invalid.
    - 404 `NotSupportedError` (code 10): share token support is disabled for this service.
    """
    if config.SHARE_TOKEN_ENABLED is False:
        raise NotSupportedError(method="GET", url=req.url.path)

    sort_item = request_query.sort_item
    sort_order = request_query.sort_order
    offset = request_query.offset
    limit = request_query.limit

    # Get list of available tokens
    # - JOIN Listing to filter public/private tokens
    stmt = (
        select(IDXShareToken)
        .join(Listing, Listing.token_address == IDXShareToken.token_address)
        .where(Listing.is_public == True)
    )
    total = await async_session.scalar(
        stmt.with_only_columns(func.count()).order_by(None)
    )

    # Search Filter
    if request_query.owner_address is not None:
        stmt = stmt.where(IDXShareToken.owner_address == request_query.owner_address)
    if request_query.name is not None:
        stmt = stmt.where(IDXShareToken.name.contains(request_query.name))
    if request_query.symbol is not None:
        stmt = stmt.where(IDXShareToken.symbol.contains(request_query.symbol))
    if request_query.company_name is not None:
        stmt = stmt.where(
            IDXShareToken.company_name.contains(request_query.company_name)
        )
    if request_query.tradable_exchange is not None:
        stmt = stmt.where(
            IDXShareToken.tradable_exchange == request_query.tradable_exchange
        )
    if request_query.status is not None:
        stmt = stmt.where(IDXShareToken.status == request_query.status)
    if request_query.personal_info_address is not None:
        stmt = stmt.where(
            IDXShareToken.personal_info_address == request_query.personal_info_address
        )
    if request_query.require_personal_info_registered is not None:
        stmt = stmt.where(
            IDXShareToken.require_personal_info_registered
            == request_query.require_personal_info_registered
        )
    if request_query.transferable is not None:
        stmt = stmt.where(IDXShareToken.transferable == request_query.transferable)
    if request_query.is_offering is not None:
        stmt = stmt.where(IDXShareToken.is_offering == request_query.is_offering)
    if request_query.transfer_approval_required is not None:
        stmt = stmt.where(
            IDXShareToken.transfer_approval_required
            == request_query.transfer_approval_required
        )
    if request_query.is_canceled is not None:
        stmt = stmt.where(IDXShareToken.is_canceled == request_query.is_canceled)
    count = await async_session.scalar(
        stmt.with_only_columns(func.count()).order_by(None)
    )

    if sort_item == ShareTokensSortItem.created:
        sort_attr = getattr(Listing, sort_item.value)
    else:
        sort_attr = getattr(IDXShareToken, sort_item.value)

    if sort_order == SortOrder.ASC:
        stmt = stmt.order_by(sort_attr)
    else:  # DESC
        stmt = stmt.order_by(desc(sort_attr))
    if sort_item != ShareTokensSortItem.created:
        # NOTE: Set secondary sort for consistent results
        stmt = stmt.order_by(Listing.created)

    # Pagination
    if limit is not None:
        stmt = stmt.limit(limit)
    if offset is not None:
        stmt = stmt.offset(offset)

    _token_list: Sequence[IDXShareToken] = (await async_session.scalars(stmt)).all()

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
        _ = GenericSuccessResponse[ListAllShareTokenAddressesResponse](
            meta=Success200MetaModel(code=200, message="OK"),
            data=ListAllShareTokenAddressesResponse(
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


# GET: /Token/Share/{token_address}
@router.get(
    "/{token_address}",
    summary="Share token details",
    operation_id="ShareTokenDetails",
    response_model=GenericSuccessResponse[RetrieveShareTokenResponse],
    responses=get_routers_responses(
        NotSupportedError, InvalidParameterError, DataNotExistsError
    ),
)
async def retrieve_share_token(
    async_session: DBAsyncSession,
    req: Request,
    token_address: Annotated[EthereumAddress, Path(description="Token address")],
):
    """Retrieve share token attributes for a token registered with this service.

    Private listings are also eligible. The address must identify the expected token type in the configured TokenList contract.
    Returned attributes may lag behind recent on-chain changes.

    Errors:
    - 400 `InvalidParameterError` (code 88): the token address is invalid.
    - 404 `NotSupportedError` (code 10): share token support is disabled for this service.
    - 404 `DataNotExistsError` (code 30): the token is not registered with this service, has a different token type, or its details cannot be retrieved.
    """
    if config.SHARE_TOKEN_ENABLED is False:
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

    if token_template != TokenType.IbetShare:
        raise DataNotExistsError("token_address: %s" % token_address)

    try:
        token_detail: ShareTokenBlockchain = await ShareTokenBlockchain.get(
            async_session, token_address
        )
    except ServiceUnavailable as e:
        LOG.notice(str(e))
        raise DataNotExistsError("token_address: %s" % token_address) from None
    except Exception as e:
        LOG.error(e)
        raise DataNotExistsError("token_address: %s" % token_address) from None

    if TYPE_CHECKING:
        _ = GenericSuccessResponse[RetrieveShareTokenResponse](
            meta=Success200MetaModel(code=200, message="OK"),
            data=RetrieveShareTokenResponse(
                root=ShareTokenSchema.from_blockchain_token(token_detail)
            ),
        )
    return json_response({**SuccessResponse.default(), "data": token_detail.__dict__})
