"""Versioned, source-backed manual obligation events; no model authority."""

from datetime import date
from typing import Annotated, ClassVar, Literal, Self

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

from sb.life_values import instant
from sb.obligation_time import DateDueV1, DueInput, ResolvedDueV1

Identifier = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9:._-]{0,127}$")]
Positive = Annotated[int, Field(ge=1)]
Revision = Annotated[int, Field(ge=0)]
Digest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


def _real_day(value: str) -> str:
    return date.fromisoformat(value).isoformat()


NominalDate = Annotated[str, Field(pattern=r"^\d{4}-\d{2}-\d{2}$"), AfterValidator(_real_day)]
ObligationKind = Literal[
    "created", "accepted", "done", "deferred", "dismissed", "corrected", "deleted", "reopened",
    "cancelled",
]
ObligationStatus = Literal[
    "open", "accepted", "verified_done", "deferred", "dismissed", "deleted", "cancelled"
]


class ObligationSourceV1(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid", frozen=True, strict=True)

    source_id: Annotated[str, Field(min_length=1, max_length=512)]
    event_id: Identifier


class ObligationCriterionV1(BaseModel):
    """The first manual slice verifies a confirmed source-event outcome."""

    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid", frozen=True, strict=True)

    kind: Literal["confirmed_source_status"]
    event_status: Literal["occurred", "cancelled"]


class ObligationEventFields(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid", frozen=True, strict=True)

    event_id: Identifier
    obligation_id: Identifier
    kind: ObligationKind
    actor_id: Identifier
    source: ObligationSourceV1
    expected_revision: Revision
    event_sequence: Positive
    parent_event_id: Identifier | None
    criterion: ObligationCriterionV1 | None = None
    deferred_until: Annotated[str, Field(max_length=64)] | None = None

    @field_validator("deferred_until")
    @classmethod
    def explicit_deferral(cls, value: str | None) -> str | None:
        if value is not None:
            _ = instant(value)
        return value

    @model_validator(mode="after")
    def event_shape(self) -> Self:
        if self.kind == "created":
            if self.expected_revision != 0 or self.event_sequence != 1:
                raise ValueError("initial revision and sequence are invalid")
            if self.parent_event_id is not None or self.criterion is None:
                raise ValueError("creation needs a criterion and no parent")
        elif self.parent_event_id is None:
            raise ValueError("a subsequent event needs its causal parent")
        if self.kind not in {"created", "corrected"} and self.criterion is not None:
            raise ValueError("only creation or correction can set the criterion")
        if (self.kind == "deferred") != (self.deferred_until is not None):
            raise ValueError("only deferral supplies its end")
        return self


class ObligationEventV1(ObligationEventFields):
    schema_version: Literal[1]


class ObligationEventV2(ObligationEventFields):
    schema_version: Literal[2]
    due: DueInput | None = None

    @model_validator(mode="after")
    def due_shape(self) -> Self:
        if self.kind == "created" and self.due is None:
            raise ValueError("scheduled creation needs its explicit due value")
        if self.kind not in {"created", "corrected"} and self.due is not None:
            raise ValueError("only creation or correction can set the due value")
        return self


class OccurrencePlanInputV1(BaseModel):
    """An owner's explicit plan for one nominal date of an existing DATE parent."""

    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid", frozen=True, strict=True)

    profile: Literal["explicit-date-v1"]
    parent_obligation_id: Identifier
    expected_parent_revision: Positive
    nominal_date: NominalDate
    rrule: Annotated[str, Field(min_length=1, max_length=1024)]
    # MCP validates parsed JSON under the model's strict config; a JSON array must
    # still become this immutable tuple. Each item keeps its strict DATE pattern.
    exceptions: Annotated[tuple[NominalDate, ...], Field(max_length=100, strict=False)] = ()


class OccurrenceProofV1(BaseModel):
    """One exact existing actual source revision; a binding is never a completion."""

    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid", frozen=True, strict=True)

    source: ObligationSourceV1
    source_revision: Positive
    raw_digest: Digest
    policy_revision: Annotated[str, Field(min_length=1, max_length=256)]


class OccurrenceShapeError(ValueError):
    """Pydantic reports this V4 contract violation as an invalid event shape."""

    rule: Literal["creation", "edit", "proof"]

    def __init__(self, rule: Literal["creation", "edit", "proof"]) -> None:
        super().__init__("occurrence " + rule + " shape is invalid")
        self.rule = rule


class ObligationEventV4(ObligationEventFields):
    schema_version: Literal[4]
    due: DateDueV1 | None = None
    occurrence: OccurrencePlanInputV1 | None = None
    proof: OccurrenceProofV1 | None = None

    @model_validator(mode="after")
    def occurrence_shape(self) -> Self:
        if (self.kind == "created") != (self.occurrence is not None) or (
            self.kind == "created" and self.due is None
        ):
            raise OccurrenceShapeError("creation")
        if self.kind not in {"created", "corrected"} and (
            self.due is not None or self.proof is not None
        ):
            raise OccurrenceShapeError("edit")
        if self.proof is not None and self.proof.source == self.source:
            raise OccurrenceShapeError("proof")
        return self


class ObligationStateFields(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid", frozen=True, strict=True)

    authority_id: str
    obligation_id: Identifier
    source: ObligationSourceV1
    scopes: tuple[str, ...]
    source_policy_revision: str
    criterion: ObligationCriterionV1
    state: ObligationStatus
    revision: Positive
    event_sequence: Positive
    last_event_id: Identifier
    last_actor_id: Identifier
    deferred_until: str | None
    verified_source_revision: Positive | None
    verified_source_digest: str | None


class ObligationStateV1(ObligationStateFields):
    schema_version: Literal[1]


class ObligationStateV2(ObligationStateFields):
    schema_version: Literal[2]
    due: DueInput
    resolved_due: ResolvedDueV1


class OccurrencePlanV1(BaseModel):
    """Accepted plan provenance; it is not an occurred fact or verified work."""

    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid", frozen=True, strict=True)

    profile: Literal["explicit-date-v1"]
    parent_obligation_id: Identifier
    parent_revision: Positive
    nominal_date: NominalDate
    rrule: str
    exceptions: tuple[NominalDate, ...]
    anchor_date: NominalDate
    anchor_timezone: str
    plan_source_revision: Positive
    plan_source_digest: Digest
    plan_policy_revision: str


class ObligationStateV4(ObligationStateFields):
    schema_version: Literal[4]
    due: DateDueV1
    resolved_due: ResolvedDueV1
    plan: OccurrencePlanV1
    proof: OccurrenceProofV1 | None
    verified_proof: OccurrenceProofV1 | None


class ObligationProposalOriginV1(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid", frozen=True, strict=True)

    source_revision: Positive
    raw_digest: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    source_version: str
    policy_revision: str
    occurred_start: str | None
    field: Literal["title"] = "title"
    span_start: Literal[0] = 0
    span_end: Positive
    span_unit: Literal["unicode_codepoint"] = "unicode_codepoint"
    text: Annotated[str, Field(min_length=1, max_length=4096)]

    @model_validator(mode="after")
    def exact_title_span(self) -> Self:
        if self.span_end != len(self.text):
            raise ValueError("the proposal spans the complete source title")
        return self


class ObligationProposalEventV3(BaseModel):
    """A source assertion is evidence for a proposal, never a commitment."""

    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid", frozen=True, strict=True)

    schema_version: Literal[3] = 3
    kind: Literal["proposed"] = "proposed"
    profile: Literal["typed-task-title-v1"] = "typed-task-title-v1"
    event_id: Identifier
    obligation_id: Identifier
    candidate_obligation_id: Identifier
    actor_id: Identifier
    source: ObligationSourceV1
    expected_revision: Revision
    event_sequence: Positive
    parent_event_id: Identifier | None
    origin: ObligationProposalOriginV1

    @model_validator(mode="after")
    def causal_shape(self) -> Self:
        if self.event_sequence != self.expected_revision + 1:
            raise ValueError("proposal sequence must follow its revision")
        if (self.expected_revision == 0) != (self.parent_event_id is None):
            raise ValueError("proposal updates need their causal parent")
        return self


class ObligationProposalStateV3(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid", frozen=True, strict=True)

    schema_version: Literal[3] = 3
    profile: Literal["typed-task-title-v1"] = "typed-task-title-v1"
    state: Literal["proposed"] = "proposed"
    authority_id: str
    obligation_id: Identifier
    candidate_obligation_id: Identifier
    source: ObligationSourceV1
    scopes: tuple[str, ...]
    source_policy_revision: str
    revision: Positive
    event_sequence: Positive
    last_event_id: Identifier
    last_actor_id: Identifier
    origin: ObligationProposalOriginV1
    criterion: None = None
    deferred_until: None = None
    verified_source_revision: None = None
    verified_source_digest: None = None


type ObligationEvent = Annotated[
    ObligationEventV1 | ObligationEventV2 | ObligationEventV4,
    Field(discriminator="schema_version"),
]
type ObligationJournalEvent = Annotated[
    ObligationEventV1 | ObligationEventV2 | ObligationProposalEventV3 | ObligationEventV4,
    Field(discriminator="schema_version"),
]
type ObligationState = Annotated[
    ObligationStateV1 | ObligationStateV2 | ObligationProposalStateV3 | ObligationStateV4,
    Field(discriminator="schema_version"),
]
