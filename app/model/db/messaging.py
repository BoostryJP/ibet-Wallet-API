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

from collections.abc import Callable
from enum import StrEnum
from typing import override

from sqlalchemy import BigInteger, Enum, LargeBinary, String, Text, func
from sqlalchemy.dialects.mysql import LONGBLOB
from sqlalchemy.engine import Dialect
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql.elements import BindParameter, ColumnElement

from app.model.db.base import Base, enum_values


class _MySQLAttachmentBlob(LONGBLOB):
    @override
    def bind_expression(self, bindvalue: BindParameter[bytes]) -> ColumnElement[bytes]:
        return func.unhex(bindvalue, type_=self)

    @override
    def bind_processor(self, dialect: Dialect) -> Callable[..., str | None]:
        def process(value: bytes | None) -> str | None:
            return value.hex() if value is not None else None

        return process

    @override
    def literal_processor(self, dialect: Dialect) -> Callable[..., str]:
        def process(value: bytes) -> str:
            return f"'{value.hex()}'"

        return process


class MailStatus(StrEnum):
    PENDING = "pending"
    FAILED = "failed"


class Mail(Base):
    """
    Email message
    """

    __tablename__ = "mail"

    # unique id
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    # delivery status
    status: Mapped[MailStatus] = mapped_column(
        Enum(
            MailStatus,
            native_enum=False,
            length=20,
            values_callable=enum_values,
        ),
        default=MailStatus.PENDING,
        server_default=MailStatus.PENDING.value,
        index=True,
        nullable=False,
    )
    # to email address
    to_email: Mapped[str] = mapped_column(String(256), nullable=False)
    # subject
    subject: Mapped[str] = mapped_column(String(100), nullable=False)
    # plain text mail content
    text_content: Mapped[str] = mapped_column(Text, nullable=False)
    # html mail content
    html_content: Mapped[str] = mapped_column(Text, nullable=False)
    # file name
    file_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # file content
    file_content: Mapped[bytes | None] = mapped_column(
        LargeBinary().with_variant(_MySQLAttachmentBlob(), "mysql"), nullable=True
    )


class ChatWebhook(Base):
    """
    Chat webhook message
    """

    __tablename__ = "chat_webhook"

    # unique id
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    # html mail content
    message: Mapped[str] = mapped_column(Text, nullable=False)
