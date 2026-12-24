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

from typing import TYPE_CHECKING, Sequence

from fastapi import APIRouter, Path
from sqlalchemy import delete, desc, select

from app import config, log
from app.contracts import AsyncContract
from app.database import DBAsyncSession
from app.errors import (
    AppError,
    DataConflictError,
    DataNotExistsError,
    InvalidParameterError,
    ServiceUnavailable,
)
from app.model.blockchain import BondToken, CouponToken, MembershipToken, ShareToken
from app.model.db import (
    ExecutableContract,
    IDXBondToken,
    IDXCouponToken,
    IDXMembershipToken,
    IDXPosition,
    IDXShareToken,
    Listing,
)
from app.model.schema import (
    GetAdminTokenTypeResponse,
    ListAllAdminTokensResponse,
    RegisterAdminTokenRequest,
    RegisterTokenResponse,
    RetrieveAdminTokenResponse,
    UpdateAdminTokenRequest,
)
from app.model.schema.base import (
    BondToken as BondTokenSchema,
    CouponToken as CouponTokenSchema,
    EmptyData,
    GenericSuccessResponse,
    MembershipToken as MembershipTokenSchema,
    ShareToken as ShareTokenSchema,
    Success200MetaModel,
    SuccessResponse,
    TokenType,
)
from app.utils.asyncio_utils import SemaphoreTaskGroup
from app.utils.docs_utils import get_routers_responses
from app.utils.fastapi_utils import json_response

LOG = log.get_logger()

router = APIRouter(prefix="/Admin", tags=["admin"])


# GET: /Admin/Tokens
@router.get(
    "/Tokens",
    summary="List All Listed Tokens",
    operation_id="TokensGET",
    response_model=GenericSuccessResponse[ListAllAdminTokensResponse],
)
async def list_all_admin_tokens(async_session: DBAsyncSession):
    """List all tokens registered with this service, including private listings.

    Results are ordered by registration ID descending and include each token's visibility, issuer, and holding and selling limits.
    """
    listed_tokens: Sequence[Listing] = (
        await async_session.scalars(select(Listing).order_by(desc(Listing.id)))
    ).all()

    listed_token_payload = [token.json() for token in listed_tokens]

    if TYPE_CHECKING:
        admin_tokens_for_type_check: list[RetrieveAdminTokenResponse] = []
        for token in listed_tokens:
            admin_tokens_for_type_check.append(
                RetrieveAdminTokenResponse(
                    id=token.id,
                    token_address=token.token_address,
                    is_public=token.is_public,
                    max_holding_quantity=token.max_holding_quantity,
                    max_sell_amount=token.max_sell_amount,
                    owner_address=token.owner_address,
                    created=token.format_timestamp(token.created),
                )
            )
        _ = GenericSuccessResponse[ListAllAdminTokensResponse](
            meta=Success200MetaModel(code=200, message="OK"),
            data=ListAllAdminTokensResponse(root=admin_tokens_for_type_check),
        )
    return json_response({**SuccessResponse.default(), "data": listed_token_payload})


# POST: /Admin/Tokens
@router.post(
    "/Tokens",
    summary="Add the token to the list",
    operation_id="TokensPOST",
    response_model=GenericSuccessResponse[RegisterTokenResponse],
    responses=get_routers_responses(DataConflictError, InvalidParameterError),
)
async def register_admin_token(
    async_session: DBAsyncSession, data: RegisterAdminTokenRequest
):
    """Register a token for use with this wallet service.

    The token must be registered in TokenList and its token type must be supported by this service.
    After registration, clients can use the token's listing settings and submit signed transactions targeting its contract.
    With `skip_conflict_error=true`, an already registered token returns its details without changing its existing listing settings.

    Errors:
    - 400 `InvalidParameterError` (code 88): the address is not a supported token registered in TokenList, or the request is invalid.
    - 409 `DataConflictError` (code 40): the token is already registered or permitted as a transaction target and `skip_conflict_error` is false.
    """
    contract_address = data.contract_address

    # Checking for conflicts
    conflict_err = False
    _listing = (
        await async_session.scalars(
            select(Listing).where(Listing.token_address == contract_address).limit(1)
        )
    ).first()
    if _listing is not None:
        if data.skip_conflict_error is False:
            raise DataConflictError(description="contract_address already exist")
        else:
            conflict_err = True

    _executable_contract = (
        await async_session.scalars(
            select(ExecutableContract)
            .where(ExecutableContract.contract_address == contract_address)
            .limit(1)
        )
    ).first()
    if _executable_contract is not None:
        if data.skip_conflict_error is False:
            raise DataConflictError(description="contract_address already exist")
        else:
            conflict_err = True

    # Retrieve token information from the TokenList contract.
    list_contract = AsyncContract.get_contract(
        contract_name="TokenList", address=config.TOKEN_LIST_CONTRACT_ADDRESS or ""
    )
    token = await AsyncContract.call_function(
        contract=list_contract,
        function_name="getTokenByAddress",
        args=(contract_address,),
        default_returns=(
            config.ZERO_ADDRESS,
            "",
            config.ZERO_ADDRESS,
        ),
    )

    # Check whether the token is valid.
    try:
        token_type = TokenType(token[1])
    except ValueError:
        token_type = None
    if token_type is None or token_type not in available_token_template():
        raise InvalidParameterError(
            description="contract_address is invalid token address"
        )

    # Insert token contract data.
    owner_address = token[2]
    if conflict_err is False:
        listing = Listing(
            token_address=contract_address,
            is_public=data.is_public,
            max_holding_quantity=data.max_holding_quantity,
            max_sell_amount=data.max_sell_amount,
            owner_address=owner_address,
        )
        async_session.add(listing)
        executable_contract = ExecutableContract(contract_address=contract_address)
        async_session.add(executable_contract)

    token_obj = await __fetch_token_details(async_session, token_type, contract_address)

    if conflict_err is False:
        # Register token cache
        await async_session.merge(token_obj.to_model())

        # Register the issuer balance
        (
            balance,
            pending_transfer,
            exchange_balance,
            exchange_commitment,
        ) = await get_account_balance_all(
            token_template=token_type,
            token_address=contract_address,
            account_address=owner_address,
        )
        position = IDXPosition(
            token_address=contract_address,
            account_address=owner_address,
            balance=balance or 0,
            pending_transfer=pending_transfer or 0,
            exchange_balance=exchange_balance or 0,
            exchange_commitment=exchange_commitment or 0,
        )
        await async_session.merge(position)

    await async_session.commit()

    registered_token_payload = {"token": token_obj.__dict__}
    if TYPE_CHECKING:
        if token_type == TokenType.IbetShare:
            assert isinstance(token_obj, ShareToken)
            response_token = ShareTokenSchema.from_blockchain_token(token_obj)
        elif token_type == TokenType.IbetStraightBond:
            assert isinstance(token_obj, BondToken)
            response_token = BondTokenSchema.from_blockchain_token(token_obj)
        elif token_type == TokenType.IbetMembership:
            assert isinstance(token_obj, MembershipToken)
            response_token = MembershipTokenSchema.from_blockchain_token(token_obj)
        else:
            assert isinstance(token_obj, CouponToken)
            response_token = CouponTokenSchema.from_blockchain_token(token_obj)
        _ = GenericSuccessResponse[RegisterTokenResponse](
            meta=Success200MetaModel(code=200, message="OK"),
            data=RegisterTokenResponse(token=response_token),
        )
    return json_response(
        {**SuccessResponse.default(), "data": registered_token_payload}
    )


async def __fetch_token_details(
    async_session: DBAsyncSession, token_type: TokenType, contract_address: str
) -> BondToken | ShareToken | MembershipToken | CouponToken:
    """Fetch token details"""
    if token_type == TokenType.IbetShare:
        token_obj = await ShareToken.get(async_session, contract_address)
    elif token_type == TokenType.IbetStraightBond:
        token_obj = await BondToken.get(async_session, contract_address)
    elif token_type == TokenType.IbetMembership:
        token_obj = await MembershipToken.get(async_session, contract_address)
    else:  # token_type == TokenType.IbetCoupon:
        token_obj = await CouponToken.get(async_session, contract_address)
    return token_obj


# GET: /Admin/Tokens/Type
@router.get(
    "/Tokens/Type",
    summary="Available status by token type",
    operation_id="TokenType",
    response_model=GenericSuccessResponse[GetAdminTokenTypeResponse],
    response_model_exclude_unset=True,
)
async def get_admin_token_type():
    """Check which token types are available through this service.

    A true flag means that APIs for that token type are enabled. It does not mean that any tokens of that type have been registered.
    Use these flags to determine which token types to offer in a client application.
    """
    token_type_availability = {
        "IbetStraightBond": config.BOND_TOKEN_ENABLED,
        "IbetShare": config.SHARE_TOKEN_ENABLED,
        "IbetMembership": config.MEMBERSHIP_TOKEN_ENABLED,
        "IbetCoupon": config.COUPON_TOKEN_ENABLED,
    }
    if TYPE_CHECKING:
        _ = GenericSuccessResponse[GetAdminTokenTypeResponse](
            meta=Success200MetaModel(code=200, message="OK"),
            data=GetAdminTokenTypeResponse(
                IbetStraightBond=config.BOND_TOKEN_ENABLED,
                IbetShare=config.SHARE_TOKEN_ENABLED,
                IbetMembership=config.MEMBERSHIP_TOKEN_ENABLED,
                IbetCoupon=config.COUPON_TOKEN_ENABLED,
            ),
        )
    return json_response({**SuccessResponse.default(), "data": token_type_availability})


# GET: /Admin/Tokens/{token_address}
@router.get(
    "/Tokens/{token_address}",
    summary="Retrieve a Listed Token",
    operation_id="TokenGET",
    response_model=GenericSuccessResponse[RetrieveAdminTokenResponse],
    response_model_exclude_unset=True,
    responses=get_routers_responses(DataNotExistsError),
)
async def retrieve_admin_token(
    async_session: DBAsyncSession,
    token_address: str = Path(description="Token Address"),
):
    """Retrieve a registered token's visibility, issuer, and holding and selling limits.

    Private listings can also be retrieved by address.

    Errors:
    - 404 `DataNotExistsError` (code 30): the token is not registered with this service.
    """
    token = (
        await async_session.scalars(
            select(Listing).where(Listing.token_address == token_address).limit(1)
        )
    ).first()

    if token is not None:
        listed_token_payload = token.json()
        if TYPE_CHECKING:
            _ = GenericSuccessResponse[RetrieveAdminTokenResponse](
                meta=Success200MetaModel(code=200, message="OK"),
                data=RetrieveAdminTokenResponse(
                    id=token.id,
                    token_address=token.token_address,
                    is_public=token.is_public,
                    max_holding_quantity=token.max_holding_quantity,
                    max_sell_amount=token.max_sell_amount,
                    owner_address=token.owner_address,
                    created=token.format_timestamp(token.created),
                ),
            )
        return json_response(
            {**SuccessResponse.default(), "data": listed_token_payload}
        )
    else:
        raise DataNotExistsError()


# POST: /Admin/Tokens/{token_address}
@router.post(
    "/Tokens/{token_address}",
    summary="Update a Listed Token",
    operation_id="TokenPOST",
    response_model=SuccessResponse,
    responses=get_routers_responses(InvalidParameterError, DataNotExistsError),
)
async def update_token(
    async_session: DBAsyncSession,
    data: UpdateAdminTokenRequest,
    token_address: str = Path(description="Token Address"),
):
    """Update listing settings for a registered token.

    Only non-null fields are applied; omitted or null fields retain their current values.
    The operation updates wallet settings and does not change the token contract on-chain.

    Errors:
    - 400 `InvalidParameterError` (code 88): the request is invalid.
    - 404 `DataNotExistsError` (code 30): the token is not registered with this service.
    """
    # 更新対象レコードを取得
    # 更新対象のレコードが存在しない場合は404エラーを返す
    token = (
        await async_session.scalars(
            select(Listing).where(Listing.token_address == token_address).limit(1)
        )
    ).first()
    if token is None:
        raise DataNotExistsError()

    # レコードの更新
    is_public = data.is_public if data.is_public is not None else token.is_public
    max_holding_quantity = (
        data.max_holding_quantity
        if data.max_holding_quantity is not None
        else token.max_holding_quantity
    )
    max_sell_amount = (
        data.max_sell_amount
        if data.max_sell_amount is not None
        else token.max_sell_amount
    )
    owner_address = (
        data.owner_address if data.owner_address is not None else token.owner_address
    )

    token.is_public = is_public
    token.max_holding_quantity = max_holding_quantity
    token.max_sell_amount = max_sell_amount
    token.owner_address = owner_address
    await async_session.merge(token)
    await async_session.commit()
    if TYPE_CHECKING:
        _ = SuccessResponse(
            meta=Success200MetaModel(code=200, message="OK"), data=EmptyData()
        )
    return json_response(SuccessResponse.default())


# DELETE: /Admin/Tokens/{token_address}
@router.delete(
    "/Tokens/{token_address}",
    summary="Delete a Listed Token",
    operation_id="TokenDELETE",
    response_model=SuccessResponse,
    responses=get_routers_responses(AppError),
)
async def delete_token(
    async_session: DBAsyncSession,
    token_address: str = Path(description="Token Address"),
):
    """Unregister a token from this wallet service.

    The token is removed from the service's listings and is no longer permitted as a registered transaction target.
    The token contract and its on-chain balances remain unchanged. Repeating the request for an unregistered address also succeeds.

    Errors:
    - 500 `AppError` (code 0): the token could not be unregistered.
    """
    try:
        await async_session.execute(
            delete(Listing).where(Listing.token_address == token_address)
        )
        await async_session.execute(
            delete(ExecutableContract).where(
                ExecutableContract.contract_address == token_address
            )
        )
        await async_session.execute(
            delete(IDXBondToken).where(IDXBondToken.token_address == token_address)
        )
        await async_session.execute(
            delete(IDXShareToken).where(IDXShareToken.token_address == token_address)
        )
        await async_session.execute(
            delete(IDXMembershipToken).where(
                IDXMembershipToken.token_address == token_address
            )
        )
        await async_session.execute(
            delete(IDXCouponToken).where(IDXCouponToken.token_address == token_address)
        )
    except Exception as err:
        LOG.exception(f"Failed to delete the data: {err}")
        raise AppError()
    await async_session.commit()
    if TYPE_CHECKING:
        _ = SuccessResponse(
            meta=Success200MetaModel(code=200, message="OK"), data=EmptyData()
        )
    return json_response(SuccessResponse.default())


def available_token_template() -> list[TokenType]:
    """
    利用可能なtoken_templateをlistで返却

    :return: 利用可能なtoken_templateリスト
    """
    available_token_template_list: list[TokenType] = []
    if config.BOND_TOKEN_ENABLED:
        available_token_template_list.append(TokenType.IbetStraightBond)
    if config.SHARE_TOKEN_ENABLED:
        available_token_template_list.append(TokenType.IbetShare)
    if config.MEMBERSHIP_TOKEN_ENABLED:
        available_token_template_list.append(TokenType.IbetMembership)
    if config.COUPON_TOKEN_ENABLED:
        available_token_template_list.append(TokenType.IbetCoupon)
    return available_token_template_list


async def get_account_balance_all(
    token_template: TokenType, token_address: str, account_address: str
) -> tuple[int, int, int, int]:
    """Get balance"""
    token_contract = AsyncContract.get_contract(
        contract_name=token_template, address=token_address
    )
    balance = await AsyncContract.call_function(
        contract=token_contract,
        function_name="balanceOf",
        args=(account_address,),
        default_returns=0,
    )
    pending_transfer = 0
    if token_template in [TokenType.IbetStraightBond, TokenType.IbetShare]:
        # if security token, amount of pending transfer is needed
        pending_transfer = await AsyncContract.call_function(
            contract=token_contract,
            function_name="pendingTransfer",
            args=(account_address,),
            default_returns=0,
        )
    exchange_balance = 0
    exchange_commitment = 0
    tradable_exchange_address = await AsyncContract.call_function(
        contract=token_contract,
        function_name="tradableExchange",
        args=(),
        default_returns=config.ZERO_ADDRESS,
    )
    if tradable_exchange_address != config.ZERO_ADDRESS:
        exchange_contract = AsyncContract.get_contract(
            "IbetExchangeInterface", tradable_exchange_address
        )
        try:
            tasks = await SemaphoreTaskGroup.run(
                AsyncContract.call_function(
                    contract=exchange_contract,
                    function_name="balanceOf",
                    args=(
                        account_address,
                        token_contract.address,
                    ),
                    default_returns=0,
                ),
                AsyncContract.call_function(
                    contract=exchange_contract,
                    function_name="commitmentOf",
                    args=(
                        account_address,
                        token_contract.address,
                    ),
                    default_returns=0,
                ),
                max_concurrency=3,
            )
            exchange_balance, exchange_commitment = [task.result() for task in tasks]
        except ExceptionGroup:
            raise ServiceUnavailable from None
    return balance, pending_transfer, exchange_balance, exchange_commitment
