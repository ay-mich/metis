"""Kafka topic identity metadata for aiokafka, whose built-in schema ends at v5."""

from collections.abc import Collection
from io import BytesIO
from uuid import UUID

from aiokafka.protocol.abstract import AbstractType
from aiokafka.protocol.api import Request, RequestStruct, Response
from aiokafka.protocol.types import (
    Boolean,
    CompactArray,
    CompactString,
    Int16,
    Int32,
    Schema,
)

type TopicIdentity = tuple[str, UUID]


class _UUID(AbstractType[UUID]):
    @classmethod
    def encode(cls, value: UUID) -> bytes:
        return value.bytes

    @classmethod
    def decode(cls, data: BytesIO) -> UUID:
        return UUID(bytes=data.read(16))


_STRING = CompactString("utf-8")
_PARTITION = Schema(
    ("error_code", Int16), ("partition_index", Int32), ("leader_id", Int32), ("leader_epoch", Int32),
    ("replicas", CompactArray(Int32)), ("isr", CompactArray(Int32)), ("offline", CompactArray(Int32)),
    tagged_fields=(),
)
_BROKER = Schema(("id", Int32), ("host", _STRING), ("port", Int32), ("rack", _STRING), tagged_fields=())
_TOPIC = Schema(
    ("error_code", Int16), ("name", _STRING), ("topic_id", _UUID), ("is_internal", Boolean),
    ("partitions", CompactArray(_PARTITION)), ("authorized_operations", Int32),
    tagged_fields=(),
)


class _MetadataResponseV10(Response):
    API_KEY = 3
    API_VERSION = 10
    SCHEMA = Schema(
        ("throttle_time_ms", Int32), ("brokers", CompactArray(_BROKER)), ("cluster_id", _STRING),
        ("controller_id", Int32), ("topics", CompactArray(_TOPIC)), ("authorized_operations", Int32),
        tagged_fields=(),
    )


class _MetadataRequestV10(RequestStruct):
    API_KEY = 3
    API_VERSION = 10
    RESPONSE_TYPE = _MetadataResponseV10
    SCHEMA = Schema(
        ("topics", CompactArray(Schema(("topic_id", _UUID), ("name", _STRING), tagged_fields=()))),
        ("allow_auto_topic_creation", Boolean), ("include_cluster_operations", Boolean),
        ("include_topic_operations", Boolean), tagged_fields=(),
    )


class TopicIdentityRequest(Request[_MetadataRequestV10]):
    API_KEY = 3

    def __init__(self, topics: Collection[str]) -> None:
        self._topics = sorted(topics)

    def build(self, request_struct_class: type[_MetadataRequestV10]) -> _MetadataRequestV10:
        return request_struct_class([(UUID(int=0), name) for name in self._topics], False, False, False)
