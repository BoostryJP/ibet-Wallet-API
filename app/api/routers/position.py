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

from typing import TYPE_CHECKING, Annotated, Any, Sequence, Type, Union, override

from fastapi import APIRouter, Depends, Path, Query, Request
from sqlalchemy import (
    BigInteger,
    Integer,
    Nullable,
    String,
    and_,
    func,
    literal,
    or_,
    select,
    type_coerce,
    union_all,
)
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.functions import sum as sum_

from app import config, log
from app.contracts import AsyncContract
from app.database import DBAsyncSession
from app.errors import (
    DataNotExistsError,
    InvalidParameterError,
    NotSupportedError,
    ServiceUnavailable,
)
from app.model.blockchain import (
    BondToken,
    CouponToken,
    MembershipToken,
    ShareToken,
)
from app.model.blockchain.token import TokenBase
from app.model.db import (
    IDXBondToken,
    IDXConsumeCoupon,
    IDXCouponToken,
    IDXLockedPosition,
    IDXMembershipToken,
    IDXPosition,
    IDXShareToken,
    IDXTokenInstance,
    IDXTokenListRegister,
    IDXTokenModel,
    IDXTransfer,
    Listing,
)
from app.model.schema import (
    CouponPositionsResponse,
    CouponPositionWithAddress,
    CouponPositionWithDetail,
    GenericSecurityTokenPositionsResponse,
    GetPositionQuery,
    ListAllCouponConsumptionsResponse,
    ListAllPositionQuery,
    ListAllTokenPositionQuery,
    MembershipPositionsResponse,
    MembershipPositionWithAddress,
    MembershipPositionWithDetail,
    PositionDataDict,
    PositionsResponseDict,
    RetrieveShareTokenResponse,
    RetrieveStraightBondTokenResponse,
    SecurityTokenPositionWithAddress,
    SecurityTokenPositionWithDetail,
    TokenPositionsResponse,
)
from app.model.schema.base import (
    GenericSuccessResponse,
    ResultSet,
    Success200MetaModel,
    SuccessResponse,
    TokenType,
)
from app.model.schema.position import (
    CouponConsumption as CouponConsumptionSchema,
)
from app.model.type import EthereumAddress
from app.utils.asyncio_utils import SemaphoreTaskGroup
from app.utils.docs_utils import get_routers_responses
from app.utils.fastapi_utils import json_response

LOG = log.get_logger()


router = APIRouter(prefix="/Position", tags=["user_position"])


if TYPE_CHECKING:

    def _position_token_address(position: PositionDataDict) -> str:
        # Open TypedDict variants may contain extra keys; check the value as well.
        address = (
            position["token_address"]
            if "token_address" in position
            else position["token"]["token_address"]
        )
        assert isinstance(address, str)
        return address


class BasePosition:
    # NOTE: Set Child class initializer.
    token_enabled: bool
    token_type: str
    token_model: type[TokenBase]
    idx_token_model: IDXTokenModel

    def __init__(
        self,
        token_enabled: bool,
        token_type: str,
        token_model: type[TokenBase],
        idx_token_model: IDXTokenModel,
    ) -> None:
        self.token_enabled = token_enabled
        self.token_type = token_type
        self.token_model = token_model
        self.idx_token_model = idx_token_model

    async def get_list(
        self,
        req: Request,
        request_query: ListAllPositionQuery,
        async_session: AsyncSession,
        account_address: str,
    ) -> PositionsResponseDict:
        # API Enabled Check
        if self.token_enabled is False:
            raise NotSupportedError(method="GET", url=req.url.path)

        enable_index = bool(request_query.enable_index)

        if enable_index:
            # If enable_index flag is set true, get position data from DB.
            data: PositionsResponseDict = await self.get_list_from_index(
                request_query=request_query,
                async_session=async_session,
                account_address=account_address,
            )
            return data

        # If enable_index flag is not set or set false, get position data from contract.
        data: PositionsResponseDict = await self.get_list_from_contract(
            request_query=request_query,
            async_session=async_session,
            account_address=account_address,
        )
        return data

    async def get_list_from_index(
        self,
        request_query: ListAllPositionQuery,
        async_session: AsyncSession,
        account_address: str,
    ) -> PositionsResponseDict:
        offset = request_query.offset
        limit = request_query.limit
        include_token_details = bool(request_query.include_token_details)
        stmt = (
            select(
                Listing.token_address,
                Nullable(IDXPosition),
                func.sum(IDXLockedPosition.value),
                self.idx_token_model,
            )
            .join(
                self.idx_token_model,
                Listing.token_address == self.idx_token_model.token_address,
            )
            .outerjoin(
                IDXPosition,
                and_(
                    Listing.token_address == IDXPosition.token_address,
                    IDXPosition.account_address == account_address,
                ),
            )
            .outerjoin(
                IDXLockedPosition,
                and_(
                    Listing.token_address == IDXLockedPosition.token_address,
                    IDXLockedPosition.account_address == account_address,
                ),
            )
            .where(
                or_(
                    IDXPosition.balance != 0,
                    IDXPosition.pending_transfer != 0,
                    IDXPosition.exchange_balance != 0,
                    IDXPosition.exchange_commitment != 0,
                    IDXLockedPosition.value != 0,
                )
            )
            .group_by(
                Listing.id,
                IDXPosition.token_address,
                IDXPosition.account_address,
                self.idx_token_model.token_address,
                IDXLockedPosition.token_address,
            )
            .order_by(Listing.id)
        )
        total = await async_session.scalar(
            select(func.count()).select_from(
                stmt.with_only_columns(1).order_by(None).subquery()
            )
        )
        count = total
        if limit is not None:
            stmt = stmt.limit(limit)
        if offset is not None:
            stmt = stmt.offset(offset)

        token_position_list = (await async_session.execute(stmt)).tuples().all()

        position_list: list[PositionDataDict] = []
        for _, position, locked, token in token_position_list:
            if include_token_details:
                position_list.append(
                    {
                        "balance": position.balance
                        if position and position.balance
                        else 0,
                        "pending_transfer": (
                            position.pending_transfer
                            if position and position.pending_transfer
                            else 0
                        ),
                        "exchange_balance": (
                            position.exchange_balance
                            if position and position.exchange_balance
                            else 0
                        ),
                        "exchange_commitment": (
                            position.exchange_commitment
                            if position and position.exchange_commitment
                            else 0
                        ),
                        "locked": locked if locked else 0,
                        "token": self.token_model.from_model(token).to_dict(),
                    }
                )
            else:
                position_list.append(
                    {
                        "balance": position.balance
                        if position and position.balance
                        else 0,
                        "pending_transfer": (
                            position.pending_transfer
                            if position and position.pending_transfer
                            else 0
                        ),
                        "exchange_balance": (
                            position.exchange_balance
                            if position and position.exchange_balance
                            else 0
                        ),
                        "exchange_commitment": (
                            position.exchange_commitment
                            if position and position.exchange_commitment
                            else 0
                        ),
                        "locked": locked if locked else 0,
                        "token_address": token.token_address,
                    }
                )
        return {
            "result_set": {
                "count": count,
                "offset": offset,
                "limit": limit,
                "total": total,
            },
            "positions": position_list,
        }

    async def get_list_from_contract(
        self,
        request_query: ListAllPositionQuery,
        async_session: AsyncSession,
        account_address: str,
    ) -> PositionsResponseDict:
        offset = request_query.offset
        limit = request_query.limit
        include_token_details = bool(request_query.include_token_details)
        # Get TokenList Contract
        _list_contract = AsyncContract.get_contract(
            contract_name="TokenList", address=str(config.TOKEN_LIST_CONTRACT_ADDRESS)
        )

        # Get Listing Tokens
        _token_list: Sequence[Listing] = (
            await async_session.scalars(select(Listing).order_by(Listing.id))
        ).all()

        position_list: list[PositionDataDict] = []
        limit_count = 0
        count = 0
        for _token in _token_list:
            token_info = await AsyncContract.call_function(
                contract=_list_contract,
                function_name="getTokenByAddress",
                args=(_token.token_address,),
                default_returns=(config.ZERO_ADDRESS, "", config.ZERO_ADDRESS),
            )
            token_address = token_info[0]
            token_template = token_info[1]
            if token_template == self.token_type:
                # Get Position
                position = await self._get_position(
                    account_address,
                    token_address,
                    async_session,
                    is_detail=include_token_details,
                )

                # Filter
                if position is None:
                    continue

                # Pagination
                if offset is not None and offset > count:
                    count += 1
                    continue
                if limit is not None and limit_count >= limit:
                    count += 1
                    continue

                position_list.append(position)
                count += 1
                limit_count += 1

        return {
            "result_set": {
                "count": count,
                "offset": offset,
                "limit": limit,
                "total": count,
            },
            "positions": position_list,
        }

    async def get_one(
        self,
        req: Request,
        request_query: GetPositionQuery,
        async_session: AsyncSession,
        account_address: str,
        token_address: str,
    ) -> PositionDataDict:
        # API Enabled Check
        if self.token_enabled is False:
            raise NotSupportedError(method="GET", url=req.url.path)

        enable_index = bool(request_query.enable_index)

        if enable_index:
            # If enable_index flag is set true, get position data from DB.
            data: PositionDataDict = await self.get_one_from_index(
                async_session=async_session,
                account_address=account_address,
                token_address=token_address,
            )
            return data
        # If enable_index flag is not set or set false, get position data from contract.
        data: PositionDataDict = await self.get_one_from_contract(
            async_session=async_session,
            account_address=account_address,
            token_address=token_address,
        )
        return data

    async def get_one_from_index(
        self, async_session: AsyncSession, account_address: str, token_address: str
    ) -> PositionDataDict:
        stmt = (
            select(
                Listing.token_address,
                Nullable(IDXPosition),
                func.sum(IDXLockedPosition.value),
                self.idx_token_model,
            )
            .join(
                self.idx_token_model,
                Listing.token_address == self.idx_token_model.token_address,
            )
            .outerjoin(
                IDXPosition,
                and_(
                    Listing.token_address == IDXPosition.token_address,
                    IDXPosition.account_address == account_address,
                ),
            )
            .outerjoin(
                IDXLockedPosition,
                and_(
                    Listing.token_address == IDXLockedPosition.token_address,
                    IDXLockedPosition.account_address == account_address,
                ),
            )
            .where(Listing.token_address == token_address)
            .where(
                or_(
                    IDXPosition.balance != 0,
                    IDXPosition.pending_transfer != 0,
                    IDXPosition.exchange_balance != 0,
                    IDXPosition.exchange_commitment != 0,
                    IDXLockedPosition.value != 0,
                )
            )
            .group_by(
                Listing.id,
                IDXPosition.token_address,
                IDXPosition.account_address,
                self.idx_token_model.token_address,
                IDXLockedPosition.token_address,
            )
            .limit(1)
        )
        result = (await async_session.execute(stmt)).tuples().first()
        if result is None:
            raise DataNotExistsError(description="contract_address: %s" % token_address)
        _, _position, _locked, token = result

        return {
            "balance": _position.balance if _position and _position.balance else 0,
            "pending_transfer": (
                _position.pending_transfer
                if _position and _position.pending_transfer
                else 0
            ),
            "exchange_balance": (
                _position.exchange_balance
                if _position and _position.exchange_balance
                else 0
            ),
            "exchange_commitment": (
                _position.exchange_commitment
                if _position and _position.exchange_commitment
                else 0
            ),
            "locked": _locked or 0,
            "token": self.token_model.from_model(token).to_dict(),
        }

    async def get_one_from_contract(
        self, async_session: AsyncSession, account_address: str, token_address: str
    ) -> PositionDataDict:
        # Get Listing Token
        _token = (
            await async_session.scalars(
                select(Listing).where(Listing.token_address == token_address).limit(1)
            )
        ).first()
        if _token is None:
            raise DataNotExistsError(description="contract_address: %s" % token_address)

        # Get TokenList Contract
        _list_contract = AsyncContract.get_contract(
            contract_name="TokenList", address=str(config.TOKEN_LIST_CONTRACT_ADDRESS)
        )
        token_info = await AsyncContract.call_function(
            contract=_list_contract,
            function_name="getTokenByAddress",
            args=(token_address,),
            default_returns=(config.ZERO_ADDRESS, "", config.ZERO_ADDRESS),
        )
        token_template = token_info[1]
        if token_template != self.token_type:
            raise DataNotExistsError(description="contract_address: %s" % token_address)

        # Get Position
        position = await self._get_position(
            account_address, token_address, async_session, is_detail=True
        )
        if position is None:
            raise DataNotExistsError(description="contract_address: %s" % token_address)

        return position

    async def _get_position(
        self,
        account_address: str,
        token_address: str,
        async_session: AsyncSession,
        is_detail: bool = False,
    ) -> PositionDataDict | None:
        # Get Contract
        _token_contract, _exchange_contract = await self._get_contract(token_address)

        try:
            balance = await AsyncContract.call_function(
                contract=_token_contract,
                function_name="balanceOf",
                args=(account_address,),
                default_returns=0,
            )
            if _exchange_contract is not None:
                try:
                    tasks = await SemaphoreTaskGroup.run(
                        AsyncContract.call_function(
                            contract=_exchange_contract,
                            function_name="balanceOf",
                            args=(
                                account_address,
                                token_address,
                            ),
                            default_returns=0,
                        ),
                        AsyncContract.call_function(
                            contract=_exchange_contract,
                            function_name="commitmentOf",
                            args=(
                                account_address,
                                token_address,
                            ),
                            default_returns=0,
                        ),
                        max_concurrency=3,
                    )
                    _exchange_balance, _exchange_commitment = [
                        task.result() for task in tasks
                    ]
                except ExceptionGroup:
                    raise ServiceUnavailable from None
            else:
                # If EXCHANGE_CONTRACT_ADDRESS is not set, set commitment to zero.
                _exchange_balance = 0
                _exchange_commitment = 0
            # If balance and commitment are non-zero,
            # get the token information from TokenContract.
            if balance == 0 and _exchange_balance == 0 and _exchange_commitment == 0:
                return None
            else:
                token = await self.token_model.get(async_session, token_address)
                if is_detail is True:
                    return {
                        "balance": balance,
                        "exchange_balance": _exchange_balance,
                        "exchange_commitment": _exchange_commitment,
                        "token": token.to_dict(),
                    }
                return {
                    "balance": balance,
                    "exchange_balance": _exchange_balance,
                    "exchange_commitment": _exchange_commitment,
                    "token_address": token_address,
                }
        except ServiceUnavailable as e:
            LOG.notice(str(e))
            return None
        except Exception as e:
            LOG.error(e)
            return None

    async def _get_contract(self, token_address: str):
        # Get Token Contract
        _token_contract = AsyncContract.get_contract(
            contract_name=self.token_type, address=token_address
        )

        # Get Exchange Contract
        exchange_address = await AsyncContract.call_function(
            contract=_token_contract,
            function_name="tradableExchange",
            args=(),
            default_returns=config.ZERO_ADDRESS,
        )
        _exchange_contract = None
        if exchange_address != config.ZERO_ADDRESS:
            _exchange_contract = AsyncContract.get_contract(
                contract_name="IbetExchangeInterface", address=exchange_address
            )

        return _token_contract, _exchange_contract


class BasePositionShare(BasePosition):
    def __init__(self):
        super().__init__(
            config.SHARE_TOKEN_ENABLED, TokenType.IbetShare, ShareToken, IDXShareToken
        )

    @override
    async def _get_position(
        self,
        account_address: str,
        token_address: str,
        async_session: AsyncSession,
        is_detail: bool = False,
    ) -> PositionDataDict | None:
        # Get Contract
        _token_contract, _exchange_contract = await self._get_contract(token_address)

        try:
            try:
                tasks = await SemaphoreTaskGroup.run(
                    AsyncContract.call_function(
                        contract=_token_contract,
                        function_name="balanceOf",
                        args=(account_address,),
                        default_returns=0,
                    ),
                    AsyncContract.call_function(
                        contract=_token_contract,
                        function_name="pendingTransfer",
                        args=(account_address,),
                        default_returns=0,
                    ),
                    max_concurrency=3,
                )
                balance, pending_transfer = [task.result() for task in tasks]
            except ExceptionGroup:
                raise ServiceUnavailable from None
            if _exchange_contract is not None:
                try:
                    tasks = await SemaphoreTaskGroup.run(
                        AsyncContract.call_function(
                            contract=_exchange_contract,
                            function_name="balanceOf",
                            args=(
                                account_address,
                                token_address,
                            ),
                            default_returns=0,
                        ),
                        AsyncContract.call_function(
                            contract=_exchange_contract,
                            function_name="commitmentOf",
                            args=(
                                account_address,
                                token_address,
                            ),
                            default_returns=0,
                        ),
                        max_concurrency=3,
                    )
                    _exchange_balance, _exchange_commitment = [
                        task.result() for task in tasks
                    ]
                except ExceptionGroup:
                    raise ServiceUnavailable from None
            else:
                # If EXCHANGE_CONTRACT_ADDRESS is not set, set commitment to zero.
                _exchange_balance = 0
                _exchange_commitment = 0

            # If balance, pending_transfer, and commitment are non-zero,
            # get the token information from TokenContract.
            if (
                balance == 0
                and pending_transfer == 0
                and _exchange_balance == 0
                and _exchange_commitment == 0
            ):
                return None
            else:
                token = await ShareToken.get(async_session, token_address)
                if is_detail is True:
                    return {
                        "balance": balance,
                        "pending_transfer": pending_transfer,
                        "exchange_balance": _exchange_balance,
                        "exchange_commitment": _exchange_commitment,
                        "locked": None,
                        "token": token.to_dict(),
                    }
                return {
                    "balance": balance,
                    "pending_transfer": pending_transfer,
                    "exchange_balance": _exchange_balance,
                    "exchange_commitment": _exchange_commitment,
                    "locked": None,
                    "token_address": token_address,
                }
        except ServiceUnavailable as e:
            LOG.notice(str(e))
            return None
        except Exception as e:
            LOG.error(e)
            return None


class BasePositionStraightBond(BasePosition):
    def __init__(self):
        super().__init__(
            config.BOND_TOKEN_ENABLED,
            TokenType.IbetStraightBond,
            BondToken,
            IDXBondToken,
        )

    @override
    async def _get_position(
        self,
        account_address: str,
        token_address: str,
        async_session: AsyncSession,
        is_detail: bool = False,
    ) -> PositionDataDict | None:
        # Get Contract
        _token_contract, _exchange_contract = await self._get_contract(token_address)

        try:
            try:
                tasks = await SemaphoreTaskGroup.run(
                    AsyncContract.call_function(
                        contract=_token_contract,
                        function_name="balanceOf",
                        args=(account_address,),
                        default_returns=0,
                    ),
                    AsyncContract.call_function(
                        contract=_token_contract,
                        function_name="pendingTransfer",
                        args=(account_address,),
                        default_returns=0,
                    ),
                    max_concurrency=3,
                )
                balance, pending_transfer = [task.result() for task in tasks]
            except ExceptionGroup:
                raise ServiceUnavailable from None
            if _exchange_contract is not None:
                try:
                    tasks = await SemaphoreTaskGroup.run(
                        AsyncContract.call_function(
                            contract=_exchange_contract,
                            function_name="balanceOf",
                            args=(
                                account_address,
                                token_address,
                            ),
                            default_returns=0,
                        ),
                        AsyncContract.call_function(
                            contract=_exchange_contract,
                            function_name="commitmentOf",
                            args=(
                                account_address,
                                token_address,
                            ),
                            default_returns=0,
                        ),
                        max_concurrency=3,
                    )
                    _exchange_balance, _exchange_commitment = [
                        task.result() for task in tasks
                    ]
                except ExceptionGroup:
                    raise ServiceUnavailable from None
            else:
                # If EXCHANGE_CONTRACT_ADDRESS is not set, set commitment to zero.
                _exchange_balance = 0
                _exchange_commitment = 0

            # If balance, pending_transfer, and commitment are non-zero,
            # get the token information from TokenContract.
            if (
                balance == 0
                and pending_transfer == 0
                and _exchange_balance == 0
                and _exchange_commitment == 0
            ):
                return None
            else:
                token = await BondToken.get(async_session, token_address)
                if is_detail is True:
                    return {
                        "balance": balance,
                        "pending_transfer": pending_transfer,
                        "exchange_balance": _exchange_balance,
                        "exchange_commitment": _exchange_commitment,
                        "locked": None,
                        "token": token.to_dict(),
                    }
                return {
                    "balance": balance,
                    "pending_transfer": pending_transfer,
                    "exchange_balance": _exchange_balance,
                    "exchange_commitment": _exchange_commitment,
                    "locked": None,
                    "token_address": token_address,
                }
        except ServiceUnavailable as e:
            LOG.notice(str(e))
            return None
        except Exception as e:
            LOG.error(e)
            return None


class BasePositionMembership(BasePosition):
    def __init__(self):
        super().__init__(
            config.MEMBERSHIP_TOKEN_ENABLED,
            TokenType.IbetMembership,
            MembershipToken,
            IDXMembershipToken,
        )

    @override
    async def get_list_from_index(
        self,
        request_query: ListAllPositionQuery,
        async_session: AsyncSession,
        account_address: str,
    ) -> PositionsResponseDict:
        offset = request_query.offset
        limit = request_query.limit
        include_token_details = bool(request_query.include_token_details)
        stmt = (
            select(Listing.token_address, IDXPosition, self.idx_token_model)
            .join(
                self.idx_token_model,
                Listing.token_address == self.idx_token_model.token_address,
            )
            .join(IDXPosition, Listing.token_address == IDXPosition.token_address)
            .where(IDXPosition.account_address == account_address)
            .where(
                or_(
                    IDXPosition.balance != 0,
                    IDXPosition.exchange_balance != 0,
                    IDXPosition.exchange_commitment != 0,
                )
            )
            .order_by(Listing.id)
        )
        total = await async_session.scalar(
            select(func.count()).select_from(
                stmt.with_only_columns(1).order_by(None).subquery()
            )
        )
        count = total
        if limit is not None:
            stmt = stmt.limit(limit)
        if offset is not None:
            stmt = stmt.offset(offset)

        _token_position_list: Sequence[tuple[str, IDXPosition, IDXTokenInstance]] = (
            (await async_session.execute(stmt)).tuples().all()
        )

        position_list: list[PositionDataDict] = []
        for item in _token_position_list:
            if include_token_details:
                position_list.append(
                    {
                        "balance": item[1].balance
                        if item[1] and item[1].balance
                        else 0,
                        "exchange_balance": (
                            item[1].exchange_balance
                            if item[1] and item[1].exchange_balance
                            else 0
                        ),
                        "exchange_commitment": (
                            item[1].exchange_commitment
                            if item[1] and item[1].exchange_commitment
                            else 0
                        ),
                        "token": self.token_model.from_model(item[2]).to_dict(),
                    }
                )
            else:
                position_list.append(
                    {
                        "balance": item[1].balance
                        if item[1] and item[1].balance
                        else 0,
                        "exchange_balance": (
                            item[1].exchange_balance
                            if item[1] and item[1].exchange_balance
                            else 0
                        ),
                        "exchange_commitment": (
                            item[1].exchange_commitment
                            if item[1] and item[1].exchange_commitment
                            else 0
                        ),
                        "token_address": item[2].token_address,
                    }
                )
        return {
            "result_set": {
                "count": count,
                "offset": offset,
                "limit": limit,
                "total": total,
            },
            "positions": position_list,
        }


class BasePositionCoupon(BasePosition):
    def __init__(self):
        super().__init__(
            config.COUPON_TOKEN_ENABLED,
            TokenType.IbetCoupon,
            CouponToken,
            IDXCouponToken,
        )

    @override
    async def get_list_from_index(
        self,
        request_query: ListAllPositionQuery,
        async_session: AsyncSession,
        account_address: str,
    ) -> PositionsResponseDict:
        offset = request_query.offset
        limit = request_query.limit
        include_token_details = bool(request_query.include_token_details)

        # NOTE: Sub Query for sum of used amount
        sub_tx_used = (
            select(
                sum_(IDXConsumeCoupon.amount).label("used"),
                IDXConsumeCoupon.token_address,
                IDXConsumeCoupon.account_address,
            )
            .where(IDXConsumeCoupon.account_address == account_address)
            .group_by(IDXConsumeCoupon.token_address, IDXConsumeCoupon.account_address)
            .subquery("sub_tx_used")
        )
        stmt = (
            select(
                Listing.token_address,
                Nullable(IDXPosition),
                self.idx_token_model,
                sub_tx_used.c.used,
            )
            .join(
                self.idx_token_model,
                Listing.token_address == self.idx_token_model.token_address,
            )
            .outerjoin(
                IDXPosition,
                and_(
                    Listing.token_address == IDXPosition.token_address,
                    IDXPosition.account_address == account_address,
                ),
            )
            .outerjoin(
                sub_tx_used,
                and_(
                    Listing.token_address == sub_tx_used.c.token_address,
                    sub_tx_used.c.account_address == account_address,
                ),
            )
            .where(
                or_(
                    IDXPosition.balance != 0,
                    IDXPosition.exchange_balance != 0,
                    IDXPosition.exchange_commitment != 0,
                    sub_tx_used.c.used != 0,
                    select(IDXTransfer)
                    .where(
                        and_(
                            IDXTransfer.token_address == Listing.token_address,
                            IDXTransfer.to_address == account_address,
                        )
                    )
                    .exists(),
                )
            )
            .order_by(Listing.id)
        )

        total = await async_session.scalar(
            select(func.count()).select_from(
                stmt.with_only_columns(1).order_by(None).subquery()
            )
        )

        count = total
        if limit is not None:
            stmt = stmt.limit(limit)
        if offset is not None:
            stmt = stmt.offset(offset)

        token_position_list = (await async_session.execute(stmt)).tuples().all()

        position_list: list[PositionDataDict] = []
        for _, position, token, used in token_position_list:
            if include_token_details:
                position_list.append(
                    {
                        "balance": position.balance
                        if position and position.balance
                        else 0,
                        "exchange_balance": (
                            position.exchange_balance
                            if position and position.exchange_balance
                            else 0
                        ),
                        "exchange_commitment": (
                            position.exchange_commitment
                            if position and position.exchange_commitment
                            else 0
                        ),
                        "used": int(used) if used else 0,
                        "token": self.token_model.from_model(token).to_dict(),
                    }
                )
            else:
                position_list.append(
                    {
                        "balance": position.balance
                        if position and position.balance
                        else 0,
                        "exchange_balance": (
                            position.exchange_balance
                            if position and position.exchange_balance
                            else 0
                        ),
                        "exchange_commitment": (
                            position.exchange_commitment
                            if position and position.exchange_commitment
                            else 0
                        ),
                        "used": int(used) if used else 0,
                        "token_address": token.token_address,
                    }
                )
        return {
            "result_set": {
                "count": count,
                "offset": offset,
                "limit": limit,
                "total": total,
            },
            "positions": position_list,
        }

    @override
    async def _get_position(
        self,
        account_address: str,
        token_address: str,
        async_session: AsyncSession,
        is_detail: bool = False,
    ) -> PositionDataDict | None:
        # Get Contract
        _token_contract, _exchange_contract = await self._get_contract(token_address)

        try:
            try:
                tasks = await SemaphoreTaskGroup.run(
                    AsyncContract.call_function(
                        contract=_token_contract,
                        function_name="balanceOf",
                        args=(account_address,),
                        default_returns=0,
                    ),
                    AsyncContract.call_function(
                        contract=_token_contract,
                        function_name="usedOf",
                        args=(account_address,),
                        default_returns=0,
                    ),
                    max_concurrency=3,
                )
                balance, used = [task.result() for task in tasks]
            except ExceptionGroup:
                raise ServiceUnavailable from None
            if _exchange_contract is not None:
                try:
                    tasks = await SemaphoreTaskGroup.run(
                        AsyncContract.call_function(
                            contract=_exchange_contract,
                            function_name="balanceOf",
                            args=(
                                account_address,
                                token_address,
                            ),
                            default_returns=0,
                        ),
                        AsyncContract.call_function(
                            contract=_exchange_contract,
                            function_name="commitmentOf",
                            args=(
                                account_address,
                                token_address,
                            ),
                            default_returns=0,
                        ),
                        max_concurrency=3,
                    )
                    _exchange_balance, _exchange_commitment = [
                        task.result() for task in tasks
                    ]
                except ExceptionGroup:
                    raise ServiceUnavailable from None
            else:
                # If EXCHANGE_CONTRACT_ADDRESS is not set, set commitment to zero.
                _exchange_balance = 0
                _exchange_commitment = 0

            # Retrieving token receipt history from IDXTransfer
            # NOTE: Index data has a lag from the most recent transfer state.
            received_history = (
                await async_session.scalars(
                    select(IDXTransfer)
                    .where(IDXTransfer.token_address == token_address)
                    .where(IDXTransfer.to_address == account_address)
                    .limit(1)
                )
            ).first()
            # If balance, commitment, and used are non-zero, and exist received history,
            # get the token information from TokenContract.
            if (
                balance == 0
                and _exchange_balance == 0
                and _exchange_commitment == 0
                and used == 0
                and received_history is None
            ):
                return None
            else:
                token = await CouponToken.get(async_session, token_address)
                if is_detail is True:
                    return {
                        "balance": balance,
                        "exchange_balance": _exchange_balance,
                        "exchange_commitment": _exchange_commitment,
                        "used": used,
                        "token": token.to_dict(),
                    }
                return {
                    "balance": balance,
                    "exchange_balance": _exchange_balance,
                    "exchange_commitment": _exchange_commitment,
                    "used": used,
                    "token_address": token_address,
                }
        except ServiceUnavailable as e:
            LOG.notice(str(e))
            return None
        except Exception as e:
            LOG.error(e)
            return None


BasePositionType = Union[
    Type[BasePositionStraightBond]
    | Type[BasePositionShare]
    | Type[BasePositionMembership]
    | Type[BasePositionCoupon]
]


class GetPositionList:
    base_position: BasePositionType

    def __init__(self, base_position: BasePositionType):
        self.base_position = base_position

    async def __call__(
        self,
        async_session: DBAsyncSession,
        req: Request,
        account_address: Annotated[
            EthereumAddress, Path(description="account address")
        ],
        request_query: Annotated[ListAllPositionQuery, Query()],
    ) -> PositionsResponseDict:
        return await self.base_position().get_list(
            req, request_query, async_session, account_address
        )


class GetPosition:
    base_position: BasePositionType

    def __init__(self, base_position: BasePositionType):
        self.base_position = base_position

    async def __call__(
        self,
        async_session: DBAsyncSession,
        req: Request,
        account_address: Annotated[
            EthereumAddress, Path(description="account address")
        ],
        token_address: Annotated[EthereumAddress, Path(description="token address")],
        request_query: Annotated[GetPositionQuery, Query()],
    ) -> PositionDataDict:
        return await self.base_position().get_one(
            req, request_query, async_session, account_address, token_address
        )


# GET: /Position/{account_address}/Share
@router.get(
    "/{account_address}/Share",
    summary="Share Token Position",
    operation_id="GetShareTokenPosition",
    response_model=GenericSuccessResponse[
        GenericSecurityTokenPositionsResponse[RetrieveShareTokenResponse]
    ],
    responses=get_routers_responses(
        DataNotExistsError, NotSupportedError, InvalidParameterError
    ),
)
async def list_all_share_positions(
    positions: PositionsResponseDict = Depends(GetPositionList(BasePositionShare)),
):
    """List share token positions for an account across tokens registered with this service.

    Private listings are also eligible. Positions are omitted when all balance components are zero.
    `enable_index=true` returns the last synchronized balances, which may lag behind recent transactions. Omit it or set it to false to request current token and exchange balances; lock totals and recorded receipt history may still lag.
    `include_token_details=true` includes token attributes instead of only the token address.
    `result_set.count` and `total` count matching positions before pagination.

    Errors:
    - 400 `InvalidParameterError` (code 88): the request is invalid.
    - 404 `NotSupportedError` (code 10): share token support is disabled for this service.
    """
    if TYPE_CHECKING:
        result_set = positions["result_set"]
        type_checked_positions: list[SecurityTokenPositionWithAddress] = []
        for position_data in positions["positions"]:
            assert "pending_transfer" in position_data
            assert "locked" in position_data
            assert isinstance(position_data["pending_transfer"], int)
            assert isinstance(position_data["locked"], int | None)

            balance = position_data["balance"]
            pending_transfer = position_data["pending_transfer"]
            exchange_balance = position_data["exchange_balance"]
            exchange_commitment = position_data["exchange_commitment"]
            locked = position_data["locked"]
            token_address = _position_token_address(position_data)
            type_checked_positions.append(
                SecurityTokenPositionWithAddress(
                    balance=balance,
                    pending_transfer=pending_transfer,
                    exchange_balance=exchange_balance,
                    exchange_commitment=exchange_commitment,
                    locked=locked,
                    token_address=token_address,
                )
            )
        _ = GenericSuccessResponse[
            GenericSecurityTokenPositionsResponse[RetrieveShareTokenResponse]
        ](
            meta=Success200MetaModel(code=200, message="OK"),
            data=GenericSecurityTokenPositionsResponse[RetrieveShareTokenResponse](
                result_set=ResultSet(
                    count=result_set["count"],
                    offset=result_set["offset"],
                    limit=result_set["limit"],
                    total=result_set["total"],
                ),
                positions=type_checked_positions,
            ),
        )
    return json_response({**SuccessResponse.default(), "data": positions})


# GET: /Position/{account_address}/StraightBond
@router.get(
    "/{account_address}/StraightBond",
    summary="StraightBond Token Position",
    operation_id="GetStraightBondTokenPosition",
    response_model=GenericSuccessResponse[
        GenericSecurityTokenPositionsResponse[RetrieveStraightBondTokenResponse]
    ],
    responses=get_routers_responses(
        DataNotExistsError, NotSupportedError, InvalidParameterError
    ),
)
async def list_all_straight_bond_positions(
    positions: PositionsResponseDict = Depends(
        GetPositionList(BasePositionStraightBond)
    ),
):
    """List straight bond token positions for an account across tokens registered with this service.

    Private listings are also eligible. Positions are omitted when all balance components are zero.
    `enable_index=true` returns the last synchronized balances, which may lag behind recent transactions. Omit it or set it to false to request current token and exchange balances; lock totals and recorded receipt history may still lag.
    `include_token_details=true` includes token attributes instead of only the token address.
    `result_set.count` and `total` count matching positions before pagination.

    Errors:
    - 400 `InvalidParameterError` (code 88): the request is invalid.
    - 404 `NotSupportedError` (code 10): straight bond token support is disabled for this service.
    """
    if TYPE_CHECKING:
        result_set = positions["result_set"]
        type_checked_positions: list[SecurityTokenPositionWithAddress] = []
        for position_data in positions["positions"]:
            assert "pending_transfer" in position_data
            assert "locked" in position_data
            assert isinstance(position_data["pending_transfer"], int)
            assert isinstance(position_data["locked"], int | None)

            balance = position_data["balance"]
            pending_transfer = position_data["pending_transfer"]
            exchange_balance = position_data["exchange_balance"]
            exchange_commitment = position_data["exchange_commitment"]
            locked = position_data["locked"]
            token_address = _position_token_address(position_data)
            type_checked_positions.append(
                SecurityTokenPositionWithAddress(
                    balance=balance,
                    pending_transfer=pending_transfer,
                    exchange_balance=exchange_balance,
                    exchange_commitment=exchange_commitment,
                    locked=locked,
                    token_address=token_address,
                )
            )
        _ = GenericSuccessResponse[
            GenericSecurityTokenPositionsResponse[RetrieveStraightBondTokenResponse]
        ](
            meta=Success200MetaModel(code=200, message="OK"),
            data=GenericSecurityTokenPositionsResponse[
                RetrieveStraightBondTokenResponse
            ](
                result_set=ResultSet(
                    count=result_set["count"],
                    offset=result_set["offset"],
                    limit=result_set["limit"],
                    total=result_set["total"],
                ),
                positions=type_checked_positions,
            ),
        )
    return json_response({**SuccessResponse.default(), "data": positions})


# GET: /Position/{account_address}/Membership
@router.get(
    "/{account_address}/Membership",
    summary="Membership Token Position",
    operation_id="GetMembershipTokenPosition",
    response_model=GenericSuccessResponse[MembershipPositionsResponse],
    responses=get_routers_responses(
        DataNotExistsError, NotSupportedError, InvalidParameterError
    ),
)
async def list_all_membership_positions(
    positions: PositionsResponseDict = Depends(GetPositionList(BasePositionMembership)),
):
    """List membership token positions for an account across tokens registered with this service.

    Private listings are also eligible. Positions are omitted when all balance components are zero.
    `enable_index=true` returns the last synchronized balances, which may lag behind recent transactions. Omit it or set it to false to request current token and exchange balances; lock totals and recorded receipt history may still lag.
    `include_token_details=true` includes token attributes instead of only the token address.
    `result_set.count` and `total` count matching positions before pagination.

    Errors:
    - 400 `InvalidParameterError` (code 88): the request is invalid.
    - 404 `NotSupportedError` (code 10): membership token support is disabled for this service.
    """
    if TYPE_CHECKING:
        result_set = positions["result_set"]
        _ = GenericSuccessResponse[MembershipPositionsResponse](
            meta=Success200MetaModel(code=200, message="OK"),
            data=MembershipPositionsResponse(
                result_set=ResultSet(
                    count=result_set["count"],
                    offset=result_set["offset"],
                    limit=result_set["limit"],
                    total=result_set["total"],
                ),
                positions=[
                    MembershipPositionWithAddress(
                        balance=position_data["balance"],
                        exchange_balance=position_data["exchange_balance"],
                        exchange_commitment=position_data["exchange_commitment"],
                        token_address=_position_token_address(position_data),
                    )
                    for position_data in positions["positions"]
                ],
            ),
        )
    return json_response({**SuccessResponse.default(), "data": positions})


# GET: /Position/{account_address}/Coupon
@router.get(
    "/{account_address}/Coupon",
    summary="Coupon Token Position",
    operation_id="GetCouponTokenPosition",
    response_model=GenericSuccessResponse[CouponPositionsResponse],
    responses=get_routers_responses(
        DataNotExistsError, NotSupportedError, InvalidParameterError
    ),
)
async def list_all_coupon_positions(
    positions: PositionsResponseDict = Depends(GetPositionList(BasePositionCoupon)),
):
    """List coupon token positions for an account across tokens registered with this service.

    Private listings are also eligible. A coupon position is also returned when the account has used coupons or has a recorded incoming transfer, even if its current balance is zero.
    `enable_index=true` returns the last synchronized balances, which may lag behind recent transactions. Omit it or set it to false to request current token and exchange balances; lock totals and recorded receipt history may still lag.
    `include_token_details=true` includes token attributes instead of only the token address.
    `result_set.count` and `total` count matching positions before pagination.

    Errors:
    - 400 `InvalidParameterError` (code 88): the request is invalid.
    - 404 `NotSupportedError` (code 10): coupon token support is disabled for this service.
    """
    if TYPE_CHECKING:
        result_set = positions["result_set"]
        type_checked_positions: list[CouponPositionWithAddress] = []
        for position_data in positions["positions"]:
            assert "used" in position_data
            assert isinstance(position_data["used"], int)
            balance = position_data["balance"]
            exchange_balance = position_data["exchange_balance"]
            exchange_commitment = position_data["exchange_commitment"]
            used = position_data["used"]
            token_address = _position_token_address(position_data)
            type_checked_positions.append(
                CouponPositionWithAddress(
                    balance=balance,
                    exchange_balance=exchange_balance,
                    exchange_commitment=exchange_commitment,
                    used=used,
                    token_address=token_address,
                )
            )
        _ = GenericSuccessResponse[CouponPositionsResponse](
            meta=Success200MetaModel(code=200, message="OK"),
            data=CouponPositionsResponse(
                result_set=ResultSet(
                    count=result_set["count"],
                    offset=result_set["offset"],
                    limit=result_set["limit"],
                    total=result_set["total"],
                ),
                positions=type_checked_positions,
            ),
        )
    return json_response({**SuccessResponse.default(), "data": positions})


# GET: /Position/{account_address}/Share/{token_address}
@router.get(
    "/{account_address}/Share/{token_address}",
    summary="Share Token Position By Token Address",
    operation_id="GetShareTokenPositionByAddress",
    response_model=GenericSuccessResponse[
        SecurityTokenPositionWithDetail[RetrieveShareTokenResponse]
    ],
    responses=get_routers_responses(
        DataNotExistsError, NotSupportedError, InvalidParameterError
    ),
)
async def retrieve_share_position_by_token_address(
    position: SecurityTokenPositionWithDetail[RetrieveShareTokenResponse] = Depends(
        GetPosition(BasePositionShare)
    ),
):
    """Retrieve an account's share token position with token attributes.

    The token must be registered with this service; private listings are also eligible.
    `enable_index=true` returns the last synchronized balances, which may lag behind recent transactions. Omit it or set it to false to request current token and exchange balances; lock totals and recorded receipt history may still lag.

    Errors:
    - 400 `InvalidParameterError` (code 88): the request is invalid.
    - 404 `NotSupportedError` (code 10): share token support is disabled for this service.
    - 404 `DataNotExistsError` (code 30): the token is unavailable for this type or the account has no retrievable position.
    """
    if TYPE_CHECKING:
        _ = GenericSuccessResponse[
            SecurityTokenPositionWithDetail[RetrieveShareTokenResponse]
        ](
            meta=Success200MetaModel(code=200, message="OK"),
            data=SecurityTokenPositionWithDetail[RetrieveShareTokenResponse](
                balance=position.balance,
                pending_transfer=position.pending_transfer,
                exchange_balance=position.exchange_balance,
                exchange_commitment=position.exchange_commitment,
                locked=position.locked,
                token=position.token,
            ),
        )
    return json_response({**SuccessResponse.default(), "data": position})


# GET: /Position/{account_address}/StraightBond/{token_address}
@router.get(
    "/{account_address}/StraightBond/{token_address}",
    summary="StraightBond Token Position By Token Address",
    operation_id="GetStraightBondTokenPositionByAddress",
    response_model=GenericSuccessResponse[
        SecurityTokenPositionWithDetail[RetrieveStraightBondTokenResponse]
    ],
    responses=get_routers_responses(
        DataNotExistsError, NotSupportedError, InvalidParameterError
    ),
)
async def retrieve_straight_bond_position_by_token_address(
    position: SecurityTokenPositionWithDetail[
        RetrieveStraightBondTokenResponse
    ] = Depends(GetPosition(BasePositionStraightBond)),
):
    """Retrieve an account's straight bond token position with token attributes.

    The token must be registered with this service; private listings are also eligible.
    `enable_index=true` returns the last synchronized balances, which may lag behind recent transactions. Omit it or set it to false to request current token and exchange balances; lock totals and recorded receipt history may still lag.

    Errors:
    - 400 `InvalidParameterError` (code 88): the request is invalid.
    - 404 `NotSupportedError` (code 10): straight bond token support is disabled for this service.
    - 404 `DataNotExistsError` (code 30): the token is unavailable for this type or the account has no retrievable position.
    """
    if TYPE_CHECKING:
        _ = GenericSuccessResponse[
            SecurityTokenPositionWithDetail[RetrieveStraightBondTokenResponse]
        ](
            meta=Success200MetaModel(code=200, message="OK"),
            data=SecurityTokenPositionWithDetail[RetrieveStraightBondTokenResponse](
                balance=position.balance,
                pending_transfer=position.pending_transfer,
                exchange_balance=position.exchange_balance,
                exchange_commitment=position.exchange_commitment,
                locked=position.locked,
                token=position.token,
            ),
        )
    return json_response({**SuccessResponse.default(), "data": position})


# GET: /Position/{account_address}/Membership/{token_address}
@router.get(
    "/{account_address}/Membership/{token_address}",
    summary="Membership Token Position By Token Address",
    operation_id="GetMembershipTokenPositionByAddress",
    response_model=GenericSuccessResponse[MembershipPositionWithDetail],
    responses=get_routers_responses(
        DataNotExistsError, NotSupportedError, InvalidParameterError
    ),
)
async def retrieve_membership_position_by_token_address(
    position: MembershipPositionWithDetail = Depends(
        GetPosition(BasePositionMembership)
    ),
):
    """Retrieve an account's membership token position with token attributes.

    The token must be registered with this service; private listings are also eligible.
    `enable_index=true` returns the last synchronized balances, which may lag behind recent transactions. Omit it or set it to false to request current token and exchange balances; lock totals and recorded receipt history may still lag.

    Errors:
    - 400 `InvalidParameterError` (code 88): the request is invalid.
    - 404 `NotSupportedError` (code 10): membership token support is disabled for this service.
    - 404 `DataNotExistsError` (code 30): the token is unavailable for this type or the account has no retrievable position.
    """
    if TYPE_CHECKING:
        _ = GenericSuccessResponse[MembershipPositionWithDetail](
            meta=Success200MetaModel(code=200, message="OK"),
            data=MembershipPositionWithDetail(
                balance=position.balance,
                exchange_balance=position.exchange_balance,
                exchange_commitment=position.exchange_commitment,
                token=position.token,
            ),
        )
    return json_response({**SuccessResponse.default(), "data": position})


# GET: /Position/{account_address}/Coupon/{token_address}
@router.get(
    "/{account_address}/Coupon/{token_address}",
    summary="Coupon Token Position By Token Address",
    operation_id="GetCouponTokenPositionByAddress",
    response_model=GenericSuccessResponse[CouponPositionWithDetail],
    responses=get_routers_responses(
        DataNotExistsError, NotSupportedError, InvalidParameterError
    ),
)
async def retrieve_coupon_position_by_token_address(
    position: CouponPositionWithDetail = Depends(GetPosition(BasePositionCoupon)),
):
    """Retrieve an account's coupon token position with token attributes.

    The token must be registered with this service; private listings are also eligible.
    `enable_index=true` returns the last synchronized balances, which may lag behind recent transactions. Omit it or set it to false to request current token and exchange balances; lock totals and recorded receipt history may still lag.

    Errors:
    - 400 `InvalidParameterError` (code 88): the request is invalid.
    - 404 `NotSupportedError` (code 10): coupon token support is disabled for this service.
    - 404 `DataNotExistsError` (code 30): the token is unavailable for this type or the account has no retrievable position.
    """
    if TYPE_CHECKING:
        _ = GenericSuccessResponse[CouponPositionWithDetail](
            meta=Success200MetaModel(code=200, message="OK"),
            data=CouponPositionWithDetail(
                balance=position.balance,
                exchange_balance=position.exchange_balance,
                exchange_commitment=position.exchange_commitment,
                used=position.used,
                token=position.token,
            ),
        )
    return json_response({**SuccessResponse.default(), "data": position})


# GET: /Position/{account_address}/Coupon/{token_address}/Consumptions
@router.get(
    "/{account_address}/Coupon/{token_address}/Consumptions",
    summary="List All Coupon Consumptions",
    operation_id="ListAllCouponConsumptions",
    response_model=GenericSuccessResponse[ListAllCouponConsumptionsResponse],
    responses=get_routers_responses(NotSupportedError),
)
async def list_all_coupon_consumptions(
    async_session: DBAsyncSession,
    req: Request,
    account_address: Annotated[EthereumAddress, Path(description="account address")],
    token_address: Annotated[EthereumAddress, Path(description="token_address")],
):
    """List coupon consumption records for an account and token.

    Records are ordered by block timestamp ascending. No matching records produces an empty list.

    Errors:
    - 400 `InvalidParameterError` (code 88): an address is invalid.
    - 404 `NotSupportedError` (code 10): coupon token support is disabled for this service.
    """
    if config.COUPON_TOKEN_ENABLED is False:
        raise NotSupportedError(method="GET", url=req.url.path)

    consumptions: Sequence[IDXConsumeCoupon] = (
        await async_session.scalars(
            select(IDXConsumeCoupon)
            .where(
                and_(
                    IDXConsumeCoupon.token_address == token_address,
                    IDXConsumeCoupon.account_address == account_address,
                )
            )
            .order_by(IDXConsumeCoupon.block_timestamp)
        )
    ).all()

    res_data: list[dict[str, object]] = []
    for consumption in consumptions:
        res_data.append(
            {
                "account_address": account_address,
                "block_timestamp": "{}/{:02d}/{:02d} {:02d}:{:02d}:{:02d}".format(
                    consumption.block_timestamp.year,
                    consumption.block_timestamp.month,
                    consumption.block_timestamp.day,
                    consumption.block_timestamp.hour,
                    consumption.block_timestamp.minute,
                    consumption.block_timestamp.second,
                ),
                "value": consumption.amount,
            }
        )
    if TYPE_CHECKING:
        type_checked_consumptions: list[CouponConsumptionSchema] = []
        for consumption in consumptions:
            block_timestamp = "{}/{:02d}/{:02d} {:02d}:{:02d}:{:02d}".format(
                consumption.block_timestamp.year,
                consumption.block_timestamp.month,
                consumption.block_timestamp.day,
                consumption.block_timestamp.hour,
                consumption.block_timestamp.minute,
                consumption.block_timestamp.second,
            )
            type_checked_consumptions.append(
                CouponConsumptionSchema(
                    account_address=account_address,
                    block_timestamp=block_timestamp,
                    value=consumption.amount,
                )
            )
        _ = GenericSuccessResponse[ListAllCouponConsumptionsResponse](
            meta=Success200MetaModel(code=200, message="OK"),
            data=ListAllCouponConsumptionsResponse(root=type_checked_consumptions),
        )
    return json_response({**SuccessResponse.default(), "data": res_data})


# GET: /Position/{account_address}
@router.get(
    "/{account_address}",
    summary="Token Position",
    operation_id="GetTokenPosition",
    response_model=GenericSuccessResponse[TokenPositionsResponse],
    responses=get_routers_responses(InvalidParameterError),
)
async def list_all_token_position(
    async_session: DBAsyncSession,
    account_address: Annotated[EthereumAddress, Path(description="account address")],
    request_query: Annotated[ListAllTokenPositionQuery, Query()],
):
    """List token positions for an account across enabled token types.

    `token_type_list` restricts the types; omitting it selects all enabled types.
    Only tokens registered with this service are eligible, including private listings. Positions with a nonzero balance, pending transfer, exchange balance, exchange commitment, lock total, or coupon usage are returned.
    Results contain token attributes and follow token registration order, oldest first.
    `result_set.count` and `total` count matching positions before pagination. If no requested type is enabled, the response contains an empty list.

    Errors:
    - 400 `InvalidParameterError` (code 88): the query or account address is invalid.
    """
    offset = request_query.offset
    limit = request_query.limit
    token_type_list = request_query.token_type_list

    include_bond_token = False
    include_share_token = False
    include_coupon_token = False
    include_membership_token = False

    if config.BOND_TOKEN_ENABLED and (
        not token_type_list or TokenType.IbetStraightBond in token_type_list
    ):
        include_bond_token = True
    if config.SHARE_TOKEN_ENABLED and (
        not token_type_list or TokenType.IbetShare in token_type_list
    ):
        include_share_token = True
    if config.COUPON_TOKEN_ENABLED and (
        not token_type_list or TokenType.IbetCoupon in token_type_list
    ):
        include_coupon_token = True
    if config.MEMBERSHIP_TOKEN_ENABLED and (
        not token_type_list or TokenType.IbetMembership in token_type_list
    ):
        include_membership_token = True

    locked_position_subquery = (
        select(
            IDXLockedPosition.token_address.label("token_address"),
            func.sum(IDXLockedPosition.value).label("locked"),
        )
        .where(IDXLockedPosition.account_address == account_address)
        .group_by(IDXLockedPosition.token_address)
        .subquery("sub_locked_position")
    )
    coupon_consumption_subquery = (
        select(
            IDXConsumeCoupon.token_address.label("token_address"),
            sum_(IDXConsumeCoupon.amount).label("used"),
        )
        .where(IDXConsumeCoupon.account_address == account_address)
        .group_by(IDXConsumeCoupon.token_address)
        .subquery("sub_coupon_consumption")
    )

    position_selects: list[Any] = []

    if include_bond_token:
        position_selects.append(
            select(
                Listing.id.label("listing_id"),
                Listing.token_address.label("token_address"),
                literal(TokenType.IbetStraightBond.value).label("token_type"),
                func.coalesce(IDXPosition.balance, 0).label("balance"),
                func.coalesce(IDXPosition.pending_transfer, 0).label(
                    "pending_transfer"
                ),
                func.coalesce(IDXPosition.exchange_balance, 0).label(
                    "exchange_balance"
                ),
                func.coalesce(IDXPosition.exchange_commitment, 0).label(
                    "exchange_commitment"
                ),
                func.coalesce(locked_position_subquery.c.locked, 0).label("locked"),
                literal(0).label("used"),
            )
            .join(
                IDXTokenListRegister,
                and_(
                    IDXTokenListRegister.token_address == Listing.token_address,
                    IDXTokenListRegister.token_template
                    == TokenType.IbetStraightBond.value,
                ),
            )
            .join(
                IDXBondToken,
                Listing.token_address == IDXBondToken.token_address,
            )
            .outerjoin(
                IDXPosition,
                and_(
                    IDXPosition.token_address == Listing.token_address,
                    IDXPosition.account_address == account_address,
                ),
            )
            .outerjoin(
                locked_position_subquery,
                Listing.token_address == locked_position_subquery.c.token_address,
            )
            .where(
                or_(
                    IDXPosition.balance != 0,
                    IDXPosition.pending_transfer != 0,
                    IDXPosition.exchange_balance != 0,
                    IDXPosition.exchange_commitment != 0,
                    locked_position_subquery.c.locked != 0,
                )
            )
        )
    if include_share_token:
        position_selects.append(
            select(
                Listing.id.label("listing_id"),
                Listing.token_address.label("token_address"),
                literal(TokenType.IbetShare.value).label("token_type"),
                func.coalesce(IDXPosition.balance, 0).label("balance"),
                func.coalesce(IDXPosition.pending_transfer, 0).label(
                    "pending_transfer"
                ),
                func.coalesce(IDXPosition.exchange_balance, 0).label(
                    "exchange_balance"
                ),
                func.coalesce(IDXPosition.exchange_commitment, 0).label(
                    "exchange_commitment"
                ),
                func.coalesce(locked_position_subquery.c.locked, 0).label("locked"),
                literal(0).label("used"),
            )
            .join(
                IDXTokenListRegister,
                and_(
                    IDXTokenListRegister.token_address == Listing.token_address,
                    IDXTokenListRegister.token_template == TokenType.IbetShare.value,
                ),
            )
            .join(
                IDXShareToken,
                Listing.token_address == IDXShareToken.token_address,
            )
            .outerjoin(
                IDXPosition,
                and_(
                    IDXPosition.token_address == Listing.token_address,
                    IDXPosition.account_address == account_address,
                ),
            )
            .outerjoin(
                locked_position_subquery,
                Listing.token_address == locked_position_subquery.c.token_address,
            )
            .where(
                or_(
                    IDXPosition.balance != 0,
                    IDXPosition.pending_transfer != 0,
                    IDXPosition.exchange_balance != 0,
                    IDXPosition.exchange_commitment != 0,
                    locked_position_subquery.c.locked != 0,
                )
            )
        )
    if include_coupon_token:
        position_selects.append(
            select(
                Listing.id.label("listing_id"),
                Listing.token_address.label("token_address"),
                literal(TokenType.IbetCoupon.value).label("token_type"),
                func.coalesce(IDXPosition.balance, 0).label("balance"),
                func.coalesce(IDXPosition.pending_transfer, 0).label(
                    "pending_transfer"
                ),
                func.coalesce(IDXPosition.exchange_balance, 0).label(
                    "exchange_balance"
                ),
                func.coalesce(IDXPosition.exchange_commitment, 0).label(
                    "exchange_commitment"
                ),
                literal(0).label("locked"),
                func.coalesce(coupon_consumption_subquery.c.used, 0).label("used"),
            )
            .join(
                IDXTokenListRegister,
                and_(
                    IDXTokenListRegister.token_address == Listing.token_address,
                    IDXTokenListRegister.token_template == TokenType.IbetCoupon.value,
                ),
            )
            .join(
                IDXCouponToken,
                Listing.token_address == IDXCouponToken.token_address,
            )
            .outerjoin(
                IDXPosition,
                and_(
                    IDXPosition.token_address == Listing.token_address,
                    IDXPosition.account_address == account_address,
                ),
            )
            .outerjoin(
                coupon_consumption_subquery,
                Listing.token_address == coupon_consumption_subquery.c.token_address,
            )
            .where(
                or_(
                    IDXPosition.balance != 0,
                    IDXPosition.pending_transfer != 0,
                    IDXPosition.exchange_balance != 0,
                    IDXPosition.exchange_commitment != 0,
                    coupon_consumption_subquery.c.used != 0,
                )
            )
        )
    if include_membership_token:
        position_selects.append(
            select(
                Listing.id.label("listing_id"),
                Listing.token_address.label("token_address"),
                literal(TokenType.IbetMembership.value).label("token_type"),
                func.coalesce(IDXPosition.balance, 0).label("balance"),
                func.coalesce(IDXPosition.pending_transfer, 0).label(
                    "pending_transfer"
                ),
                func.coalesce(IDXPosition.exchange_balance, 0).label(
                    "exchange_balance"
                ),
                func.coalesce(IDXPosition.exchange_commitment, 0).label(
                    "exchange_commitment"
                ),
                literal(0).label("locked"),
                literal(0).label("used"),
            )
            .join(
                IDXTokenListRegister,
                and_(
                    IDXTokenListRegister.token_address == Listing.token_address,
                    IDXTokenListRegister.token_template
                    == TokenType.IbetMembership.value,
                ),
            )
            .join(
                IDXMembershipToken,
                Listing.token_address == IDXMembershipToken.token_address,
            )
            .outerjoin(
                IDXPosition,
                and_(
                    IDXPosition.token_address == Listing.token_address,
                    IDXPosition.account_address == account_address,
                ),
            )
            .where(
                or_(
                    IDXPosition.balance != 0,
                    IDXPosition.pending_transfer != 0,
                    IDXPosition.exchange_balance != 0,
                    IDXPosition.exchange_commitment != 0,
                )
            )
        )
    if len(position_selects) == 0:
        data: PositionsResponseDict = {
            "result_set": {
                "count": 0,
                "offset": offset,
                "limit": limit,
                "total": 0,
            },
            "positions": [],
        }
        return json_response({**SuccessResponse.default(), "data": data})

    position_union = union_all(*position_selects).subquery("position_union")
    total = await async_session.scalar(select(func.count()).select_from(position_union))
    count = total

    listing_id_column = type_coerce(position_union.c.listing_id, Integer).label(
        "listing_id"
    )
    stmt = select(
        listing_id_column,
        type_coerce(position_union.c.token_address, String).label("token_address"),
        type_coerce(position_union.c.token_type, String).label("token_type"),
        type_coerce(position_union.c.balance, BigInteger).label("balance"),
        type_coerce(position_union.c.pending_transfer, BigInteger).label(
            "pending_transfer"
        ),
        type_coerce(position_union.c.exchange_balance, BigInteger).label(
            "exchange_balance"
        ),
        type_coerce(position_union.c.exchange_commitment, BigInteger).label(
            "exchange_commitment"
        ),
        type_coerce(position_union.c.locked, BigInteger).label("locked"),
        type_coerce(position_union.c.used, BigInteger).label("used"),
    ).order_by(listing_id_column)
    if limit is not None:
        stmt = stmt.limit(limit)
    if offset is not None:
        stmt = stmt.offset(offset)

    position_rows = (await async_session.execute(stmt)).tuples().all()

    bond_addresses = [
        token_address
        for _, token_address, token_type, *_ in position_rows
        if token_type == TokenType.IbetStraightBond.value
    ]
    share_addresses = [
        token_address
        for _, token_address, token_type, *_ in position_rows
        if token_type == TokenType.IbetShare.value
    ]
    coupon_addresses = [
        token_address
        for _, token_address, token_type, *_ in position_rows
        if token_type == TokenType.IbetCoupon.value
    ]
    membership_addresses = [
        token_address
        for _, token_address, token_type, *_ in position_rows
        if token_type == TokenType.IbetMembership.value
    ]

    bond_token_map: dict[str, IDXBondToken] = {}
    if len(bond_addresses) > 0:
        bond_token_map = {
            token.token_address: token
            for token in (
                await async_session.scalars(
                    select(IDXBondToken).where(
                        IDXBondToken.token_address.in_(bond_addresses)
                    )
                )
            ).all()
        }
    share_token_map: dict[str, IDXShareToken] = {}
    if len(share_addresses) > 0:
        share_token_map = {
            token.token_address: token
            for token in (
                await async_session.scalars(
                    select(IDXShareToken).where(
                        IDXShareToken.token_address.in_(share_addresses)
                    )
                )
            ).all()
        }
    coupon_token_map: dict[str, IDXCouponToken] = {}
    if len(coupon_addresses) > 0:
        coupon_token_map = {
            token.token_address: token
            for token in (
                await async_session.scalars(
                    select(IDXCouponToken).where(
                        IDXCouponToken.token_address.in_(coupon_addresses)
                    )
                )
            ).all()
        }
    membership_token_map: dict[str, IDXMembershipToken] = {}
    if len(membership_addresses) > 0:
        membership_token_map = {
            token.token_address: token
            for token in (
                await async_session.scalars(
                    select(IDXMembershipToken).where(
                        IDXMembershipToken.token_address.in_(membership_addresses)
                    )
                )
            ).all()
        }

    positions: list[PositionDataDict] = []
    for (
        _,
        token_address,
        token_type,
        balance,
        pending_transfer,
        exchange_balance,
        exchange_commitment,
        locked,
        used,
    ) in position_rows:
        if token_type == TokenType.IbetStraightBond.value:
            token = bond_token_map[token_address]
            positions.append(
                {
                    "balance": balance,
                    "pending_transfer": pending_transfer,
                    "exchange_balance": exchange_balance,
                    "exchange_commitment": exchange_commitment,
                    "locked": locked,
                    "token": BondToken.from_model(token).to_dict(),
                }
            )
        elif token_type == TokenType.IbetShare.value:
            token = share_token_map[token_address]
            positions.append(
                {
                    "balance": balance,
                    "pending_transfer": pending_transfer,
                    "exchange_balance": exchange_balance,
                    "exchange_commitment": exchange_commitment,
                    "locked": locked,
                    "token": ShareToken.from_model(token).to_dict(),
                }
            )
        elif token_type == TokenType.IbetCoupon.value:
            token = coupon_token_map[token_address]
            positions.append(
                {
                    "balance": balance,
                    "exchange_balance": exchange_balance,
                    "exchange_commitment": exchange_commitment,
                    "used": used,
                    "token": CouponToken.from_model(token).to_dict(),
                }
            )
        else:
            token = membership_token_map[token_address]
            positions.append(
                {
                    "balance": balance,
                    "exchange_balance": exchange_balance,
                    "exchange_commitment": exchange_commitment,
                    "token": MembershipToken.from_model(token).to_dict(),
                }
            )

    data: PositionsResponseDict = {
        "result_set": {
            "count": count,
            "offset": offset,
            "limit": limit,
            "total": total,
        },
        "positions": positions,
    }
    return json_response({**SuccessResponse.default(), "data": data})
