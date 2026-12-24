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

import json
from typing import TYPE_CHECKING

from fastapi import APIRouter, Request

from app import config, log
from app.errors import NotSupportedError
from app.model.schema import ABI
from app.model.schema.base import (
    GenericSuccessResponse,
    Success200MetaModel,
    SuccessResponse,
)
from app.utils.docs_utils import get_routers_responses
from app.utils.fastapi_utils import json_response

LOG = log.get_logger()

router = APIRouter(prefix="/ABI", tags=["abi"])


# GET: /ABI/StraightBond
@router.get(
    "/StraightBond",
    summary="StraightBond ABI",
    operation_id="StraightBondABI",
    response_model=GenericSuccessResponse[ABI],
    responses=get_routers_responses(NotSupportedError),
)
async def get_straight_bond_abi(req: Request):
    """Return the ABI for `IbetStraightBond` bundled with this service.

    Clients can use the ABI to encode calls and signed transactions for this token type.

    Errors:
    - 404 `NotSupportedError` (code 10): straight bond token support is disabled for this service.
    """
    if config.BOND_TOKEN_ENABLED is False:
        raise NotSupportedError(method="GET", url=req.url.path)

    ibet_straightbond_json = json.load(
        open("app/contracts/json/IbetStraightBond.json", "r")
    )
    abi = ibet_straightbond_json["abi"]
    if TYPE_CHECKING:
        _ = GenericSuccessResponse[ABI](
            meta=Success200MetaModel(code=200, message="OK"),
            data=ABI(root=abi),
        )
    return json_response({**SuccessResponse.default(), "data": abi})


# GET: /ABI/Share
@router.get(
    "/Share",
    summary="Share ABI",
    operation_id="ShareABI",
    response_model=GenericSuccessResponse[ABI],
    responses=get_routers_responses(NotSupportedError),
)
async def get_share_abi(req: Request):
    """Return the ABI for `IbetShare` bundled with this service.

    Clients can use the ABI to encode calls and signed transactions for this token type.

    Errors:
    - 404 `NotSupportedError` (code 10): share token support is disabled for this service.
    """
    if config.SHARE_TOKEN_ENABLED is False:
        raise NotSupportedError(method="GET", url=req.url.path)

    ibet_share_json = json.load(open("app/contracts/json/IbetShare.json", "r"))
    abi = ibet_share_json["abi"]
    if TYPE_CHECKING:
        _ = GenericSuccessResponse[ABI](
            meta=Success200MetaModel(code=200, message="OK"),
            data=ABI(root=abi),
        )
    return json_response({**SuccessResponse.default(), "data": abi})


# GET: /ABI/Membership
@router.get(
    "/Membership",
    summary="Membership ABI",
    operation_id="MembershipABI",
    response_model=GenericSuccessResponse[ABI],
    responses=get_routers_responses(NotSupportedError),
)
async def get_membership_abi(req: Request):
    """Return the ABI for `IbetMembership` bundled with this service.

    Clients can use the ABI to encode calls and signed transactions for this token type.

    Errors:
    - 404 `NotSupportedError` (code 10): membership token support is disabled for this service.
    """
    if config.MEMBERSHIP_TOKEN_ENABLED is False:
        raise NotSupportedError(method="GET", url=req.url.path)

    ibet_membership_json = json.load(
        open("app/contracts/json/IbetMembership.json", "r")
    )
    abi = ibet_membership_json["abi"]
    if TYPE_CHECKING:
        _ = GenericSuccessResponse[ABI](
            meta=Success200MetaModel(code=200, message="OK"),
            data=ABI(root=abi),
        )
    return json_response({**SuccessResponse.default(), "data": abi})


# GET: /ABI/Coupon
@router.get(
    "/Coupon",
    summary="Coupon ABI",
    operation_id="CouponABI",
    response_model=GenericSuccessResponse[ABI],
    responses=get_routers_responses(NotSupportedError),
)
async def get_coupon_abi(req: Request):
    """Return the ABI for `IbetCoupon` bundled with this service.

    Clients can use the ABI to encode calls and signed transactions for this token type.

    Errors:
    - 404 `NotSupportedError` (code 10): coupon token support is disabled for this service.
    """
    if config.COUPON_TOKEN_ENABLED is False:
        raise NotSupportedError(method="GET", url=req.url.path)

    ibet_coupon_json = json.load(open("app/contracts/json/IbetCoupon.json", "r"))
    abi = ibet_coupon_json["abi"]
    if TYPE_CHECKING:
        _ = GenericSuccessResponse[ABI](
            meta=Success200MetaModel(code=200, message="OK"),
            data=ABI(root=abi),
        )
    return json_response({**SuccessResponse.default(), "data": abi})
