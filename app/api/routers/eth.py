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

import asyncio
from typing import TYPE_CHECKING, Annotated, Any, cast

import httpx
from eth_account import Account
from eth_utils.address import to_checksum_address
from fastapi import APIRouter, Path, Query
from hexbytes import HexBytes
from rlp import decode
from sqlalchemy import select
from web3.exceptions import ContractLogicError, TimeExhausted, Web3RPCError
from web3.types import BlockIdentifier, TxParams, TxReceipt

from app import config, log
from app.contracts import AsyncContract
from app.database import DBAsyncSession
from app.errors import (
    DataNotExistsError,
    InvalidParameterError,
    ServiceUnavailable,
    SuspendedTokenError,
)
from app.model.db import ExecutableContract, Listing, Node
from app.model.schema import (
    GetTransactionCountQuery,
    JsonRPCRequest,
    SendRawTransactionNoWaitResultDict,
    SendRawTransactionRequest,
    SendRawTransactionResultDict,
    SendRawTransactionsNoWaitResponse,
    SendRawTransactionsResponse,
    TransactionCountResponse,
    WaitForTransactionReceiptQuery,
    WaitForTransactionReceiptResponse,
    WaitForTransactionReceiptResultDict,
)
from app.model.schema.base import (
    GenericSuccessResponse,
    Success200MetaModel,
    SuccessResponse,
)
from app.model.schema.eth import (
    SendRawTransactionFailureResponse,
    SendRawTransactionNoWaitFailureResponse,
    SendRawTransactionNoWaitSuccessResponse,
    SendRawTransactionSuccessResponse,
    WaitForTransactionReceiptFailureResponse,
    WaitForTransactionReceiptSuccessResponse,
)
from app.model.type import EthereumAddress
from app.utils.contract_error_code import error_code_msg
from app.utils.docs_utils import get_routers_responses
from app.utils.fastapi_utils import json_response
from app.utils.web3_utils import AsyncWeb3Wrapper

LOG = log.get_logger()
async_web3 = AsyncWeb3Wrapper()

router = APIRouter(prefix="/Eth", tags=["eth_rpc"])


# POST: /Eth/RPC
@router.post(
    "/RPC",
    summary="Raw JSON-RPC endpoint",
    operation_id="EthereumJsonRpc",
    response_model=GenericSuccessResponse[Any],
    responses=get_routers_responses(InvalidParameterError, ServiceUnavailable),
)
async def ethereum_json_rpc(async_session: DBAsyncSession, data: JsonRPCRequest):
    """Execute a JSON-RPC method with the supplied parameters.

    `data` contains the complete JSON-RPC response, including `jsonrpc="2.0"` and `id=1`.
    Check `data.error` as well as the HTTP status: a node-reported RPC error can be returned with HTTP 200.

    Errors:
    - 400 `InvalidParameterError` (code 88): the request is invalid.
    - 503 `ServiceUnavailable` (code 503): no synchronized node is available or the node cannot be contacted.
    """
    node: Node | None = (
        await async_session.scalars(
            select(Node).where(Node.is_synced == True).order_by(Node.priority).limit(1)
        )
    ).first()

    if node is not None:
        try:
            # TODO: Migrate node.endpoint_uri to NOT NULL and update ORM typing
            assert node.endpoint_uri is not None
            async with httpx.AsyncClient() as client:
                res_data = await client.post(
                    node.endpoint_uri,
                    json={
                        "id": 1,
                        "jsonrpc": "2.0",
                        "method": data.method,
                        "params": data.params,
                    },
                )
        except Exception:
            raise ServiceUnavailable("Unable to connect to web3 provider")
    else:
        raise ServiceUnavailable("No web3 providers available")

    if TYPE_CHECKING:
        _ = GenericSuccessResponse[Any](
            meta=Success200MetaModel(code=200, message="OK"), data=res_data.json()
        )
    return json_response({**SuccessResponse.default(), "data": res_data.json()})


# GET: /Eth/TransactionCount/{eth_address}
@router.get(
    "/TransactionCount/{eth_address}",
    summary="Transaction count for the specified eth_address",
    operation_id="TransactionCount",
    response_model=GenericSuccessResponse[TransactionCountResponse],
    response_model_exclude_unset=True,
    responses=get_routers_responses(InvalidParameterError),
)
async def get_transaction_count(
    eth_address: Annotated[EthereumAddress, Path(description="ethereum address")],
    query: Annotated[GetTransactionCountQuery, Query()],
):
    """Retrieve an account's nonce together with the node gas price and configured chain ID.

    `block_identifier` selects the block state used for the nonce lookup. Use the returned values when preparing a transaction for signing.

    Errors:
    - 400 `InvalidParameterError` (code 88): the address or query is invalid.
    """
    try:
        eth_address = to_checksum_address(eth_address)
    except ValueError:
        raise InvalidParameterError

    block_identifier: BlockIdentifier | None = (
        query.block_identifier.value if query.block_identifier is not None else None
    )
    nonce = await async_web3.eth.get_transaction_count(
        to_checksum_address(eth_address), block_identifier=block_identifier
    )
    gasprice = await async_web3.eth.gas_price
    chainid = config.WEB3_CHAINID

    eth_info = {"nonce": nonce, "gasprice": gasprice, "chainid": chainid}

    if TYPE_CHECKING:
        _ = GenericSuccessResponse[TransactionCountResponse](
            meta=Success200MetaModel(code=200, message="OK"),
            data=TransactionCountResponse(
                nonce=nonce,
                gasprice=gasprice,
                chainid=chainid,
            ),
        )
    return json_response({**SuccessResponse.default(), "data": eth_info})


# POST: /Eth/SendRawTransaction
@router.post(
    "/SendRawTransaction",
    summary="Send signed transaction",
    operation_id="SendRawTransaction",
    response_model=GenericSuccessResponse[SendRawTransactionsResponse],
    response_model_exclude_unset=True,
    responses=get_routers_responses(SuspendedTokenError),
)
async def send_raw_transaction(
    async_session: DBAsyncSession, data: SendRawTransactionRequest
):
    """Submit signed transactions in request order and wait for their receipts.

    The target contract must be permitted by this service, such as a registered token or a shared contract returned by `/NodeInfo`.
    Each result has a one-based `id` corresponding to the input position. Check every result: one transaction can fail while others succeed.

    Per-transaction `status` values:
    - `0`: the transaction could not be submitted or completed successfully. A hash may still be returned, so this status alone does not prove that nothing was submitted.
    - `1`: a successful receipt was received.
    - `2`: no receipt was received before the timeout and execution is not yet confirmed. Check the returned hash with `/Eth/WaitForTransactionReceipt`.
    - `3`: the node rejected the nonce as too low.
    - `4`: the transaction is already known to the node.

    A hash is returned when submission succeeded. Contract reverts may include `error_code` and `error_msg`; these are null if the reason cannot be determined.
    Use `/Eth/WaitForTransactionReceipt` to check a submitted transaction later.

    Errors:
    - 400 `InvalidParameterError` (code 88): the request is invalid.
    - 400 `SuspendedTokenError` (code 20): a listed target token is suspended; the request is rejected before submitting any transaction.
    """
    raw_tx_hex_list = data.raw_tx_hex_list

    # Get TokenList Contract
    list_contract = AsyncContract.get_contract(
        contract_name="TokenList", address=str(config.TOKEN_LIST_CONTRACT_ADDRESS)
    )

    # Check token status
    # NOTE: Check the token status before sending a transaction.
    for raw_tx_hex in raw_tx_hex_list:
        try:
            raw_tx = cast(list[bytes], decode(HexBytes(raw_tx_hex)))  # type: ignore[redundant-cast]
            to_contract_address = to_checksum_address(HexBytes(raw_tx[3]).to_0x_hex())
        except Exception as err:
            LOG.notice(f"RLP decoding failed: {err}")
            continue

        listed_token = (
            await async_session.scalars(
                select(Listing)
                .where(Listing.token_address == to_contract_address)
                .limit(1)
            )
        ).first()
        if listed_token is not None:
            LOG.debug(f"Token Address: {to_contract_address}")
            token_attribute = await AsyncContract.call_function(
                contract=list_contract,
                function_name="getTokenByAddress",
                args=(to_contract_address,),
                default_returns=(config.ZERO_ADDRESS, "", config.ZERO_ADDRESS),
            )
            if token_attribute[1] != "":
                try:
                    token_contract = AsyncContract.get_contract(
                        contract_name=token_attribute[1], address=to_contract_address
                    )
                except Exception as err:
                    LOG.notice(f"Could not get token status: {err}")
                    continue
                if (
                    await AsyncContract.call_function(
                        token_contract, "status", (), True
                    )
                    is False
                ):
                    raise SuspendedTokenError("Token is currently suspended")

    # Shaping ibet tx sending rate
    pending_count = await txpool_pending_count()
    if pending_count <= config.TXPOOL_THRESHOLD_FOR_TX_PAUSE:
        pass
    else:
        for i in range(150):
            await asyncio.sleep(0.1)
            if (await txpool_pending_count()) <= config.TXPOOL_THRESHOLD_FOR_TX_PAUSE:
                break
            else:
                continue

    # Send transaction
    result: list[SendRawTransactionResultDict] = []
    for i, raw_tx_hex in enumerate(raw_tx_hex_list):
        # Get the contract address of the execution target.
        try:
            raw_tx = cast(list[bytes], decode(HexBytes(raw_tx_hex)))  # type: ignore[redundant-cast]
            to_contract_address = to_checksum_address(HexBytes(raw_tx[3]).to_0x_hex())
            LOG.debug(raw_tx)
        except Exception as err:
            result.append({"id": i + 1, "status": 0, "transaction_hash": None})
            LOG.error(f"RLP decoding failed: {err}")
            continue

        # Check that contract is executable
        executable_contract = (
            await async_session.scalars(
                select(ExecutableContract)
                .where(ExecutableContract.contract_address == to_contract_address)
                .limit(1)
            )
        ).first()
        if executable_contract is None:
            # If it is not a default contract, return error status.
            if (
                to_contract_address != config.PERSONAL_INFO_CONTRACT_ADDRESS
                and to_contract_address != config.IBET_ESCROW_CONTRACT_ADDRESS
                and to_contract_address
                != config.IBET_SECURITY_TOKEN_DVP_CONTRACT_ADDRESS
                and to_contract_address
                != config.IBET_SECURITY_TOKEN_ESCROW_CONTRACT_ADDRESS
                and to_contract_address != config.E2E_MESSAGING_CONTRACT_ADDRESS
            ):
                result.append({"id": i + 1, "status": 0, "transaction_hash": None})
                LOG.error("Not executable")
                continue

        # Send raw transaction
        try:
            tx_hash = await async_web3.eth.send_raw_transaction(HexBytes(raw_tx_hex))
        except Web3RPCError as err:
            error_msg = err.message
            if "nonce too low" in error_msg:
                result.append({"id": i + 1, "status": 3, "transaction_hash": None})
                LOG.warning(f"Sent transaction nonce is too low: {err}")
            elif "already known" in error_msg:
                result.append({"id": i + 1, "status": 4, "transaction_hash": None})
                LOG.warning(f"Sent transaction has been already known: {err}")
            else:
                result.append({"id": i + 1, "status": 0, "transaction_hash": None})
                LOG.error(f"Send transaction failed: {err}")
            continue
        except Exception as err:
            result.append({"id": i + 1, "status": 0, "transaction_hash": None})
            LOG.error(f"Send transaction failed: {err}")
            continue

        # Handling a transaction execution result
        try:
            tx = await async_web3.eth.wait_for_transaction_receipt(
                tx_hash,
                timeout=config.TRANSACTION_WAIT_TIMEOUT,
                poll_latency=config.TRANSACTION_WAIT_POLL_LATENCY,
            )
            if tx["status"] == 0:
                # inspect reason of transaction fail
                err_msg = await inspect_tx_failure(tx_hash, tx["blockNumber"])
                if err_msg is None:
                    code, message = None, None
                else:
                    code, message = error_code_msg(err_msg)
                result.append(
                    {
                        "id": i + 1,
                        "status": 0,
                        "transaction_hash": tx_hash.to_0x_hex(),
                        "error_code": code,
                        "error_msg": message,
                    }
                )
                LOG.notice(
                    f"Contract revert detected: code: {str(code)} message: {message}"
                )
                continue
        except TimeExhausted as time_exhausted_err:
            status = 2  # execution success (pending transaction)

            # Transactions that are not promoted to pending and remain in the queued state
            # will return an error status.
            try:
                from_address = Account.recover_transaction(raw_tx_hex)
            except Exception as err:
                result.append(
                    {"id": i + 1, "status": 0, "transaction_hash": tx_hash.to_0x_hex()}
                )
                LOG.error(f"get sender address from signed transaction failed: {err}")
                continue
            raw_tx_nonce = HexBytes(raw_tx[0]).to_0x_hex()
            nonce = int("0x0" if raw_tx_nonce == "0x" else raw_tx_nonce, 16)
            txpool_inspect = await async_web3.geth.txpool.inspect()
            queued_pool = txpool_inspect.get("queued", {})
            if from_address in queued_pool:
                if str(nonce) in queued_pool[from_address]:
                    status = 0  # execution failure

            result.append(
                {"id": i + 1, "status": status, "transaction_hash": tx_hash.to_0x_hex()}
            )
            LOG.notice(f"Transaction receipt timeout: {time_exhausted_err}")
            continue
        except Exception as err:
            result.append(
                {"id": i + 1, "status": 0, "transaction_hash": tx_hash.to_0x_hex()}
            )
            LOG.error(f"Transaction failed: {err}")
            continue

        result.append(
            {
                "id": i + 1,
                "status": 1,
                "transaction_hash": tx_hash.to_0x_hex(),
            }
        )

    if TYPE_CHECKING:
        _ = GenericSuccessResponse[SendRawTransactionsResponse](
            meta=Success200MetaModel(code=200, message="OK"),
            data=SendRawTransactionsResponse(
                root=[
                    (
                        SendRawTransactionFailureResponse(
                            id=entry["id"],
                            status=entry["status"],
                            transaction_hash=entry["transaction_hash"],
                            error_code=(
                                entry["error_code"] if "error_code" in entry else None
                            ),
                            error_msg=(
                                entry["error_msg"] if "error_msg" in entry else None
                            ),
                        )
                        if entry["status"] == 0
                        else SendRawTransactionSuccessResponse(
                            id=entry["id"],
                            status=entry["status"],
                            transaction_hash=entry["transaction_hash"],
                        )
                    )
                    for entry in result
                ]
            ),
        )
    return json_response({**SuccessResponse.default(), "data": result})


# POST: /Eth/SendRawTransactionNoWait
@router.post(
    "/SendRawTransactionNoWait",
    summary="Send signed transaction",
    operation_id="SendRawTransactionNoWait",
    response_model=GenericSuccessResponse[SendRawTransactionsNoWaitResponse],
    response_model_exclude_unset=True,
    responses=get_routers_responses(SuspendedTokenError),
)
async def send_raw_transaction_no_wait(
    async_session: DBAsyncSession, data: SendRawTransactionRequest
):
    """Submit signed transactions in request order without waiting for receipts.

    The target contract must be permitted by this service, such as a registered token or a shared contract returned by `/NodeInfo`.
    Each result has a one-based `id` corresponding to the input position. Check every result: one submission can fail while others succeed.
    `status=1` means the node accepted the transaction, not that execution succeeded.
    `status=0` indicates decoding, permission, or submission failure; `3` means the nonce is too low, and `4` means the transaction is already known.
    A transaction hash may be omitted or null on failure.

    Use `/Eth/WaitForTransactionReceipt` with a returned hash to check execution.

    Errors:
    - 400 `InvalidParameterError` (code 88): the request is invalid.
    - 400 `SuspendedTokenError` (code 20): a listed target token is suspended; the request is rejected before submitting any transaction.
    """
    raw_tx_hex_list = data.raw_tx_hex_list

    # Get TokenList Contract
    list_contract = AsyncContract.get_contract(
        contract_name="TokenList", address=str(config.TOKEN_LIST_CONTRACT_ADDRESS)
    )

    # Check token status
    # NOTE: Check the token status before sending a transaction.
    for raw_tx_hex in raw_tx_hex_list:
        try:
            raw_tx = cast(list[bytes], decode(HexBytes(raw_tx_hex)))  # type: ignore[redundant-cast]
            to_contract_address = to_checksum_address(HexBytes(raw_tx[3]).to_0x_hex())
        except Exception as err:
            LOG.notice(f"RLP decoding failed: {err}")
            continue

        listed_token = (
            await async_session.scalars(
                select(Listing)
                .where(Listing.token_address == to_contract_address)
                .limit(1)
            )
        ).first()

        if listed_token is not None:
            LOG.debug(f"Token Address: {to_contract_address}")
            token_attribute = await AsyncContract.call_function(
                contract=list_contract,
                function_name="getTokenByAddress",
                args=(to_contract_address,),
                default_returns=(config.ZERO_ADDRESS, "", config.ZERO_ADDRESS),
            )
            if token_attribute[1] != "":
                try:
                    token_contract = AsyncContract.get_contract(
                        contract_name=token_attribute[1], address=to_contract_address
                    )
                except Exception as err:
                    LOG.notice(f"Could not get token status: {err}")
                    continue
                if (
                    await AsyncContract.call_function(
                        token_contract, "status", (), True
                    )
                    is False
                ):
                    raise SuspendedTokenError("Token is currently suspended")

    # Shaping ibet tx sending rate
    pending_count = await txpool_pending_count()
    if pending_count <= config.TXPOOL_THRESHOLD_FOR_TX_PAUSE:
        pass
    else:
        for i in range(150):
            await asyncio.sleep(0.1)
            if (await txpool_pending_count()) <= config.TXPOOL_THRESHOLD_FOR_TX_PAUSE:
                break
            else:
                continue

    # Send transaction
    result: list[SendRawTransactionNoWaitResultDict] = []
    for i, raw_tx_hex in enumerate(raw_tx_hex_list):
        # Get the contract address of the execution target.
        try:
            raw_tx = cast(list[bytes], decode(HexBytes(raw_tx_hex)))  # type: ignore[redundant-cast]
            to_contract_address = to_checksum_address(HexBytes(raw_tx[3]).to_0x_hex())
            LOG.debug(raw_tx)
        except Exception as err:
            result.append({"id": i + 1, "status": 0})
            LOG.error(f"RLP decoding failed: {err}")
            continue

        # Check that contract is executable
        executable_contract = (
            await async_session.scalars(
                select(ExecutableContract)
                .where(ExecutableContract.contract_address == to_contract_address)
                .limit(1)
            )
        ).first()
        if executable_contract is None:
            # If it is not a default contract, return error status.
            if (
                to_contract_address != config.PERSONAL_INFO_CONTRACT_ADDRESS
                and to_contract_address != config.IBET_ESCROW_CONTRACT_ADDRESS
                and to_contract_address
                != config.IBET_SECURITY_TOKEN_DVP_CONTRACT_ADDRESS
                and to_contract_address
                != config.IBET_SECURITY_TOKEN_ESCROW_CONTRACT_ADDRESS
                and to_contract_address != config.E2E_MESSAGING_CONTRACT_ADDRESS
            ):
                result.append({"id": i + 1, "status": 0})
                LOG.error("Not executable")
                continue

        # Send raw transaction
        try:
            transaction_hash = await async_web3.eth.send_raw_transaction(
                HexBytes(raw_tx_hex)
            )
        except Web3RPCError as err:
            error_msg = err.message
            if "nonce too low" in error_msg:
                result.append({"id": i + 1, "status": 3, "transaction_hash": None})
                LOG.warning(f"Sent transaction nonce is too low: {err}")
            elif "already known" in error_msg:
                result.append({"id": i + 1, "status": 4, "transaction_hash": None})
                LOG.warning(f"Sent transaction has been already known: {err}")
            else:
                result.append({"id": i + 1, "status": 0, "transaction_hash": None})
                LOG.error(f"Send transaction failed: {err}")
            continue
        except Exception as err:
            result.append({"id": i + 1, "status": 0, "transaction_hash": None})
            LOG.error(f"Send transaction failed: {err}")
            continue

        result.append(
            {"id": i + 1, "status": 1, "transaction_hash": transaction_hash.to_0x_hex()}
        )

    if TYPE_CHECKING:
        _ = GenericSuccessResponse[SendRawTransactionsNoWaitResponse](
            meta=Success200MetaModel(code=200, message="OK"),
            data=SendRawTransactionsNoWaitResponse(
                root=[
                    (
                        SendRawTransactionNoWaitFailureResponse(
                            id=entry["id"],
                            status=entry["status"],
                            transaction_hash=(
                                entry["transaction_hash"]
                                if "transaction_hash" in entry
                                else None
                            ),
                        )
                        if entry["status"] == 0
                        else SendRawTransactionNoWaitSuccessResponse(
                            id=entry["id"],
                            status=entry["status"],
                            transaction_hash=entry["transaction_hash"],
                        )
                    )
                    for entry in result
                ]
            ),
        )
    return json_response({**SuccessResponse.default(), "data": result})


# GET: /Eth/WaitForTransactionReceipt
@router.get(
    "/WaitForTransactionReceipt",
    summary="Wait for Transaction Receipt",
    operation_id="WaitForTransactionReceipt",
    response_model=GenericSuccessResponse[WaitForTransactionReceiptResponse],
    response_model_exclude_unset=True,
    responses=get_routers_responses(DataNotExistsError),
)
async def wait_for_transaction_receipt(
    query: Annotated[WaitForTransactionReceiptQuery, Query()],
):
    """Wait up to `timeout` seconds for a submitted transaction's receipt.

    `status=1` indicates successful execution. A mined revert returns HTTP 200 with `status=0` and optional contract error details, which are null if the reason cannot be determined.

    Errors:
    - 400 `InvalidParameterError` (code 88): the query is invalid.
    - 404 `DataNotExistsError` (code 30): no receipt is obtained before the timeout. This does not establish that the transaction failed; clients may retry.
    """
    transaction_hash = query.transaction_hash
    timeout = query.timeout

    result: WaitForTransactionReceiptResultDict = {"status": 1}
    # Watch transaction receipt for given timeout duration.
    try:
        tx_hash = HexBytes(transaction_hash)
        tx: TxReceipt = await async_web3.eth.wait_for_transaction_receipt(
            transaction_hash=tx_hash, timeout=timeout
        )
        if tx["status"] == 0:
            # Inspect reason of transaction fail.
            err_msg = await inspect_tx_failure(tx_hash, tx["blockNumber"])
            if err_msg is None:
                code, message = None, None
            else:
                code, message = error_code_msg(err_msg)
            result = {"status": 0, "error_code": code, "error_msg": message}
        else:
            result = {"status": 1}
    except TimeExhausted:
        raise DataNotExistsError

    if TYPE_CHECKING:
        _ = GenericSuccessResponse[WaitForTransactionReceiptResponse](
            meta=Success200MetaModel(code=200, message="OK"),
            data=(
                WaitForTransactionReceiptFailureResponse(
                    status=result["status"],
                    error_code=result["error_code"],
                    error_msg=result["error_msg"],
                )
                if result["status"] == 0
                else WaitForTransactionReceiptSuccessResponse(
                    status=result["status"],
                )
            ),
        )
    return json_response({**SuccessResponse.default(), "data": result})


async def inspect_tx_failure(
    tx_hash: HexBytes, block_number: BlockIdentifier
) -> str | None:
    try:
        tx = await AsyncContract.get_transaction(tx_hash, block_number)
    except Exception as exc:
        LOG.warning(
            "Failed to get transaction for revert inspection: "
            f"transaction_hash={tx_hash.to_0x_hex()} "
            f"block_number={block_number} error={exc}"
        )
        return None
    if tx is None:
        return None

    tx_to = tx.get("to")
    tx_from = tx.get("from")
    tx_value = tx.get("value")
    tx_input = tx.get("input")
    tx_block_number = tx.get("blockNumber")
    if not isinstance(tx_to, str):
        return None
    if not isinstance(tx_from, str):
        return None
    if not isinstance(tx_value, int):
        return None
    if not isinstance(tx_input, (str, bytes, bytearray, HexBytes)):
        return None
    if not isinstance(tx_block_number, int):
        return None
    tx_data: str | bytes
    if isinstance(tx_input, str):
        tx_data = tx_input
    else:
        tx_data = bytes(tx_input)

    replay_tx: TxParams = {
        "to": tx_to,
        "from": tx_from,
        "value": tx_value,
        "data": tx_data,
    }

    # replay the transaction locally:
    try:
        await async_web3.eth.call(replay_tx, tx_block_number - 1)
    except ContractLogicError as exc:
        if len(exc.args) == 0:
            LOG.warning(
                "Failed to inspect transaction revert: "
                f"transaction_hash={tx_hash.to_0x_hex()} "
                f"block_number={block_number} error={exc}"
            )
            return None
        error = exc.args[0]
        if isinstance(error, str) and len(error.split("execution reverted: ")) == 2:
            msg = error.split("execution reverted: ")[1]
        else:
            msg = error
        return str(msg)
    except Exception as exc:
        LOG.warning(
            "Failed to replay transaction revert: "
            f"transaction_hash={tx_hash.to_0x_hex()} "
            f"block_number={block_number} error={exc}"
        )
        return None

    LOG.warning(
        "Transaction replay unexpectedly succeeded: "
        f"transaction_hash={tx_hash.to_0x_hex()} "
        f"block_number={block_number}"
    )
    return None


async def txpool_pending_count() -> int:
    txpool_status = await async_web3.geth.txpool.status()
    txpool_pending = txpool_status.get("pending", "0x0")
    pending_count = (
        int(txpool_pending, 16) if isinstance(txpool_pending, str) else txpool_pending
    )
    return pending_count
