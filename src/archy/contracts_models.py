"""The result of one contract, readable without the import-linter wrap.

archy:owns        ContractCheck
archy:mirrored-by ContractCheck -> archy.contracts, archy.contracts_spellings,
                  archy.mcp_payloads
"""

from __future__ import annotations

from pydantic import (
    BaseModel,
    ConfigDict,
    FieldSerializationInfo,
    SerializerFunctionWrapHandler,
    TypeAdapter,
    field_serializer,
)

_SUMMARY_ADAPTER = TypeAdapter(object)


class ContractCheck(BaseModel):
    """One contract's result. `metadata` is the import-linter contract-type-
    specific shape (e.g., `invalid_chains` for ForbiddenContract); kept opaque
    here so the wrap doesn't need to know every contract type's schema."""

    model_config = ConfigDict(frozen=True)

    @field_serializer("metadata", mode="wrap")
    def _serialize_metadata(
        self,
        value: dict[str, object],
        handler: SerializerFunctionWrapHandler,
        info: FieldSerializationInfo,
    ) -> dict[str, object]:
        if info.mode != "python":
            return handler(value)
        if self.contract_type != "AcyclicSiblingsContract":
            return handler(value)
        if "summaries" not in value:
            return handler(value)
        return handler(
            {
                **value,
                "summaries": _SUMMARY_ADAPTER.dump_python(value["summaries"], mode="json"),
            }
        )

    name: str
    contract_type: str
    kept: bool
    metadata: dict[str, object]
    warnings: tuple[str, ...]
    # The `reason` of the archy.yaml `forbid` rule a derived contract came from
    # (#1796). A contract read from an import-linter config has none.
    reason: str = ""
    # Module expressions the contract declares that match no module in the
    # graph. Usually a typo or a pattern written in archy's dialect rather
    # than import-linter's; either way the author believes something is
    # governed that is not.
    unmatched_expressions: tuple[str, ...] = ()
    # True when a whole module-expression field resolved to nothing, so the
    # contract could not have failed whatever the code does. Reporting that
    # as `kept` is #435: "OK" and "not actually checked" are different facts.
    matched_nothing: bool = False
    # Why part of what the contract is about was not looked at (#1939), so a
    # `kept` is not a verification. Also listed in `warnings`.
    unchecked: str = ""
