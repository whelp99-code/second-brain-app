from __future__ import annotations

import re
import sys
from datetime import (
    date,
    datetime,
    time
)
from decimal import Decimal
from enum import Enum
from typing import (
    Any,
    ClassVar,
    Literal,
    Optional,
    Union
)

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    RootModel,
    SerializationInfo,
    SerializerFunctionWrapHandler,
    field_validator,
    model_serializer
)


metamodel_version = "1.12.0"
version = "0.2.0-draft"


class ConfiguredBaseModel(BaseModel):
    model_config = ConfigDict(
        serialize_by_alias = True,
        validate_by_name = True,
        validate_assignment = True,
        validate_default = True,
        extra = "forbid",
        arbitrary_types_allowed = True,
        use_enum_values = True,
        strict = False,
    )





class LinkMLMeta(RootModel):
    root: dict[str, Any] = {}
    model_config = ConfigDict(frozen=True)

    def __getattr__(self, key:str):
        return getattr(self.root, key)

    def __getitem__(self, key:str):
        return self.root[key]

    def __setitem__(self, key:str, value):
        self.root[key] = value

    def __contains__(self, key:str) -> bool:
        return key in self.root


linkml_meta = LinkMLMeta({'comments': ['정적 초안이다. 설치·LinkML 실행 검증·DB·운영 SB·설정·권한·배포 변경을 하지 않았다.',
                  '기준 SB commit은 03c1f875196e21a76fd08b4d974645763c5ab1b6. 코드와 테스트 '
                  '존재를 확인했지만 이번 작업에서 실행·운영 활성화를 검증하지 않았다.',
                  '기존 native entity kind 6종과 relation kind 6종을 변경하지 않는다. 확장 후보를 현재 '
                  'SB native 입력에 넣지 않는다.',
                  '기존 event/revision/raw_digest/source identity와 journal evidence를 '
                  '보존한다. 논리 ID나 별도 Evidence/Decision 저장소를 새로 발급해야 한다는 뜻이 아니다.',
                  'SB 접두 클래스는 코드에서 읽은 조회용 표현이다. 원래 JSON schema, runtime 입력, 저장 '
                  'journal은 서로 다르며 이 YAML이 그 쓰기 계약을 대체하지 않는다.',
                  'nullable wire 필드는 이 읽기용 초안에서 optional로 표시된다. null/생략의 동일한 재직렬화나 '
                  'round-trip은 검증하지 않았다.',
                  'company라는 entity kind는 회사 namespace나 접근 허가가 아니다. Life source '
                  'policy와 회사 workspace/SourceAccess/서명된 operation·삭제 fence는 서로 다른 '
                  '경계다.',
                  'LogicalRelationIntent는 v0.1.1의 업무 의미를 매핑 검토하는 목록이다. 새로운 SB '
                  'relation kind 25개를 추가한다는 제안이 아니다.',
                  '기존 relation의 supports/contradicts/supersedes는 지지·모순·대체 관계의 기록이며 '
                  '사실 확정·갈등 해결·이전 이벤트 자동 삭제를 뜻하지 않는다.',
                  'example.org 네임스페이스는 문서용 placeholder다. 실제 원본 ID·고객 데이터·비밀값은 포함하지 '
                  '않는다.'],
     'default_prefix': 'draft',
     'default_range': 'string',
     'description': 'SB 03c1f875 기존 대상 6종·관계 6종·LifeEvent/TextDecision/Journal을 먼저 '
                    '재사용하는 읽기용 모델. 기존 구현의 정적 표현과 업무 의미 확장 후보를 구분한다. 새 저장소·별도 '
                    'DB·native enum 변경·권한 변경을 전제하지 않는다. 전체 고객·자료를 대상으로 하며 특정 사건에 '
                    '제한하지 않는다.',
     'id': 'https://example.org/blro-sb-first-ontology-draft',
     'imports': ['linkml:types'],
     'name': 'blro_sb_first_ontology_draft',
     'prefixes': {'draft': {'prefix_prefix': 'draft',
                            'prefix_reference': 'https://example.org/blro-ontology-draft/'},
                  'linkml': {'prefix_prefix': 'linkml',
                             'prefix_reference': 'https://w3id.org/linkml/'}},
     'source_file': '/workspace/shared/ontology_linkml_sb_first_v0.2.0/ontology-sb-first-draft.yaml',
     'subsets': {'compatibility_metadata': {'description': '범위와 대응 상태를 기록하는 설계 '
                                                           '메타데이터. 실제 adapter 미구현.',
                                            'from_schema': 'https://example.org/blro-sb-first-ontology-draft',
                                            'name': 'compatibility_metadata'},
                 'conditional_extension': {'description': '기존 필드로 부족한 의미만 추가할 후보. '
                                                          '미구현/미검증이며 채택·native '
                                                          'schema 확장 승인은 별도.',
                                           'from_schema': 'https://example.org/blro-sb-first-ontology-draft',
                                           'name': 'conditional_extension'},
                 'logical_reuse_view': {'description': '기존 SB/연결 원본에 대한 업무 의미 표현. '
                                                       '새 저장 레코드 생성을 요구하지 않음.',
                                        'from_schema': 'https://example.org/blro-sb-first-ontology-draft',
                                        'name': 'logical_reuse_view'},
                 'sb_existing_read_projection': {'description': '기존 코드/저장 계약의 선택된 '
                                                                '읽기 전용 표현. native '
                                                                '쓰기 계약 대체 아님.',
                                                 'from_schema': 'https://example.org/blro-sb-first-ontology-draft',
                                                 'name': 'sb_existing_read_projection'}},
     'title': 'SB 기존 모델 우선 전체 정보 연결 논리 초안'} )

class RecordState(str, Enum):
    draft = "draft"
    published = "published"
    quarantined = "quarantined"
    superseded = "superseded"
    withdrawn = "withdrawn"


class AccessReview(str, Enum):
    unverified = "unverified"
    checked = "checked"
    restricted = "restricted"
    withdrawn = "withdrawn"


class IdentityState(str, Enum):
    candidate = "candidate"
    verified = "verified"
    unresolved = "unresolved"
    retired = "retired"


class ReviewState(str, Enum):
    proposed = "proposed"
    accepted = "accepted"
    rejected = "rejected"
    unresolved = "unresolved"
    withdrawn = "withdrawn"


class ValidityState(str, Enum):
    unknown = "unknown"
    """
    업무 유효기간을 모른다. 빈 시작·끝을 무한대로 해석하지 않는다.
    """
    bounded = "bounded"
    """
    시작과 끝이 알려진 구간.
    """
    open_start = "open_start"
    """
    시작이 열린 것으로 확인된 구간. 단순 결측과 다르다.
    """
    open_end = "open_end"
    """
    종료가 열린 것으로 확인된 구간. 단순 결측과 다르다.
    """
    unbounded = "unbounded"
    """
    업무상 양쪽이 열린 것으로 확인된 구간.
    """
    partial = "partial"
    """
    일부 시점만 확인돼 구간 확정 불가.
    """


class AuthorityState(str, Enum):
    unresolved = "unresolved"
    proposed = "proposed"
    approved = "approved"
    rejected = "rejected"
    revoked = "revoked"


class VersionBasis(str, Enum):
    provider_revision = "provider_revision"
    capture_hash = "capture_hash"
    unresolved = "unresolved"


class SourceRole(str, Enum):
    original = "original"
    working_copy = "working_copy"
    approved_copy = "approved_copy"
    sent_copy = "sent_copy"
    conversion = "conversion"
    derived_summary = "derived_summary"
    unknown = "unknown"


class EvidenceState(str, Enum):
    unverified = "unverified"
    source_checked = "source_checked"
    readback_verified = "readback_verified"
    inaccessible = "inaccessible"
    invalidated = "invalidated"


class ClaimState(str, Enum):
    unchecked = "unchecked"
    supported = "supported"
    conflicting = "conflicting"
    refuted = "refuted"
    unresolved = "unresolved"
    stale = "stale"


class MatchMethod(str, Enum):
    authoritative_key_candidate = "authoritative_key_candidate"
    rule_candidate = "rule_candidate"
    probabilistic_candidate = "probabilistic_candidate"
    llm_candidate = "llm_candidate"
    human_crosswalk = "human_crosswalk"


class WorkState(str, Enum):
    new = "new"
    active = "active"
    waiting = "waiting"
    done = "done"
    cancelled = "cancelled"
    unknown = "unknown"


class VerificationState(str, Enum):
    unverified = "unverified"
    reported = "reported"
    source_checked = "source_checked"
    execution_verified = "execution_verified"
    failed = "failed"
    limited = "limited"


class AssetKind(str, Enum):
    physical = "physical"
    virtual = "virtual"
    license_instance = "license_instance"
    other = "other"
    unknown = "unknown"


class ProductKind(str, Enum):
    hardware = "hardware"
    software = "software"
    license = "license"
    service = "service"
    maintenance = "maintenance"
    expense = "expense"
    other = "other"
    unknown = "unknown"


class ProjectKind(str, Enum):
    delivery = "delivery"
    internal = "internal"
    customer_program = "customer_program"
    other = "other"
    unknown = "unknown"


class QuoteDirection(str, Enum):
    customer_offer = "customer_offer"
    vendor_offer = "vendor_offer"
    unknown = "unknown"


class QuoteState(str, Enum):
    draft = "draft"
    review = "review"
    approved = "approved"
    sent = "sent"
    accepted = "accepted"
    rejected = "rejected"
    superseded = "superseded"
    unknown = "unknown"


class MessageKind(str, Enum):
    email = "email"
    slack = "slack"
    teams = "teams"
    other = "other"
    unknown = "unknown"


class IncidentState(str, Enum):
    suspected = "suspected"
    open = "open"
    mitigating = "mitigating"
    resolved = "resolved"
    closed = "closed"
    unknown = "unknown"


class DecisionKind(str, Enum):
    choice = "choice"
    approval = "approval"
    rejection = "rejection"
    retraction = "retraction"
    deferral = "deferral"
    unknown = "unknown"


class DecisionState(str, Enum):
    proposed = "proposed"
    issued = "issued"
    superseded = "superseded"
    retracted = "retracted"
    unresolved = "unresolved"


class RationaleState(str, Enum):
    source_explicit = "source_explicit"
    confirmed_later = "confirmed_later"
    not_recorded = "not_recorded"
    unknown = "unknown"


class ActorKind(str, Enum):
    human = "human"
    ai = "ai"
    service = "service"
    unknown = "unknown"


class ExecutionState(str, Enum):
    requested = "requested"
    running = "running"
    succeeded = "succeeded"
    failed = "failed"
    partial = "partial"
    unknown = "unknown"


class KnowledgeState(str, Enum):
    candidate = "candidate"
    reviewing = "reviewing"
    usable = "usable"
    review_required = "review_required"
    superseded = "superseded"


class SBEntityKind(str, Enum):
    person = "person"
    company = "company"
    project = "project"
    place = "place"
    event = "event"
    decision = "decision"


class SBRelationKind(str, Enum):
    participated_in = "participated_in"
    works_on = "works_on"
    located_at = "located_at"
    supports = "supports"
    contradicts = "contradicts"
    supersedes = "supersedes"


class SBEventStatus(str, Enum):
    planned = "planned"
    occurred = "occurred"
    cancelled = "cancelled"
    unknown = "unknown"


class SBEvidenceLevel(str, Enum):
    observed = "observed"
    inferred = "inferred"
    user_asserted = "user_asserted"


class SBReviewState(str, Enum):
    unreviewed = "unreviewed"
    confirmed = "confirmed"
    rejected = "rejected"
    disputed = "disputed"


class SBRelationEvidenceLevel(str, Enum):
    user_asserted = "user_asserted"
    inferred = "inferred"


class SBRelationState(str, Enum):
    candidate = "candidate"
    asserted = "asserted"


class SBSensitivity(str, Enum):
    public = "public"
    personal = "personal"
    sensitive = "sensitive"
    restricted = "restricted"


class SBExternalProcessing(str, Enum):
    local_only = "local_only"
    explicitly_allowed = "explicitly_allowed"


class SBTimePrecision(str, Enum):
    exact = "exact"
    minute = "minute"
    day = "day"
    range = "range"
    unknown = "unknown"


class SBValueStatus(str, Enum):
    observed = "observed"
    missing = "missing"
    unavailable = "unavailable"
    not_applicable = "not_applicable"


class SBTextDecisionState(str, Enum):
    recorded = "recorded"
    corrected = "corrected"
    cancelled = "cancelled"


class SBTextDecisionScope(str, Enum):
    personal = "personal"
    company = "company"
    unknown = "unknown"


class SBTextDecisionBasis(str, Enum):
    quoted = "quoted"
    inferred = "inferred"


class SBEventType(str, Enum):
    mail_message = "mail_message"
    document_saved = "document_saved"
    ai_conversation = "ai_conversation"
    audio_transcript = "audio_transcript"
    note_saved = "note_saved"
    link_saved = "link_saved"
    calendar_event = "calendar_event"
    call_recording_imported = "call_recording_imported"
    audio_saved = "audio_saved"
    photo_saved = "photo_saved"
    location_point = "location_point"
    location_visit = "location_visit"
    location_trip = "location_trip"
    health_sample = "health_sample"
    health_deleted = "health_deleted"
    decision = "decision"
    task_started = "task_started"
    activity_started = "activity_started"
    task_completed = "task_completed"
    question_answer = "question_answer"


class SBReuseState(str, Enum):
    native_direct = "native_direct"
    native_semantic_refinement = "native_semantic_refinement"
    native_event_view = "native_event_view"
    partial_existing = "partial_existing"
    extension_candidate = "extension_candidate"
    unresolved = "unresolved"


class RelationRepresentation(str, Enum):
    existing_sb_journal = "existing_sb_journal"
    proposed_native_mapping = "proposed_native_mapping"
    unmapped_business_intent = "unmapped_business_intent"


class LogicalRelationIntent(str, Enum):
    organization_operates_site = "organization_operates_site"
    """
    Customer -> Site. 운영 조직과 위치. 소유 관계를 함의하지 않음. Endpoint 규칙은 문서 계약이며 현재 validator로 집행하지 않았다. 미지원 native enum을 추가하지 않는다. 현재 6종에 대응 불가하면 미매핑 후보로 남긴다.
    """
    organization_owns_asset = "organization_owns_asset"
    """
    Customer -> Asset. 소유 조직. 설치 장소·운영자와 구분. Endpoint 규칙은 문서 계약이며 현재 validator로 집행하지 않았다. 미지원 native enum을 추가하지 않는다. 현재 6종에 대응 불가하면 미매핑 후보로 남긴다.
    """
    asset_installed_at_site = "asset_installed_at_site"
    """
    Asset -> Site. 시간에 따른 설치·배치. 이동 전 관계를 덮어쓰지 않음. Endpoint 규칙은 문서 계약이며 현재 validator로 집행하지 않았다. 미지원 native enum을 추가하지 않는다. 현재 6종에 대응 불가하면 미매핑 후보로 남긴다.
    """
    asset_instance_of_product = "asset_instance_of_product"
    """
    Asset -> Product. 장비/라이선스 인스턴스와 카탈로그 모델을 구분. Endpoint 규칙은 문서 계약이며 현재 validator로 집행하지 않았다. 미지원 native enum을 추가하지 않는다. 현재 6종에 대응 불가하면 미매핑 후보로 남긴다.
    """
    organization_participates_in_project = "organization_participates_in_project"
    """
    Customer -> Project. 고객·최종고객·공급사·협력사 등의 role 필수. Endpoint 규칙은 문서 계약이며 현재 validator로 집행하지 않았다. 미지원 native enum을 추가하지 않는다. 현재 6종에 대응 불가하면 미매핑 후보로 남긴다.
    """
    project_has_quote = "project_has_quote"
    """
    Project -> Quote. 프로젝트에 해당하는 견적. 이름 유사도만으로 확정하지 않음. Endpoint 규칙은 문서 계약이며 현재 validator로 집행하지 않았다. 미지원 native enum을 추가하지 않는다. 현재 6종에 대응 불가하면 미매핑 후보로 남긴다.
    """
    quote_represented_by_document = "quote_represented_by_document"
    """
    Quote -> Document. 특정 견적 버전의 작업/승인/발송 문서 역할을 role로 구별. Endpoint 규칙은 문서 계약이며 현재 validator로 집행하지 않았다. 미지원 native enum을 추가하지 않는다. 현재 6종에 대응 불가하면 미매핑 후보로 남긴다.
    """
    document_attached_to_message = "document_attached_to_message"
    """
    Document -> Message. 첨부 관계. 문서 승인이나 발송 성공을 별도로 검증. Endpoint 규칙은 문서 계약이며 현재 validator로 집행하지 않았다. 미지원 native enum을 추가하지 않는다. 현재 6종에 대응 불가하면 미매핑 후보로 남긴다.
    """
    message_replies_to_message = "message_replies_to_message"
    """
    Message -> Message. 원본 메시지 간 회신. 스레드 전체를 하나의 메시지로 합치지 않음. Endpoint 규칙은 문서 계약이며 현재 validator로 집행하지 않았다. 미지원 native enum을 추가하지 않는다. 현재 6종에 대응 불가하면 미매핑 후보로 남긴다.
    """
    message_mentions_entity = "message_mentions_entity"
    """
    Message -> BusinessEntity. 단순 언급. 요청·승인·동일 실체를 함의하지 않음. Endpoint 규칙은 문서 계약이며 현재 validator로 집행하지 않았다. 미지원 native enum을 추가하지 않는다. 현재 6종에 대응 불가하면 미매핑 후보로 남긴다.
    """
    actor_authored_message = "actor_authored_message"
    """
    Actor -> Message. 인증된 발신 주체. 인용된 발언의 화자와 구분. Endpoint 규칙은 문서 계약이며 현재 validator로 집행하지 않았다. 미지원 native enum을 추가하지 않는다. 현재 6종에 대응 불가하면 미매핑 후보로 남긴다.
    """
    actor_affiliated_with_organization = "actor_affiliated_with_organization"
    """
    Actor -> Customer. 소속/고용/외부 연락 관계를 role과 유효기간으로 구별. Endpoint 규칙은 문서 계약이며 현재 validator로 집행하지 않았다. 미지원 native enum을 추가하지 않는다. 현재 6종에 대응 불가하면 미매핑 후보로 남긴다.
    """
    task_assigned_to_actor = "task_assigned_to_actor"
    """
    Task -> Actor. 대상별 담당 역할. 로그인 권한이나 승인 권한을 부여하지 않음. Endpoint 규칙은 문서 계약이며 현재 validator로 집행하지 않았다. 미지원 native enum을 추가하지 않는다. 현재 6종에 대응 불가하면 미매핑 후보로 남긴다.
    """
    case_has_task = "case_has_task"
    """
    Case -> Task. 판단 범위와 수행 행동의 관계. Endpoint 규칙은 문서 계약이며 현재 validator로 집행하지 않았다. 미지원 native enum을 추가하지 않는다. 현재 6종에 대응 불가하면 미매핑 후보로 남긴다.
    """
    case_has_decision = "case_has_decision"
    """
    Case -> Decision. 한 결정이 복수 Case에 연결될 수 있음. Endpoint 규칙은 문서 계약이며 현재 validator로 집행하지 않았다. 미지원 native enum을 추가하지 않는다. 현재 6종에 대응 불가하면 미매핑 후보로 남긴다.
    """
    incident_affects_entity = "incident_affects_entity"
    """
    Incident -> BusinessEntity. 관측된 영향 대상. 원인이라는 뜻은 아님. Endpoint 규칙은 문서 계약이며 현재 validator로 집행하지 않았다. 미지원 native enum을 추가하지 않는다. 현재 6종에 대응 불가하면 미매핑 후보로 남긴다.
    """
    task_responds_to_incident = "task_responds_to_incident"
    """
    Task -> Incident. 장애 대응 행동. 업무 완료와 장애 해결 검증은 별개. Endpoint 규칙은 문서 계약이며 현재 validator로 집행하지 않았다. 미지원 native enum을 추가하지 않는다. 현재 6종에 대응 불가하면 미매핑 후보로 남긴다.
    """
    decision_applies_to_entity = "decision_applies_to_entity"
    """
    Decision -> BusinessEntity. 결정의 대상 및 적용 범위. 조건·제외 범위는 Decision에 보존. Endpoint 규칙은 문서 계약이며 현재 validator로 집행하지 않았다. 미지원 native enum을 추가하지 않는다. 현재 6종에 대응 불가하면 미매핑 후보로 남긴다.
    """
    decision_authorizes_action_type = "decision_authorizes_action_type"
    """
    Decision -> ActionType. 결정에 명시된 실행 유형과 범위. 실행 시점 권한을 별도 확인. Endpoint 규칙은 문서 계약이며 현재 validator로 집행하지 않았다. 미지원 native enum을 추가하지 않는다. 현재 6종에 대응 불가하면 미매핑 후보로 남긴다.
    """
    execution_implements_decision = "execution_implements_decision"
    """
    ActionExecution -> Decision. 실행과 의도/승인을 연결. 실행 성공이 승인 범위 충족을 증명하지 않음. Endpoint 규칙은 문서 계약이며 현재 validator로 집행하지 않았다. 미지원 native enum을 추가하지 않는다. 현재 6종에 대응 불가하면 미매핑 후보로 남긴다.
    """
    execution_produces_evidence = "execution_produces_evidence"
    """
    ActionExecution -> Evidence. 영수증·로그·재조회 등 결과 근거. Endpoint 규칙은 문서 계약이며 현재 validator로 집행하지 않았다. 미지원 native enum을 추가하지 않는다. 현재 6종에 대응 불가하면 미매핑 후보로 남긴다.
    """
    site_part_of_site = "site_part_of_site"
    """
    Site -> Site. 거점의 공간상 포함. 주소 문자열로 자동 추론하지 않음. Endpoint 규칙은 문서 계약이며 현재 validator로 집행하지 않았다. 미지원 native enum을 추가하지 않는다. 현재 6종에 대응 불가하면 미매핑 후보로 남긴다.
    """
    record_derived_from_record = "record_derived_from_record"
    """
    Record -> Record. 원본과 변환·추출·요약의 파생 관계. 원본 역할을 대체하지 않음. Endpoint 규칙은 문서 계약이며 현재 validator로 집행하지 않았다. 미지원 native enum을 추가하지 않는다. 현재 6종에 대응 불가하면 미매핑 후보로 남긴다.
    """
    record_supersedes_record = "record_supersedes_record"
    """
    Record -> Record. 대체 대상과 범위를 명시. 시간·철회·후속 수정 충돌을 별도 검증. Endpoint 규칙은 문서 계약이며 현재 validator로 집행하지 않았다. 미지원 native enum을 추가하지 않는다. 현재 6종에 대응 불가하면 미매핑 후보로 남긴다.
    """
    record_relates_to_external_source = "record_relates_to_external_source"
    """
    Record -> SourceObject. 계약·발주·거래·engagement 등 미모델링 원본과의 의미 보존 참조. 동일 실체 매핑 아님. Endpoint 규칙은 문서 계약이며 현재 validator로 집행하지 않았다. 미지원 native enum을 추가하지 않는다. 현재 6종에 대응 불가하면 미매핑 후보로 남긴다.
    """



class SBEntityRef(ConfiguredBaseModel):
    """
    EntityRefV1의 읽기용 값 객체. 독립 entity master table을 뜻하지 않는다. source별 namespace는 별도 보존.
    """
    linkml_meta: ClassVar[LinkMLMeta] = LinkMLMeta({'from_schema': 'https://example.org/blro-sb-first-ontology-draft',
         'in_subset': ['sb_existing_read_projection']})

    entity_id: str = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['SBEntityRef']} })
    kind: SBEntityKind = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['SBEntityRef', 'SBRelationJournalProjection']} })
    label: str = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['SBEntityRef', 'Record']} })


class SBEvidenceRef(ConfiguredBaseModel):
    """
    Journal evidence의 기존 고정 참조. event_id만으로 축약하면 revision/digest/policy 검증을 잃는다.
    """
    linkml_meta: ClassVar[LinkMLMeta] = LinkMLMeta({'from_schema': 'https://example.org/blro-sb-first-ontology-draft',
         'in_subset': ['sb_existing_read_projection']})

    event_id: str = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['SBEvidenceRef', 'SBLifeEventProjection']} })
    revision: int = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['SBEvidenceRef',
                       'SBLifeEventProjection',
                       'SBRelationJournalProjection',
                       'SBTextDecisionProjection']} })
    raw_digest: str = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['SBEvidenceRef', 'SBLifeEventProjection']} })
    source_id: str = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['SBEvidenceRef',
                       'SBLifeEventProjection',
                       'SBSourcePolicyProjection']} })
    policy_revision: str = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['SBEvidenceRef',
                       'SBLifeEventProjection',
                       'SBSourcePolicyProjection']} })


class SBLifeEventProjection(ConfiguredBaseModel):
    """
    LifeEventV1 주요 필드의 읽기용 표현. event_type=decision이어도 자동 inventory kind는 event다. decision EntityRef와 같지 않다. value/unit/attachments 등 전체 wire 재현 목적은 아니다.
    """
    linkml_meta: ClassVar[LinkMLMeta] = LinkMLMeta({'from_schema': 'https://example.org/blro-sb-first-ontology-draft',
         'in_subset': ['sb_existing_read_projection'],
         'unique_keys': {'event_revision': {'unique_key_name': 'event_revision',
                                            'unique_key_slots': ['event_id',
                                                                 'revision']}}})

    event_id: str = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['SBEvidenceRef', 'SBLifeEventProjection']} })
    source_id: str = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['SBEvidenceRef',
                       'SBLifeEventProjection',
                       'SBSourcePolicyProjection']} })
    source_item_id: str = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['SBLifeEventProjection']} })
    source_version: str = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['SBLifeEventProjection']} })
    title: str = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['SBLifeEventProjection']} })
    body: str = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['SBLifeEventProjection', 'SBRelationJournalProjection']} })
    recorded_at: str = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['SBLifeEventProjection',
                       'SBRelationJournalProjection',
                       'Record']} })
    timezone: str = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['SBLifeEventProjection']} })
    raw_digest: str = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['SBEvidenceRef', 'SBLifeEventProjection']} })
    policy_revision: str = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['SBEvidenceRef',
                       'SBLifeEventProjection',
                       'SBSourcePolicyProjection']} })
    schema_version: int = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['SBLifeEventProjection']} })
    revision: int = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['SBEvidenceRef',
                       'SBLifeEventProjection',
                       'SBRelationJournalProjection',
                       'SBTextDecisionProjection']} })
    event_type: SBEventType = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['SBLifeEventProjection']} })
    event_status: SBEventStatus = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['SBLifeEventProjection']} })
    evidence_level: SBEvidenceLevel = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['SBLifeEventProjection', 'SBRelationBody']} })
    review_state: SBReviewState = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['SBLifeEventProjection', 'Assertion']} })
    occurred_start: Optional[str] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['SBLifeEventProjection']} })
    occurred_end: Optional[str] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['SBLifeEventProjection']} })
    observed_at: Optional[str] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['SBLifeEventProjection', 'Assertion', 'SourceVersion']} })
    time_precision: SBTimePrecision = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['SBLifeEventProjection']} })
    valid_from: Optional[str] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['SBLifeEventProjection',
                       'SBRelationBody',
                       'Assertion',
                       'Quote',
                       'Decision']} })
    valid_until: Optional[str] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['SBLifeEventProjection',
                       'SBRelationBody',
                       'Assertion',
                       'Quote',
                       'Decision']} })
    entities: Optional[list[SBEntityRef]] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['SBLifeEventProjection']} })
    scopes: list[str] = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['SBLifeEventProjection',
                       'SBRelationJournalProjection',
                       'SBSourcePolicyProjection']} })
    sensitivity: SBSensitivity = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['SBLifeEventProjection', 'SBSourcePolicyProjection']} })
    external_processing: SBExternalProcessing = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['SBLifeEventProjection', 'SBSourcePolicyProjection']} })
    retention_days: int = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['SBLifeEventProjection', 'SBSourcePolicyProjection']} })
    change_reason: Optional[str] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['SBLifeEventProjection']} })
    confidence: Optional[Decimal] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['SBLifeEventProjection']} })
    value_status: Optional[SBValueStatus] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['SBLifeEventProjection']} })


class SBRelationBody(ConfiguredBaseModel):
    """
    life_relations.add가 실제 journal body에 저장하는 형태. 입력 kind는 여기서 relation_kind가 된다.
    """
    linkml_meta: ClassVar[LinkMLMeta] = LinkMLMeta({'from_schema': 'https://example.org/blro-sb-first-ontology-draft',
         'in_subset': ['sb_existing_read_projection']})

    from_id: str = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['SBRelationBody']} })
    to_id: str = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['SBRelationBody']} })
    relation_kind: SBRelationKind = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['SBRelationBody', 'QualifiedRelation']} })
    evidence_level: SBRelationEvidenceLevel = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['SBLifeEventProjection', 'SBRelationBody']} })
    valid_from: Optional[str] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['SBLifeEventProjection',
                       'SBRelationBody',
                       'Assertion',
                       'Quote',
                       'Decision']} })
    valid_until: Optional[str] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['SBLifeEventProjection',
                       'SBRelationBody',
                       'Assertion',
                       'Quote',
                       'Decision']} })
    state: SBRelationState = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['SBRelationBody', 'SBTextDecisionProjection']} })


class SBRelationJournalProjection(ConfiguredBaseModel):
    """
    JournalRow.kind=relation의 조회 표현. idempotency_key에서 object_id가 결정되고 evidence는 body가 아닌 envelope에 고정된다.
    """
    linkml_meta: ClassVar[LinkMLMeta] = LinkMLMeta({'from_schema': 'https://example.org/blro-sb-first-ontology-draft',
         'in_subset': ['sb_existing_read_projection'],
         'unique_keys': {'journal_revision': {'unique_key_name': 'journal_revision',
                                              'unique_key_slots': ['object_id',
                                                                   'revision']}}})

    object_id: str = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['SBRelationJournalProjection']} })
    kind: str = Field(default=..., description="""이 projection은 relation만 대상. 값 제약은 별도 검사 필요.""", json_schema_extra = { "linkml_meta": {'domain_of': ['SBEntityRef', 'SBRelationJournalProjection']} })
    revision: int = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['SBEvidenceRef',
                       'SBLifeEventProjection',
                       'SBRelationJournalProjection',
                       'SBTextDecisionProjection']} })
    body: SBRelationBody = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['SBLifeEventProjection', 'SBRelationJournalProjection']} })
    scopes: list[str] = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['SBLifeEventProjection',
                       'SBRelationJournalProjection',
                       'SBSourcePolicyProjection']} })
    source_ids: list[str] = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['SBRelationJournalProjection']} })
    evidence: list[SBEvidenceRef] = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['SBRelationJournalProjection', 'OntologyDataset']} })
    recorded_at: str = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['SBLifeEventProjection',
                       'SBRelationJournalProjection',
                       'Record']} })


class SBTextDecisionProjection(ConfiguredBaseModel):
    """
    text_decision.TextDecision의 별도 모델. LifeEvent/Decision EntityRef/JournalRow와 동일 식별자라고 가정하지 않는다. 원문 quote·owner·due·scope·revision·취소를 재사용.
    """
    linkml_meta: ClassVar[LinkMLMeta] = LinkMLMeta({'from_schema': 'https://example.org/blro-sb-first-ontology-draft',
         'in_subset': ['sb_existing_read_projection'],
         'unique_keys': {'decision_revision': {'unique_key_name': 'decision_revision',
                                               'unique_key_slots': ['identity',
                                                                    'revision']}}})

    identity: str = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['SBTextDecisionProjection']} })
    revision: int = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['SBEvidenceRef',
                       'SBLifeEventProjection',
                       'SBRelationJournalProjection',
                       'SBTextDecisionProjection']} })
    state: SBTextDecisionState = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['SBRelationBody', 'SBTextDecisionProjection']} })
    quote: str = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['SBTextDecisionProjection']} })
    owner: str = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['SBTextDecisionProjection']} })
    due: str = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['SBTextDecisionProjection']} })
    scope: SBTextDecisionScope = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['SBTextDecisionProjection']} })
    basis: SBTextDecisionBasis = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['SBTextDecisionProjection']} })
    prior_quote: Optional[str] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['SBTextDecisionProjection']} })


class SBSourcePolicyProjection(ConfiguredBaseModel):
    """
    operator SourcePolicyV1의 읽기용 메타데이터. 문서 입력이 권한을 부여하는 모델이 아니며 회사 SourceAccess와 별개.
    """
    linkml_meta: ClassVar[LinkMLMeta] = LinkMLMeta({'from_schema': 'https://example.org/blro-sb-first-ontology-draft',
         'in_subset': ['sb_existing_read_projection']})

    source_id: str = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['SBEvidenceRef',
                       'SBLifeEventProjection',
                       'SBSourcePolicyProjection']} })
    scopes: list[str] = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['SBLifeEventProjection',
                       'SBRelationJournalProjection',
                       'SBSourcePolicyProjection']} })
    enabled: bool = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['SBSourcePolicyProjection']} })
    allowed_types: list[SBEventType] = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['SBSourcePolicyProjection']} })
    sensitivity: SBSensitivity = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['SBLifeEventProjection', 'SBSourcePolicyProjection']} })
    external_processing: SBExternalProcessing = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['SBLifeEventProjection', 'SBSourcePolicyProjection']} })
    retention_days: int = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['SBLifeEventProjection', 'SBSourcePolicyProjection']} })
    policy_revision: str = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['SBEvidenceRef',
                       'SBLifeEventProjection',
                       'SBSourcePolicyProjection']} })


class SBReuseBinding(ConfiguredBaseModel):
    """
    논리 사전과 기존 SB 대상/이벤트/텍스트 판단/journal의 대응 근거. 구현된 adapter나 쓰기 지시가 아니다. 이름만으로 binding하지 않는다.
    """
    linkml_meta: ClassVar[LinkMLMeta] = LinkMLMeta({'from_schema': 'https://example.org/blro-sb-first-ontology-draft',
         'in_subset': ['compatibility_metadata']})

    reuse_state: SBReuseState = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['SBReuseBinding']} })
    sb_context: str = Field(default=..., description="""승인된 vault/source/workspace 컨텍스트 식별. 서로 다른 저장소 ID를 조용히 합치지 않는다.""", json_schema_extra = { "linkml_meta": {'domain_of': ['SBReuseBinding']} })
    native_entity_id: Optional[str] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['SBReuseBinding']} })
    native_entity_kind: Optional[SBEntityKind] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['SBReuseBinding']} })
    native_event_id: Optional[str] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['SBReuseBinding']} })
    native_event_revision: Optional[int] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['SBReuseBinding']} })
    native_text_decision_identity: Optional[str] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['SBReuseBinding']} })
    native_text_decision_revision: Optional[int] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['SBReuseBinding']} })
    native_journal_object_id: Optional[str] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['SBReuseBinding']} })
    native_journal_revision: Optional[int] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['SBReuseBinding']} })
    mapping_note: str = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['SBReuseBinding', 'QualifiedRelation']} })


class Record(ConfiguredBaseModel):
    """
    식별된 논리 레코드의 공통 기반. 모든 하위형은 ID 하나만 상속한다.
    """
    linkml_meta: ClassVar[LinkMLMeta] = LinkMLMeta({'abstract': True,
         'from_schema': 'https://example.org/blro-sb-first-ontology-draft'})

    id: str = Field(default=..., description="""읽기용 논리 식별자. 기존 SB/원본 ID와 namespace를 먼저 보존한다. 신규 중앙 ID 발급은 요구하거나 승인하지 않는다. 저장소별 ID 충돌 검증은 별도.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    label: Optional[str] = Field(default=None, description="""표시명. 동일성 키나 접근 권한 근거가 아니다.""", json_schema_extra = { "linkml_meta": {'domain_of': ['SBEntityRef', 'Record']} })
    record_state: RecordState = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    recorded_at: datetime  = Field(default=..., description="""이 레코드가 등록부에 기록된 시각. 결정·효력·원문 수정·관측 시각과 다름. 이것만으로 등록부 버전 이력/이중 시간 모델이 구현된 것은 아님.""", json_schema_extra = { "linkml_meta": {'domain_of': ['SBLifeEventProjection',
                       'SBRelationJournalProjection',
                       'Record']} })
    access_review: AccessReview = Field(default=..., description="""검토 상태 메타데이터. checked 자체가 ACL 집행이나 영구 접근 허용을 뜻하지 않음.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    access_policy_refs: Optional[list[str]] = Field(default=None, description="""실제 정책/ACL 판정 근거 참조. 이 필드만으로 권한을 집행하지 않음.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    authority_assignment_refs: Optional[list[str]] = Field(default=None, description="""필드별 권위 후보/승인 참조. 없으면 정본 미확정.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })


class BusinessEntity(Record):
    """
    업무 대상. SourceObject·SourceVersion과 동일하지 않다.
    """
    linkml_meta: ClassVar[LinkMLMeta] = LinkMLMeta({'abstract': True,
         'from_schema': 'https://example.org/blro-sb-first-ontology-draft'})

    identity_state: IdentityState = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['BusinessEntity']} })
    sb_reuse_bindings: Optional[list[SBReuseBinding]] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['BusinessEntity']} })
    id: str = Field(default=..., description="""읽기용 논리 식별자. 기존 SB/원본 ID와 namespace를 먼저 보존한다. 신규 중앙 ID 발급은 요구하거나 승인하지 않는다. 저장소별 ID 충돌 검증은 별도.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    label: Optional[str] = Field(default=None, description="""표시명. 동일성 키나 접근 권한 근거가 아니다.""", json_schema_extra = { "linkml_meta": {'domain_of': ['SBEntityRef', 'Record']} })
    record_state: RecordState = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    recorded_at: datetime  = Field(default=..., description="""이 레코드가 등록부에 기록된 시각. 결정·효력·원문 수정·관측 시각과 다름. 이것만으로 등록부 버전 이력/이중 시간 모델이 구현된 것은 아님.""", json_schema_extra = { "linkml_meta": {'domain_of': ['SBLifeEventProjection',
                       'SBRelationJournalProjection',
                       'Record']} })
    access_review: AccessReview = Field(default=..., description="""검토 상태 메타데이터. checked 자체가 ACL 집행이나 영구 접근 허용을 뜻하지 않음.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    access_policy_refs: Optional[list[str]] = Field(default=None, description="""실제 정책/ACL 판정 근거 참조. 이 필드만으로 권한을 집행하지 않음.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    authority_assignment_refs: Optional[list[str]] = Field(default=None, description="""필드별 권위 후보/승인 참조. 없으면 정본 미확정.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })


class Assertion(Record):
    """
    출처와 검토 상태를 가진 주장/연결. 동일한 양 끝 사이에 상충하는 여러 기록이 공존할 수 있다.
    """
    linkml_meta: ClassVar[LinkMLMeta] = LinkMLMeta({'abstract': True,
         'from_schema': 'https://example.org/blro-sb-first-ontology-draft',
         'slot_usage': {'evidence_refs': {'minimum_cardinality': 1,
                                          'name': 'evidence_refs',
                                          'required': True}}})

    evidence_refs: list[str] = Field(default=..., description="""이 레코드를 지지하거나 검토하는 근거. 지지/반박 방향은 Claim에서 별도 표시.""", min_length=1, json_schema_extra = { "linkml_meta": {'domain_of': ['Assertion', 'Decision', 'Case', 'QuoteLine', 'KnowledgeItem']} })
    observed_at: datetime  = Field(default=..., description="""기록자가 원문 또는 현상을 관측한 시각. 업무 유효시각과 분리.""", json_schema_extra = { "linkml_meta": {'domain_of': ['SBLifeEventProjection', 'Assertion', 'SourceVersion']} })
    valid_from: Optional[datetime ] = Field(default=None, description="""업무상 유효 시작. 모르면 생략하고 validity_state를 unknown/partial로 둠.""", json_schema_extra = { "linkml_meta": {'domain_of': ['SBLifeEventProjection',
                       'SBRelationBody',
                       'Assertion',
                       'Quote',
                       'Decision']} })
    valid_until: Optional[datetime ] = Field(default=None, description="""업무상 유효 종료. 반개구간 [from, until)을 설계 후보로 제안하며 확정 전 외부 검증 필요.""", json_schema_extra = { "linkml_meta": {'domain_of': ['SBLifeEventProjection',
                       'SBRelationBody',
                       'Assertion',
                       'Quote',
                       'Decision']} })
    validity_state: ValidityState = Field(default=..., description="""추가 업무 의미 후보. native Life valid_from/until=null의 현재 열린 구간 처리와 자동 대응하지 않는다. unknown 구별이 필요한 경우 별도 확장 검증.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Assertion', 'Quote', 'Decision']} })
    review_state: ReviewState = Field(default=..., description="""추가 논리 검토 상태. SB unreviewed/confirmed/rejected/disputed 또는 relation candidate/asserted와 자동 동의어가 아니다.""", json_schema_extra = { "linkml_meta": {'domain_of': ['SBLifeEventProjection', 'Assertion']} })
    reviewed_by_ref: Optional[str] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['Assertion']} })
    reviewed_at: Optional[datetime ] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['Assertion']} })
    id: str = Field(default=..., description="""읽기용 논리 식별자. 기존 SB/원본 ID와 namespace를 먼저 보존한다. 신규 중앙 ID 발급은 요구하거나 승인하지 않는다. 저장소별 ID 충돌 검증은 별도.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    label: Optional[str] = Field(default=None, description="""표시명. 동일성 키나 접근 권한 근거가 아니다.""", json_schema_extra = { "linkml_meta": {'domain_of': ['SBEntityRef', 'Record']} })
    record_state: RecordState = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    recorded_at: datetime  = Field(default=..., description="""이 레코드가 등록부에 기록된 시각. 결정·효력·원문 수정·관측 시각과 다름. 이것만으로 등록부 버전 이력/이중 시간 모델이 구현된 것은 아님.""", json_schema_extra = { "linkml_meta": {'domain_of': ['SBLifeEventProjection',
                       'SBRelationJournalProjection',
                       'Record']} })
    access_review: AccessReview = Field(default=..., description="""검토 상태 메타데이터. checked 자체가 ACL 집행이나 영구 접근 허용을 뜻하지 않음.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    access_policy_refs: Optional[list[str]] = Field(default=None, description="""실제 정책/ACL 판정 근거 참조. 이 필드만으로 권한을 집행하지 않음.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    authority_assignment_refs: Optional[list[str]] = Field(default=None, description="""필드별 권위 후보/승인 참조. 없으면 정본 미확정.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })


class Customer(BusinessEntity):
    """
    사용자 사전의 고객 항목. 조직·거래처를 표현하며 고객/최종고객/공급사 역할은 프로젝트별 관계다. 향후 Organization 명칭으로 바꿀지 미결. cwos_accounts와 Notion 등 기존 ID 대응은 미확정.
    """
    linkml_meta: ClassVar[LinkMLMeta] = LinkMLMeta({'comments': ['company의 고객/거래 조직 세부 표현. 기존 EntityRef를 재사용하고 CRM identity와의 '
                      '동일성은 별도 근거로 확인한다.'],
         'from_schema': 'https://example.org/blro-sb-first-ontology-draft',
         'in_subset': ['logical_reuse_view']})

    organization_kind: Optional[str] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['Customer']} })
    source_business_status: Optional[str] = Field(default=None, description="""원본 상태 토큰. 등록부 상태로 자동 번역하지 않음.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Customer']} })
    identity_state: IdentityState = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['BusinessEntity']} })
    sb_reuse_bindings: Optional[list[SBReuseBinding]] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['BusinessEntity']} })
    id: str = Field(default=..., description="""읽기용 논리 식별자. 기존 SB/원본 ID와 namespace를 먼저 보존한다. 신규 중앙 ID 발급은 요구하거나 승인하지 않는다. 저장소별 ID 충돌 검증은 별도.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    label: Optional[str] = Field(default=None, description="""표시명. 동일성 키나 접근 권한 근거가 아니다.""", json_schema_extra = { "linkml_meta": {'domain_of': ['SBEntityRef', 'Record']} })
    record_state: RecordState = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    recorded_at: datetime  = Field(default=..., description="""이 레코드가 등록부에 기록된 시각. 결정·효력·원문 수정·관측 시각과 다름. 이것만으로 등록부 버전 이력/이중 시간 모델이 구현된 것은 아님.""", json_schema_extra = { "linkml_meta": {'domain_of': ['SBLifeEventProjection',
                       'SBRelationJournalProjection',
                       'Record']} })
    access_review: AccessReview = Field(default=..., description="""검토 상태 메타데이터. checked 자체가 ACL 집행이나 영구 접근 허용을 뜻하지 않음.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    access_policy_refs: Optional[list[str]] = Field(default=None, description="""실제 정책/ACL 판정 근거 참조. 이 필드만으로 권한을 집행하지 않음.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    authority_assignment_refs: Optional[list[str]] = Field(default=None, description="""필드별 권위 후보/승인 참조. 없으면 정본 미확정.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })


class Site(BusinessEntity):
    """
    공장·사무실·데이터센터 등 거점. 독립 원본 ID/정본은 검토한 CRM schema에서 미확인.
    """
    linkml_meta: ClassVar[LinkMLMeta] = LinkMLMeta({'comments': ['place의 업무 세부형 후보. site/거점이라는 새 native kind를 추가하지 않는다. 소유·운영·계층 '
                      '필드는 부족한 경우만 확장한다.'],
         'from_schema': 'https://example.org/blro-sb-first-ontology-draft',
         'in_subset': ['logical_reuse_view']})

    site_kind: Optional[str] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['Site']} })
    location_description: Optional[str] = Field(default=None, description="""필요 최소 위치 설명. 주소/명칭 자체가 ID가 아님.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Site']} })
    identity_state: IdentityState = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['BusinessEntity']} })
    sb_reuse_bindings: Optional[list[SBReuseBinding]] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['BusinessEntity']} })
    id: str = Field(default=..., description="""읽기용 논리 식별자. 기존 SB/원본 ID와 namespace를 먼저 보존한다. 신규 중앙 ID 발급은 요구하거나 승인하지 않는다. 저장소별 ID 충돌 검증은 별도.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    label: Optional[str] = Field(default=None, description="""표시명. 동일성 키나 접근 권한 근거가 아니다.""", json_schema_extra = { "linkml_meta": {'domain_of': ['SBEntityRef', 'Record']} })
    record_state: RecordState = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    recorded_at: datetime  = Field(default=..., description="""이 레코드가 등록부에 기록된 시각. 결정·효력·원문 수정·관측 시각과 다름. 이것만으로 등록부 버전 이력/이중 시간 모델이 구현된 것은 아님.""", json_schema_extra = { "linkml_meta": {'domain_of': ['SBLifeEventProjection',
                       'SBRelationJournalProjection',
                       'Record']} })
    access_review: AccessReview = Field(default=..., description="""검토 상태 메타데이터. checked 자체가 ACL 집행이나 영구 접근 허용을 뜻하지 않음.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    access_policy_refs: Optional[list[str]] = Field(default=None, description="""실제 정책/ACL 판정 근거 참조. 이 필드만으로 권한을 집행하지 않음.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    authority_assignment_refs: Optional[list[str]] = Field(default=None, description="""필드별 권위 후보/승인 참조. 없으면 정본 미확정.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })


class Asset(BusinessEntity):
    """
    설치·운영되는 개별 장비/자산 인스턴스. CRM cwos_assets는 라이선스 인스턴스도 포함하므로 범위 확정 필요.
    """
    linkml_meta: ClassVar[LinkMLMeta] = LinkMLMeta({'comments': ['이 클래스는 현행 SB native type이 아니다. 기존 표현을 재사용한 뒤 실제 질의/업무에서 부족한 필드만 '
                      '추가하는 후보이며 저장/실행 구현을 주장하지 않는다.'],
         'from_schema': 'https://example.org/blro-sb-first-ontology-draft',
         'in_subset': ['conditional_extension']})

    asset_kind: AssetKind = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['Asset']} })
    private_identifier_source_ref: Optional[str] = Field(default=None, description="""일련번호/라이선스 식별 근거 원본 참조. 비밀 라이선스 값을 복사하지 않음.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Asset']} })
    identity_state: IdentityState = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['BusinessEntity']} })
    sb_reuse_bindings: Optional[list[SBReuseBinding]] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['BusinessEntity']} })
    id: str = Field(default=..., description="""읽기용 논리 식별자. 기존 SB/원본 ID와 namespace를 먼저 보존한다. 신규 중앙 ID 발급은 요구하거나 승인하지 않는다. 저장소별 ID 충돌 검증은 별도.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    label: Optional[str] = Field(default=None, description="""표시명. 동일성 키나 접근 권한 근거가 아니다.""", json_schema_extra = { "linkml_meta": {'domain_of': ['SBEntityRef', 'Record']} })
    record_state: RecordState = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    recorded_at: datetime  = Field(default=..., description="""이 레코드가 등록부에 기록된 시각. 결정·효력·원문 수정·관측 시각과 다름. 이것만으로 등록부 버전 이력/이중 시간 모델이 구현된 것은 아님.""", json_schema_extra = { "linkml_meta": {'domain_of': ['SBLifeEventProjection',
                       'SBRelationJournalProjection',
                       'Record']} })
    access_review: AccessReview = Field(default=..., description="""검토 상태 메타데이터. checked 자체가 ACL 집행이나 영구 접근 허용을 뜻하지 않음.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    access_policy_refs: Optional[list[str]] = Field(default=None, description="""실제 정책/ACL 판정 근거 참조. 이 필드만으로 권한을 집행하지 않음.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    authority_assignment_refs: Optional[list[str]] = Field(default=None, description="""필드별 권위 후보/승인 참조. 없으면 정본 미확정.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })


class Product(BusinessEntity):
    """
    제품 모델/SKU/서비스 카탈로그 항목. 설치 인스턴스나 특정 거래 가격과 다름.
    """
    linkml_meta: ClassVar[LinkMLMeta] = LinkMLMeta({'comments': ['이 클래스는 현행 SB native type이 아니다. 기존 표현을 재사용한 뒤 실제 질의/업무에서 부족한 필드만 '
                      '추가하는 후보이며 저장/실행 구현을 주장하지 않는다.'],
         'from_schema': 'https://example.org/blro-sb-first-ontology-draft',
         'in_subset': ['conditional_extension']})

    sku: Optional[str] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['Product']} })
    sku_issuer_scope: Optional[str] = Field(default=None, description="""SKU 발급 주체/워크스페이스. SKU 단독 전역 동일성 가정 금지.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Product']} })
    product_kind: ProductKind = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['Product']} })
    model_revision: Optional[str] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['Product']} })
    identity_state: IdentityState = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['BusinessEntity']} })
    sb_reuse_bindings: Optional[list[SBReuseBinding]] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['BusinessEntity']} })
    id: str = Field(default=..., description="""읽기용 논리 식별자. 기존 SB/원본 ID와 namespace를 먼저 보존한다. 신규 중앙 ID 발급은 요구하거나 승인하지 않는다. 저장소별 ID 충돌 검증은 별도.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    label: Optional[str] = Field(default=None, description="""표시명. 동일성 키나 접근 권한 근거가 아니다.""", json_schema_extra = { "linkml_meta": {'domain_of': ['SBEntityRef', 'Record']} })
    record_state: RecordState = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    recorded_at: datetime  = Field(default=..., description="""이 레코드가 등록부에 기록된 시각. 결정·효력·원문 수정·관측 시각과 다름. 이것만으로 등록부 버전 이력/이중 시간 모델이 구현된 것은 아님.""", json_schema_extra = { "linkml_meta": {'domain_of': ['SBLifeEventProjection',
                       'SBRelationJournalProjection',
                       'Record']} })
    access_review: AccessReview = Field(default=..., description="""검토 상태 메타데이터. checked 자체가 ACL 집행이나 영구 접근 허용을 뜻하지 않음.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    access_policy_refs: Optional[list[str]] = Field(default=None, description="""실제 정책/ACL 판정 근거 참조. 이 필드만으로 권한을 집행하지 않음.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    authority_assignment_refs: Optional[list[str]] = Field(default=None, description="""필드별 권위 후보/승인 참조. 없으면 정본 미확정.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })


class Project(BusinessEntity):
    """
    범위·목표·산출물이 있는 수행 건. cwos_engagements 전체나 JARVIS 실행 프로젝트를 자동으로 같은 타입에 매핑하지 않음.
    """
    linkml_meta: ClassVar[LinkMLMeta] = LinkMLMeta({'comments': ['project를 우선 재사용. CRM engagement/수행 프로젝트/JARVIS 실행 프로젝트의 의미 차이는 '
                      '유지한다.'],
         'from_schema': 'https://example.org/blro-sb-first-ontology-draft',
         'in_subset': ['logical_reuse_view']})

    project_kind: ProjectKind = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['Project']} })
    scope_description: Optional[str] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['Project', 'Quote', 'Decision', 'Case']} })
    source_project_key: Optional[str] = Field(default=None, description="""보조 원본 코드. 반드시 시스템 범위를 함께 보존.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Project']} })
    identity_state: IdentityState = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['BusinessEntity']} })
    sb_reuse_bindings: Optional[list[SBReuseBinding]] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['BusinessEntity']} })
    id: str = Field(default=..., description="""읽기용 논리 식별자. 기존 SB/원본 ID와 namespace를 먼저 보존한다. 신규 중앙 ID 발급은 요구하거나 승인하지 않는다. 저장소별 ID 충돌 검증은 별도.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    label: Optional[str] = Field(default=None, description="""표시명. 동일성 키나 접근 권한 근거가 아니다.""", json_schema_extra = { "linkml_meta": {'domain_of': ['SBEntityRef', 'Record']} })
    record_state: RecordState = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    recorded_at: datetime  = Field(default=..., description="""이 레코드가 등록부에 기록된 시각. 결정·효력·원문 수정·관측 시각과 다름. 이것만으로 등록부 버전 이력/이중 시간 모델이 구현된 것은 아님.""", json_schema_extra = { "linkml_meta": {'domain_of': ['SBLifeEventProjection',
                       'SBRelationJournalProjection',
                       'Record']} })
    access_review: AccessReview = Field(default=..., description="""검토 상태 메타데이터. checked 자체가 ACL 집행이나 영구 접근 허용을 뜻하지 않음.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    access_policy_refs: Optional[list[str]] = Field(default=None, description="""실제 정책/ACL 판정 근거 참조. 이 필드만으로 권한을 집행하지 않음.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    authority_assignment_refs: Optional[list[str]] = Field(default=None, description="""필드별 권위 후보/승인 참조. 없으면 정본 미확정.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })


class Quote(BusinessEntity):
    """
    이번 초안은 Quote 한 객체를 특정 견적 개정본으로 표현하는 안을 제안한다. 수정본은 다른 연결 ID를 쓰고 대체 관계로 잇는다. 기존 원본 quote ID는 SourceObject에 보존한다. 견적 시리즈와 개정본의 운영 ID 정책은 적재 전 확정해야 한다. PDF/시트 Document와 구별한다.
    """
    linkml_meta: ClassVar[LinkMLMeta] = LinkMLMeta({'comments': ['이 클래스는 현행 SB native type이 아니다. 기존 표현을 재사용한 뒤 실제 질의/업무에서 부족한 필드만 '
                      '추가하는 후보이며 저장/실행 구현을 주장하지 않는다.'],
         'from_schema': 'https://example.org/blro-sb-first-ontology-draft',
         'in_subset': ['conditional_extension']})

    valid_from: Optional[datetime ] = Field(default=None, description="""업무상 유효 시작. 모르면 생략하고 validity_state를 unknown/partial로 둠.""", json_schema_extra = { "linkml_meta": {'domain_of': ['SBLifeEventProjection',
                       'SBRelationBody',
                       'Assertion',
                       'Quote',
                       'Decision']} })
    valid_until: Optional[datetime ] = Field(default=None, description="""업무상 유효 종료. 반개구간 [from, until)을 설계 후보로 제안하며 확정 전 외부 검증 필요.""", json_schema_extra = { "linkml_meta": {'domain_of': ['SBLifeEventProjection',
                       'SBRelationBody',
                       'Assertion',
                       'Quote',
                       'Decision']} })
    validity_state: ValidityState = Field(default=..., description="""추가 업무 의미 후보. native Life valid_from/until=null의 현재 열린 구간 처리와 자동 대응하지 않는다. unknown 구별이 필요한 경우 별도 확장 검증.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Assertion', 'Quote', 'Decision']} })
    quote_direction: QuoteDirection = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['Quote']} })
    version_label: Optional[str] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['Quote']} })
    quote_state: QuoteState = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['Quote']} })
    scope_description: Optional[str] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['Project', 'Quote', 'Decision', 'Case']} })
    exclusions: Optional[list[str]] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['Quote', 'Decision']} })
    quote_family_source_ref: Optional[str] = Field(default=None, description="""같은 견적 시리즈의 원본 식별 근거. 시리즈 자체와 특정 개정본을 동일 ID로 합치지 않는다.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Quote']} })
    source_version_ref: Optional[str] = Field(default=None, description="""해당 개정본의 정확한 원본 상태. 근거가 없으면 적재 확정을 보류한다.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Quote', 'Evidence']} })
    identity_state: IdentityState = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['BusinessEntity']} })
    sb_reuse_bindings: Optional[list[SBReuseBinding]] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['BusinessEntity']} })
    id: str = Field(default=..., description="""읽기용 논리 식별자. 기존 SB/원본 ID와 namespace를 먼저 보존한다. 신규 중앙 ID 발급은 요구하거나 승인하지 않는다. 저장소별 ID 충돌 검증은 별도.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    label: Optional[str] = Field(default=None, description="""표시명. 동일성 키나 접근 권한 근거가 아니다.""", json_schema_extra = { "linkml_meta": {'domain_of': ['SBEntityRef', 'Record']} })
    record_state: RecordState = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    recorded_at: datetime  = Field(default=..., description="""이 레코드가 등록부에 기록된 시각. 결정·효력·원문 수정·관측 시각과 다름. 이것만으로 등록부 버전 이력/이중 시간 모델이 구현된 것은 아님.""", json_schema_extra = { "linkml_meta": {'domain_of': ['SBLifeEventProjection',
                       'SBRelationJournalProjection',
                       'Record']} })
    access_review: AccessReview = Field(default=..., description="""검토 상태 메타데이터. checked 자체가 ACL 집행이나 영구 접근 허용을 뜻하지 않음.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    access_policy_refs: Optional[list[str]] = Field(default=None, description="""실제 정책/ACL 판정 근거 참조. 이 필드만으로 권한을 집행하지 않음.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    authority_assignment_refs: Optional[list[str]] = Field(default=None, description="""필드별 권위 후보/승인 참조. 없으면 정본 미확정.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })


class Document(BusinessEntity):
    """
    파일·페이지와 업무상 역할. 작업본·승인본·발송본·변환본·요약본을 구별하고 원본 시스템 ID/버전은 별도 보존.
    """
    linkml_meta: ClassVar[LinkMLMeta] = LinkMLMeta({'comments': ['document_saved 이벤트와 기존 source/page/MemoryRecord를 우선 참조. 독립 '
                      'document entity kind는 현재 6종에 없다. 저장 이벤트와 문서 그 자체는 구별한다.'],
         'from_schema': 'https://example.org/blro-sb-first-ontology-draft',
         'in_subset': ['logical_reuse_view']})

    document_kind: Optional[str] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['Document']} })
    document_role: SourceRole = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['Document']} })
    identity_state: IdentityState = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['BusinessEntity']} })
    sb_reuse_bindings: Optional[list[SBReuseBinding]] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['BusinessEntity']} })
    id: str = Field(default=..., description="""읽기용 논리 식별자. 기존 SB/원본 ID와 namespace를 먼저 보존한다. 신규 중앙 ID 발급은 요구하거나 승인하지 않는다. 저장소별 ID 충돌 검증은 별도.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    label: Optional[str] = Field(default=None, description="""표시명. 동일성 키나 접근 권한 근거가 아니다.""", json_schema_extra = { "linkml_meta": {'domain_of': ['SBEntityRef', 'Record']} })
    record_state: RecordState = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    recorded_at: datetime  = Field(default=..., description="""이 레코드가 등록부에 기록된 시각. 결정·효력·원문 수정·관측 시각과 다름. 이것만으로 등록부 버전 이력/이중 시간 모델이 구현된 것은 아님.""", json_schema_extra = { "linkml_meta": {'domain_of': ['SBLifeEventProjection',
                       'SBRelationJournalProjection',
                       'Record']} })
    access_review: AccessReview = Field(default=..., description="""검토 상태 메타데이터. checked 자체가 ACL 집행이나 영구 접근 허용을 뜻하지 않음.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    access_policy_refs: Optional[list[str]] = Field(default=None, description="""실제 정책/ACL 판정 근거 참조. 이 필드만으로 권한을 집행하지 않음.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    authority_assignment_refs: Optional[list[str]] = Field(default=None, description="""필드별 권위 후보/승인 참조. 없으면 정본 미확정.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })


class Message(BusinessEntity):
    """
    개별 이메일/Slack 등 메시지. 스레드·수신 receipt·활동 요약·outbox event와 다름.
    """
    linkml_meta: ClassVar[LinkMLMeta] = LinkMLMeta({'comments': ['mail_message/ai_conversation 등 기존 이벤트·원본 참조를 재사용. '
                      'message/mail/slack이라는 새 native entity kind는 없다. Slack adapter의 '
                      'event_type 선택은 별도 검증한다.'],
         'from_schema': 'https://example.org/blro-sb-first-ontology-draft',
         'in_subset': ['logical_reuse_view']})

    source_object_ref: str = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['Message', 'SourceVersion', 'EntityMapping']} })
    message_kind: MessageKind = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['Message']} })
    thread_source_ref: Optional[str] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['Message']} })
    sent_at: Optional[datetime ] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['Message']} })
    identity_state: IdentityState = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['BusinessEntity']} })
    sb_reuse_bindings: Optional[list[SBReuseBinding]] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['BusinessEntity']} })
    id: str = Field(default=..., description="""읽기용 논리 식별자. 기존 SB/원본 ID와 namespace를 먼저 보존한다. 신규 중앙 ID 발급은 요구하거나 승인하지 않는다. 저장소별 ID 충돌 검증은 별도.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    label: Optional[str] = Field(default=None, description="""표시명. 동일성 키나 접근 권한 근거가 아니다.""", json_schema_extra = { "linkml_meta": {'domain_of': ['SBEntityRef', 'Record']} })
    record_state: RecordState = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    recorded_at: datetime  = Field(default=..., description="""이 레코드가 등록부에 기록된 시각. 결정·효력·원문 수정·관측 시각과 다름. 이것만으로 등록부 버전 이력/이중 시간 모델이 구현된 것은 아님.""", json_schema_extra = { "linkml_meta": {'domain_of': ['SBLifeEventProjection',
                       'SBRelationJournalProjection',
                       'Record']} })
    access_review: AccessReview = Field(default=..., description="""검토 상태 메타데이터. checked 자체가 ACL 집행이나 영구 접근 허용을 뜻하지 않음.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    access_policy_refs: Optional[list[str]] = Field(default=None, description="""실제 정책/ACL 판정 근거 참조. 이 필드만으로 권한을 집행하지 않음.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    authority_assignment_refs: Optional[list[str]] = Field(default=None, description="""필드별 권위 후보/승인 참조. 없으면 정본 미확정.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })


class Task(BusinessEntity):
    """
    지정 실행 앱의 수행 행동. Case·관찰 projection·실행 시도와 구분.
    """
    linkml_meta: ClassVar[LinkMLMeta] = LinkMLMeta({'comments': ['이 클래스는 현행 SB native type이 아니다. 기존 표현을 재사용한 뒤 실제 질의/업무에서 부족한 필드만 '
                      '추가하는 후보이며 저장/실행 구현을 주장하지 않는다.',
                      'task_started/task_completed 및 기존 추천·TextDecision proposal은 '
                      '존재한다. P15의 obligation/state reducer/due evaluation 전체 완료와 동일하지 '
                      '않다.'],
         'from_schema': 'https://example.org/blro-sb-first-ontology-draft',
         'in_subset': ['conditional_extension']})

    work_state: WorkState = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['Task', 'Case']} })
    due_at: Optional[datetime ] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['Task']} })
    completion_criteria: Optional[list[str]] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['Task', 'Case']} })
    completion_evidence_refs: Optional[list[str]] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['Task']} })
    verification_state: VerificationState = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['Task', 'Case', 'ActionExecution']} })
    identity_state: IdentityState = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['BusinessEntity']} })
    sb_reuse_bindings: Optional[list[SBReuseBinding]] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['BusinessEntity']} })
    id: str = Field(default=..., description="""읽기용 논리 식별자. 기존 SB/원본 ID와 namespace를 먼저 보존한다. 신규 중앙 ID 발급은 요구하거나 승인하지 않는다. 저장소별 ID 충돌 검증은 별도.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    label: Optional[str] = Field(default=None, description="""표시명. 동일성 키나 접근 권한 근거가 아니다.""", json_schema_extra = { "linkml_meta": {'domain_of': ['SBEntityRef', 'Record']} })
    record_state: RecordState = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    recorded_at: datetime  = Field(default=..., description="""이 레코드가 등록부에 기록된 시각. 결정·효력·원문 수정·관측 시각과 다름. 이것만으로 등록부 버전 이력/이중 시간 모델이 구현된 것은 아님.""", json_schema_extra = { "linkml_meta": {'domain_of': ['SBLifeEventProjection',
                       'SBRelationJournalProjection',
                       'Record']} })
    access_review: AccessReview = Field(default=..., description="""검토 상태 메타데이터. checked 자체가 ACL 집행이나 영구 접근 허용을 뜻하지 않음.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    access_policy_refs: Optional[list[str]] = Field(default=None, description="""실제 정책/ACL 판정 근거 참조. 이 필드만으로 권한을 집행하지 않음.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    authority_assignment_refs: Optional[list[str]] = Field(default=None, description="""필드별 권위 후보/승인 참조. 없으면 정본 미확정.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })


class Incident(BusinessEntity):
    """
    장비/서비스 비정상 사건. 경보 한 건이나 crm_operational_exceptions 일반 예외와 자동 동일시하지 않음. 실제 티켓 정본은 미확인.
    """
    linkml_meta: ClassVar[LinkMLMeta] = LinkMLMeta({'comments': ['event의 업무 의미 세부형 후보. typed incident/ticket와 영향·해결 상태 정책은 추가 '
                      '후보이며 단순 event와 동일시하지 않는다.'],
         'from_schema': 'https://example.org/blro-sb-first-ontology-draft',
         'in_subset': ['logical_reuse_view']})

    incident_state: IncidentState = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['Incident']} })
    detected_at: Optional[datetime ] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['Incident']} })
    resolved_at: Optional[datetime ] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['Incident']} })
    impact_description: Optional[str] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['Incident']} })
    resolution_evidence_refs: Optional[list[str]] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['Incident']} })
    identity_state: IdentityState = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['BusinessEntity']} })
    sb_reuse_bindings: Optional[list[SBReuseBinding]] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['BusinessEntity']} })
    id: str = Field(default=..., description="""읽기용 논리 식별자. 기존 SB/원본 ID와 namespace를 먼저 보존한다. 신규 중앙 ID 발급은 요구하거나 승인하지 않는다. 저장소별 ID 충돌 검증은 별도.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    label: Optional[str] = Field(default=None, description="""표시명. 동일성 키나 접근 권한 근거가 아니다.""", json_schema_extra = { "linkml_meta": {'domain_of': ['SBEntityRef', 'Record']} })
    record_state: RecordState = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    recorded_at: datetime  = Field(default=..., description="""이 레코드가 등록부에 기록된 시각. 결정·효력·원문 수정·관측 시각과 다름. 이것만으로 등록부 버전 이력/이중 시간 모델이 구현된 것은 아님.""", json_schema_extra = { "linkml_meta": {'domain_of': ['SBLifeEventProjection',
                       'SBRelationJournalProjection',
                       'Record']} })
    access_review: AccessReview = Field(default=..., description="""검토 상태 메타데이터. checked 자체가 ACL 집행이나 영구 접근 허용을 뜻하지 않음.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    access_policy_refs: Optional[list[str]] = Field(default=None, description="""실제 정책/ACL 판정 근거 참조. 이 필드만으로 권한을 집행하지 않음.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    authority_assignment_refs: Optional[list[str]] = Field(default=None, description="""필드별 권위 후보/승인 참조. 없으면 정본 미확정.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })


class Decision(BusinessEntity):
    """
    업무 선택·승인·거절·철회. 정책 판정/ActionExecution/실행 성공과 별도. 저장 위치와 필드 권위는 미정.
    """
    linkml_meta: ClassVar[LinkMLMeta] = LinkMLMeta({'comments': ['decision event, 명시적 decision EntityRef, TextDecision을 구별해 '
                      '재사용한다. quote/owner/due/scope/정정·취소가 이미 있으므로 별도 판단 저장소를 전제하지 '
                      '않는다. 승인·제외 범위/조건/명시적 이유 구조는 추가 후보.'],
         'from_schema': 'https://example.org/blro-sb-first-ontology-draft',
         'in_subset': ['logical_reuse_view'],
         'slot_usage': {'evidence_refs': {'minimum_cardinality': 1,
                                          'name': 'evidence_refs',
                                          'required': True}}})

    evidence_refs: list[str] = Field(default=..., description="""이 레코드를 지지하거나 검토하는 근거. 지지/반박 방향은 Claim에서 별도 표시.""", min_length=1, json_schema_extra = { "linkml_meta": {'domain_of': ['Assertion', 'Decision', 'Case', 'QuoteLine', 'KnowledgeItem']} })
    valid_from: Optional[datetime ] = Field(default=None, description="""업무상 유효 시작. 모르면 생략하고 validity_state를 unknown/partial로 둠.""", json_schema_extra = { "linkml_meta": {'domain_of': ['SBLifeEventProjection',
                       'SBRelationBody',
                       'Assertion',
                       'Quote',
                       'Decision']} })
    valid_until: Optional[datetime ] = Field(default=None, description="""업무상 유효 종료. 반개구간 [from, until)을 설계 후보로 제안하며 확정 전 외부 검증 필요.""", json_schema_extra = { "linkml_meta": {'domain_of': ['SBLifeEventProjection',
                       'SBRelationBody',
                       'Assertion',
                       'Quote',
                       'Decision']} })
    validity_state: ValidityState = Field(default=..., description="""추가 업무 의미 후보. native Life valid_from/until=null의 현재 열린 구간 처리와 자동 대응하지 않는다. unknown 구별이 필요한 경우 별도 확장 검증.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Assertion', 'Quote', 'Decision']} })
    decision_kind: DecisionKind = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['Decision']} })
    decision_state: DecisionState = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['Decision']} })
    decision_text: str = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['Decision']} })
    decided_by_ref: Optional[str] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['Decision']} })
    decided_at: Optional[datetime ] = Field(default=None, description="""결정 당시 시각. 접수·색인 시각으로 대체 금지.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Decision']} })
    scope_description: str = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['Project', 'Quote', 'Decision', 'Case']} })
    conditions: Optional[list[str]] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['Decision']} })
    exclusions: Optional[list[str]] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['Quote', 'Decision']} })
    rationale_text: Optional[str] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['Decision']} })
    rationale_state: RationaleState = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['Decision']} })
    rationale_recorded_at: Optional[datetime ] = Field(default=None, description="""늦게 확인된 이유는 그 확인 시점을 보존. 과거 이유로 소급하지 않음.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Decision']} })
    native_text_decision: Optional[SBTextDecisionProjection] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['Decision']} })
    identity_state: IdentityState = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['BusinessEntity']} })
    sb_reuse_bindings: Optional[list[SBReuseBinding]] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['BusinessEntity']} })
    id: str = Field(default=..., description="""읽기용 논리 식별자. 기존 SB/원본 ID와 namespace를 먼저 보존한다. 신규 중앙 ID 발급은 요구하거나 승인하지 않는다. 저장소별 ID 충돌 검증은 별도.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    label: Optional[str] = Field(default=None, description="""표시명. 동일성 키나 접근 권한 근거가 아니다.""", json_schema_extra = { "linkml_meta": {'domain_of': ['SBEntityRef', 'Record']} })
    record_state: RecordState = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    recorded_at: datetime  = Field(default=..., description="""이 레코드가 등록부에 기록된 시각. 결정·효력·원문 수정·관측 시각과 다름. 이것만으로 등록부 버전 이력/이중 시간 모델이 구현된 것은 아님.""", json_schema_extra = { "linkml_meta": {'domain_of': ['SBLifeEventProjection',
                       'SBRelationJournalProjection',
                       'Record']} })
    access_review: AccessReview = Field(default=..., description="""검토 상태 메타데이터. checked 자체가 ACL 집행이나 영구 접근 허용을 뜻하지 않음.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    access_policy_refs: Optional[list[str]] = Field(default=None, description="""실제 정책/ACL 판정 근거 참조. 이 필드만으로 권한을 집행하지 않음.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    authority_assignment_refs: Optional[list[str]] = Field(default=None, description="""필드별 권위 후보/승인 참조. 없으면 정본 미확정.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })


class Actor(BusinessEntity):
    """
    사람·AI·서비스의 행위 주체. 외부 연락처·로그인 계정·담당 역할은 구별하며 계정 대응은 EntityMapping에 둔다.
    """
    linkml_meta: ClassVar[LinkMLMeta] = LinkMLMeta({'comments': ['인간은 person 재사용. AI/service를 person으로 강제 변환하지 않으며 그 부분만 확장 후보다.'],
         'from_schema': 'https://example.org/blro-sb-first-ontology-draft',
         'in_subset': ['logical_reuse_view']})

    actor_kind: ActorKind = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['Actor']} })
    identity_state: IdentityState = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['BusinessEntity']} })
    sb_reuse_bindings: Optional[list[SBReuseBinding]] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['BusinessEntity']} })
    id: str = Field(default=..., description="""읽기용 논리 식별자. 기존 SB/원본 ID와 namespace를 먼저 보존한다. 신규 중앙 ID 발급은 요구하거나 승인하지 않는다. 저장소별 ID 충돌 검증은 별도.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    label: Optional[str] = Field(default=None, description="""표시명. 동일성 키나 접근 권한 근거가 아니다.""", json_schema_extra = { "linkml_meta": {'domain_of': ['SBEntityRef', 'Record']} })
    record_state: RecordState = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    recorded_at: datetime  = Field(default=..., description="""이 레코드가 등록부에 기록된 시각. 결정·효력·원문 수정·관측 시각과 다름. 이것만으로 등록부 버전 이력/이중 시간 모델이 구현된 것은 아님.""", json_schema_extra = { "linkml_meta": {'domain_of': ['SBLifeEventProjection',
                       'SBRelationJournalProjection',
                       'Record']} })
    access_review: AccessReview = Field(default=..., description="""검토 상태 메타데이터. checked 자체가 ACL 집행이나 영구 접근 허용을 뜻하지 않음.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    access_policy_refs: Optional[list[str]] = Field(default=None, description="""실제 정책/ACL 판정 근거 참조. 이 필드만으로 권한을 집행하지 않음.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    authority_assignment_refs: Optional[list[str]] = Field(default=None, description="""필드별 권위 후보/승인 참조. 없으면 정본 미확정.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })


class SourceObject(Record):
    """
    원본 시스템 내 객체. 본문을 여기 복사하거나 원본 전체를 새 정본으로 지정하지 않는다.
    """
    linkml_meta: ClassVar[LinkMLMeta] = LinkMLMeta({'comments': ['LifeEvent의 source_id/source_item_id와 기존 원본 메타데이터를 읽기용으로 연결. 신규 '
                      '원본 마스터를 만든다는 뜻이 아니다.'],
         'from_schema': 'https://example.org/blro-sb-first-ontology-draft',
         'in_subset': ['logical_reuse_view'],
         'unique_keys': {'source_identity': {'unique_key_name': 'source_identity',
                                             'unique_key_slots': ['source_system',
                                                                  'tenant_id',
                                                                  'repository_id',
                                                                  'native_id']}}})

    source_system: str = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['SourceObject']} })
    tenant_id: str = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['SourceObject']} })
    repository_id: str = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['SourceObject']} })
    native_id: str = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['SourceObject']} })
    source_object_kind: str = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['SourceObject']} })
    source_locator: Optional[str] = Field(default=None, description="""원문 URI 또는 승인된 경로. 유일키도 fetch 허가도 아님.""", json_schema_extra = { "linkml_meta": {'domain_of': ['SourceObject']} })
    id: str = Field(default=..., description="""읽기용 논리 식별자. 기존 SB/원본 ID와 namespace를 먼저 보존한다. 신규 중앙 ID 발급은 요구하거나 승인하지 않는다. 저장소별 ID 충돌 검증은 별도.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    label: Optional[str] = Field(default=None, description="""표시명. 동일성 키나 접근 권한 근거가 아니다.""", json_schema_extra = { "linkml_meta": {'domain_of': ['SBEntityRef', 'Record']} })
    record_state: RecordState = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    recorded_at: datetime  = Field(default=..., description="""이 레코드가 등록부에 기록된 시각. 결정·효력·원문 수정·관측 시각과 다름. 이것만으로 등록부 버전 이력/이중 시간 모델이 구현된 것은 아님.""", json_schema_extra = { "linkml_meta": {'domain_of': ['SBLifeEventProjection',
                       'SBRelationJournalProjection',
                       'Record']} })
    access_review: AccessReview = Field(default=..., description="""검토 상태 메타데이터. checked 자체가 ACL 집행이나 영구 접근 허용을 뜻하지 않음.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    access_policy_refs: Optional[list[str]] = Field(default=None, description="""실제 정책/ACL 판정 근거 참조. 이 필드만으로 권한을 집행하지 않음.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    authority_assignment_refs: Optional[list[str]] = Field(default=None, description="""필드별 권위 후보/승인 참조. 없으면 정본 미확정.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })


class SourceVersion(Record):
    """
    읽은 특정 원본 상태. 실제 불변성은 원본/저장 계층 검증 필요. unresolved는 검증된 불변 버전이라고 주장하지 않는다.
    """
    linkml_meta: ClassVar[LinkMLMeta] = LinkMLMeta({'comments': ['기존 event_id/revision/source_version/raw_digest와 append-only '
                      'revisions를 우선 참조. 새 버전 저장소를 만들지 않는다.',
                      'provider_revision basis에는 실제 provider_revision이 필요하다. '
                      'capture_hash basis에는 content_hash, hash_algorithm, hash_scope, '
                      'capture_event_id 및 재검증 가능한 스냅샷 근거가 필요하다. 조건부 필수성은 아직 실행 검증하지 '
                      '않았다.',
                      'basis 값만으로 불변성이 보장되지 않는다. unresolved나 검증할 수 없는 원본은 별도 보류한다.'],
         'from_schema': 'https://example.org/blro-sb-first-ontology-draft',
         'in_subset': ['logical_reuse_view']})

    observed_at: datetime  = Field(default=..., description="""기록자가 원문 또는 현상을 관측한 시각. 업무 유효시각과 분리.""", json_schema_extra = { "linkml_meta": {'domain_of': ['SBLifeEventProjection', 'Assertion', 'SourceVersion']} })
    source_object_ref: str = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['Message', 'SourceVersion', 'EntityMapping']} })
    version_basis: VersionBasis = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['SourceVersion']} })
    provider_revision: Optional[str] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['SourceVersion']} })
    content_hash: Optional[str] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['SourceVersion']} })
    capture_event_id: Optional[str] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['SourceVersion']} })
    source_modified_at: Optional[datetime ] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['SourceVersion']} })
    snapshot_locator: Optional[str] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['SourceVersion']} })
    source_role: SourceRole = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['SourceVersion']} })
    parser_version: Optional[str] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['SourceVersion']} })
    hash_algorithm: Optional[str] = Field(default=None, description="""해시 알고리즘. 문자열 digest만으로 동일성을 판단하지 않음.""", json_schema_extra = { "linkml_meta": {'domain_of': ['SourceVersion']} })
    hash_scope: Optional[str] = Field(default=None, description="""원본 bytes/정규화 레코드/추출문 등 해시 대상과 정규화 규칙. 서로 다른 범위를 동일 해시로 비교하지 않음.""", json_schema_extra = { "linkml_meta": {'domain_of': ['SourceVersion']} })
    sb_evidence_ref: Optional[SBEvidenceRef] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['SourceVersion', 'Evidence']} })
    id: str = Field(default=..., description="""읽기용 논리 식별자. 기존 SB/원본 ID와 namespace를 먼저 보존한다. 신규 중앙 ID 발급은 요구하거나 승인하지 않는다. 저장소별 ID 충돌 검증은 별도.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    label: Optional[str] = Field(default=None, description="""표시명. 동일성 키나 접근 권한 근거가 아니다.""", json_schema_extra = { "linkml_meta": {'domain_of': ['SBEntityRef', 'Record']} })
    record_state: RecordState = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    recorded_at: datetime  = Field(default=..., description="""이 레코드가 등록부에 기록된 시각. 결정·효력·원문 수정·관측 시각과 다름. 이것만으로 등록부 버전 이력/이중 시간 모델이 구현된 것은 아님.""", json_schema_extra = { "linkml_meta": {'domain_of': ['SBLifeEventProjection',
                       'SBRelationJournalProjection',
                       'Record']} })
    access_review: AccessReview = Field(default=..., description="""검토 상태 메타데이터. checked 자체가 ACL 집행이나 영구 접근 허용을 뜻하지 않음.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    access_policy_refs: Optional[list[str]] = Field(default=None, description="""실제 정책/ACL 판정 근거 참조. 이 필드만으로 권한을 집행하지 않음.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    authority_assignment_refs: Optional[list[str]] = Field(default=None, description="""필드별 권위 후보/승인 참조. 없으면 정본 미확정.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })


class Evidence(Record):
    """
    주장을 지지/반박/검증하는 원문의 정확한 위치 또는 실행 결과. SourceVersion을 가리킨다.
    """
    linkml_meta: ClassVar[LinkMLMeta] = LinkMLMeta({'comments': ['기존 journal '
                      'EvidenceRef(event_id,revision,raw_digest,source_id,policy_revision)를 '
                      '우선 재사용. 세부 locator가 필요할 때만 보완.'],
         'from_schema': 'https://example.org/blro-sb-first-ontology-draft',
         'in_subset': ['logical_reuse_view']})

    source_version_ref: str = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['Quote', 'Evidence']} })
    locator: str = Field(default=..., description="""쪽·섹션·행·셀·메시지 위치. 관련 없는 전체 문서 링크만으로 대체하지 않음.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Evidence']} })
    evidence_kind: str = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['Evidence']} })
    evidence_state: EvidenceState = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['Evidence']} })
    verified_by_ref: Optional[str] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['Evidence']} })
    verified_at: Optional[datetime ] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['Evidence']} })
    sb_evidence_ref: Optional[SBEvidenceRef] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['SourceVersion', 'Evidence']} })
    id: str = Field(default=..., description="""읽기용 논리 식별자. 기존 SB/원본 ID와 namespace를 먼저 보존한다. 신규 중앙 ID 발급은 요구하거나 승인하지 않는다. 저장소별 ID 충돌 검증은 별도.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    label: Optional[str] = Field(default=None, description="""표시명. 동일성 키나 접근 권한 근거가 아니다.""", json_schema_extra = { "linkml_meta": {'domain_of': ['SBEntityRef', 'Record']} })
    record_state: RecordState = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    recorded_at: datetime  = Field(default=..., description="""이 레코드가 등록부에 기록된 시각. 결정·효력·원문 수정·관측 시각과 다름. 이것만으로 등록부 버전 이력/이중 시간 모델이 구현된 것은 아님.""", json_schema_extra = { "linkml_meta": {'domain_of': ['SBLifeEventProjection',
                       'SBRelationJournalProjection',
                       'Record']} })
    access_review: AccessReview = Field(default=..., description="""검토 상태 메타데이터. checked 자체가 ACL 집행이나 영구 접근 허용을 뜻하지 않음.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    access_policy_refs: Optional[list[str]] = Field(default=None, description="""실제 정책/ACL 판정 근거 참조. 이 필드만으로 권한을 집행하지 않음.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    authority_assignment_refs: Optional[list[str]] = Field(default=None, description="""필드별 권위 후보/승인 참조. 없으면 정본 미확정.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })


class Claim(Assertion):
    """
    대상에 대한 개별 주장. 근거·관계·시간과 별도로 진실/충돌 상태를 관리.
    """
    linkml_meta: ClassVar[LinkMLMeta] = LinkMLMeta({'comments': ['이 클래스는 현행 SB native type이 아니다. 기존 표현을 재사용한 뒤 실제 질의/업무에서 부족한 필드만 '
                      '추가하는 후보이며 저장/실행 구현을 주장하지 않는다.'],
         'from_schema': 'https://example.org/blro-sb-first-ontology-draft',
         'in_subset': ['conditional_extension']})

    subject_ref: str = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['Claim', 'QualifiedRelation', 'FieldAuthority']} })
    predicate: str = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['Claim']} })
    claim_text: str = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['Claim']} })
    claim_state: ClaimState = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['Claim']} })
    supporting_evidence_refs: Optional[list[str]] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['Claim']} })
    refuting_evidence_refs: Optional[list[str]] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['Claim']} })
    evidence_refs: list[str] = Field(default=..., description="""이 레코드를 지지하거나 검토하는 근거. 지지/반박 방향은 Claim에서 별도 표시.""", min_length=1, json_schema_extra = { "linkml_meta": {'domain_of': ['Assertion', 'Decision', 'Case', 'QuoteLine', 'KnowledgeItem']} })
    observed_at: datetime  = Field(default=..., description="""기록자가 원문 또는 현상을 관측한 시각. 업무 유효시각과 분리.""", json_schema_extra = { "linkml_meta": {'domain_of': ['SBLifeEventProjection', 'Assertion', 'SourceVersion']} })
    valid_from: Optional[datetime ] = Field(default=None, description="""업무상 유효 시작. 모르면 생략하고 validity_state를 unknown/partial로 둠.""", json_schema_extra = { "linkml_meta": {'domain_of': ['SBLifeEventProjection',
                       'SBRelationBody',
                       'Assertion',
                       'Quote',
                       'Decision']} })
    valid_until: Optional[datetime ] = Field(default=None, description="""업무상 유효 종료. 반개구간 [from, until)을 설계 후보로 제안하며 확정 전 외부 검증 필요.""", json_schema_extra = { "linkml_meta": {'domain_of': ['SBLifeEventProjection',
                       'SBRelationBody',
                       'Assertion',
                       'Quote',
                       'Decision']} })
    validity_state: ValidityState = Field(default=..., description="""추가 업무 의미 후보. native Life valid_from/until=null의 현재 열린 구간 처리와 자동 대응하지 않는다. unknown 구별이 필요한 경우 별도 확장 검증.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Assertion', 'Quote', 'Decision']} })
    review_state: ReviewState = Field(default=..., description="""추가 논리 검토 상태. SB unreviewed/confirmed/rejected/disputed 또는 relation candidate/asserted와 자동 동의어가 아니다.""", json_schema_extra = { "linkml_meta": {'domain_of': ['SBLifeEventProjection', 'Assertion']} })
    reviewed_by_ref: Optional[str] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['Assertion']} })
    reviewed_at: Optional[datetime ] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['Assertion']} })
    id: str = Field(default=..., description="""읽기용 논리 식별자. 기존 SB/원본 ID와 namespace를 먼저 보존한다. 신규 중앙 ID 발급은 요구하거나 승인하지 않는다. 저장소별 ID 충돌 검증은 별도.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    label: Optional[str] = Field(default=None, description="""표시명. 동일성 키나 접근 권한 근거가 아니다.""", json_schema_extra = { "linkml_meta": {'domain_of': ['SBEntityRef', 'Record']} })
    record_state: RecordState = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    recorded_at: datetime  = Field(default=..., description="""이 레코드가 등록부에 기록된 시각. 결정·효력·원문 수정·관측 시각과 다름. 이것만으로 등록부 버전 이력/이중 시간 모델이 구현된 것은 아님.""", json_schema_extra = { "linkml_meta": {'domain_of': ['SBLifeEventProjection',
                       'SBRelationJournalProjection',
                       'Record']} })
    access_review: AccessReview = Field(default=..., description="""검토 상태 메타데이터. checked 자체가 ACL 집행이나 영구 접근 허용을 뜻하지 않음.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    access_policy_refs: Optional[list[str]] = Field(default=None, description="""실제 정책/ACL 판정 근거 참조. 이 필드만으로 권한을 집행하지 않음.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    authority_assignment_refs: Optional[list[str]] = Field(default=None, description="""필드별 권위 후보/승인 참조. 없으면 정본 미확정.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })


class Case(Record):
    """
    판단·해결의 목적과 범위. 프로젝트 전체나 수행 Task와 동일하지 않다.
    """
    linkml_meta: ClassVar[LinkMLMeta] = LinkMLMeta({'comments': ['이 클래스는 현행 SB native type이 아니다. 기존 표현을 재사용한 뒤 실제 질의/업무에서 부족한 필드만 '
                      '추가하는 후보이며 저장/실행 구현을 주장하지 않는다.',
                      'Life journal collection 존재와 Case 목적·완료 기준이 같은지 별도 대조 필요. '
                      'collection이 없다고 주장하지 않는다.'],
         'from_schema': 'https://example.org/blro-sb-first-ontology-draft',
         'in_subset': ['conditional_extension']})

    evidence_refs: Optional[list[str]] = Field(default=None, description="""이 레코드를 지지하거나 검토하는 근거. 지지/반박 방향은 Claim에서 별도 표시.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Assertion', 'Decision', 'Case', 'QuoteLine', 'KnowledgeItem']} })
    purpose: str = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['Case', 'KnowledgeItem']} })
    scope_description: str = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['Project', 'Quote', 'Decision', 'Case']} })
    subject_refs: list[str] = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['Case']} })
    work_state: WorkState = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['Task', 'Case']} })
    verification_state: VerificationState = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['Task', 'Case', 'ActionExecution']} })
    completion_criteria: Optional[list[str]] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['Task', 'Case']} })
    claim_refs: Optional[list[str]] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['Case']} })
    id: str = Field(default=..., description="""읽기용 논리 식별자. 기존 SB/원본 ID와 namespace를 먼저 보존한다. 신규 중앙 ID 발급은 요구하거나 승인하지 않는다. 저장소별 ID 충돌 검증은 별도.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    label: Optional[str] = Field(default=None, description="""표시명. 동일성 키나 접근 권한 근거가 아니다.""", json_schema_extra = { "linkml_meta": {'domain_of': ['SBEntityRef', 'Record']} })
    record_state: RecordState = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    recorded_at: datetime  = Field(default=..., description="""이 레코드가 등록부에 기록된 시각. 결정·효력·원문 수정·관측 시각과 다름. 이것만으로 등록부 버전 이력/이중 시간 모델이 구현된 것은 아님.""", json_schema_extra = { "linkml_meta": {'domain_of': ['SBLifeEventProjection',
                       'SBRelationJournalProjection',
                       'Record']} })
    access_review: AccessReview = Field(default=..., description="""검토 상태 메타데이터. checked 자체가 ACL 집행이나 영구 접근 허용을 뜻하지 않음.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    access_policy_refs: Optional[list[str]] = Field(default=None, description="""실제 정책/ACL 판정 근거 참조. 이 필드만으로 권한을 집행하지 않음.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    authority_assignment_refs: Optional[list[str]] = Field(default=None, description="""필드별 권위 후보/승인 참조. 없으면 정본 미확정.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })


class EntityMapping(Assertion):
    """
    중앙 업무 대상과 원본 객체의 대응 후보/검토 기록. 새 ID나 높은 점수 자체는 동일성 증명이 아니다.
    """
    linkml_meta: ClassVar[LinkMLMeta] = LinkMLMeta({'comments': ['기존 namespaced identity와 명시적 entity_alias merge/split을 재사용. 이름 '
                      '유사도 자동 병합이나 새 정본 ID의 일괄 발급을 하지 않는다.'],
         'from_schema': 'https://example.org/blro-sb-first-ontology-draft',
         'in_subset': ['logical_reuse_view']})

    entity_ref: str = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['EntityMapping', 'AliasAssertion']} })
    source_object_ref: str = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['Message', 'SourceVersion', 'EntityMapping']} })
    match_method: MatchMethod = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['EntityMapping']} })
    match_score: Optional[Decimal] = Field(default=None, description="""보정되지 않은 매칭 점수. 사실 확률/승인/자동 병합 조건이 아님.""", json_schema_extra = { "linkml_meta": {'domain_of': ['EntityMapping']} })
    score_method: Optional[str] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['EntityMapping']} })
    rule_or_model_version: Optional[str] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['EntityMapping', 'QualifiedRelation']} })
    evidence_refs: list[str] = Field(default=..., description="""이 레코드를 지지하거나 검토하는 근거. 지지/반박 방향은 Claim에서 별도 표시.""", min_length=1, json_schema_extra = { "linkml_meta": {'domain_of': ['Assertion', 'Decision', 'Case', 'QuoteLine', 'KnowledgeItem']} })
    observed_at: datetime  = Field(default=..., description="""기록자가 원문 또는 현상을 관측한 시각. 업무 유효시각과 분리.""", json_schema_extra = { "linkml_meta": {'domain_of': ['SBLifeEventProjection', 'Assertion', 'SourceVersion']} })
    valid_from: Optional[datetime ] = Field(default=None, description="""업무상 유효 시작. 모르면 생략하고 validity_state를 unknown/partial로 둠.""", json_schema_extra = { "linkml_meta": {'domain_of': ['SBLifeEventProjection',
                       'SBRelationBody',
                       'Assertion',
                       'Quote',
                       'Decision']} })
    valid_until: Optional[datetime ] = Field(default=None, description="""업무상 유효 종료. 반개구간 [from, until)을 설계 후보로 제안하며 확정 전 외부 검증 필요.""", json_schema_extra = { "linkml_meta": {'domain_of': ['SBLifeEventProjection',
                       'SBRelationBody',
                       'Assertion',
                       'Quote',
                       'Decision']} })
    validity_state: ValidityState = Field(default=..., description="""추가 업무 의미 후보. native Life valid_from/until=null의 현재 열린 구간 처리와 자동 대응하지 않는다. unknown 구별이 필요한 경우 별도 확장 검증.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Assertion', 'Quote', 'Decision']} })
    review_state: ReviewState = Field(default=..., description="""추가 논리 검토 상태. SB unreviewed/confirmed/rejected/disputed 또는 relation candidate/asserted와 자동 동의어가 아니다.""", json_schema_extra = { "linkml_meta": {'domain_of': ['SBLifeEventProjection', 'Assertion']} })
    reviewed_by_ref: Optional[str] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['Assertion']} })
    reviewed_at: Optional[datetime ] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['Assertion']} })
    id: str = Field(default=..., description="""읽기용 논리 식별자. 기존 SB/원본 ID와 namespace를 먼저 보존한다. 신규 중앙 ID 발급은 요구하거나 승인하지 않는다. 저장소별 ID 충돌 검증은 별도.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    label: Optional[str] = Field(default=None, description="""표시명. 동일성 키나 접근 권한 근거가 아니다.""", json_schema_extra = { "linkml_meta": {'domain_of': ['SBEntityRef', 'Record']} })
    record_state: RecordState = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    recorded_at: datetime  = Field(default=..., description="""이 레코드가 등록부에 기록된 시각. 결정·효력·원문 수정·관측 시각과 다름. 이것만으로 등록부 버전 이력/이중 시간 모델이 구현된 것은 아님.""", json_schema_extra = { "linkml_meta": {'domain_of': ['SBLifeEventProjection',
                       'SBRelationJournalProjection',
                       'Record']} })
    access_review: AccessReview = Field(default=..., description="""검토 상태 메타데이터. checked 자체가 ACL 집행이나 영구 접근 허용을 뜻하지 않음.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    access_policy_refs: Optional[list[str]] = Field(default=None, description="""실제 정책/ACL 판정 근거 참조. 이 필드만으로 권한을 집행하지 않음.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    authority_assignment_refs: Optional[list[str]] = Field(default=None, description="""필드별 권위 후보/승인 참조. 없으면 정본 미확정.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })


class AliasAssertion(Assertion):
    """
    별칭의 언어·종류·유효기간과 근거. 별칭 일치만으로 개체를 병합하지 않는다.
    """
    linkml_meta: ClassVar[LinkMLMeta] = LinkMLMeta({'comments': ['별칭 텍스트와 동일성 merge/split은 구별. 기존 entity_alias는 명시적 동일성 '
                      'redirect이며 단순 동의어 목록과 동일하지 않다.'],
         'from_schema': 'https://example.org/blro-sb-first-ontology-draft',
         'in_subset': ['logical_reuse_view']})

    entity_ref: str = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['EntityMapping', 'AliasAssertion']} })
    alias_text: str = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['AliasAssertion']} })
    language: Optional[str] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['AliasAssertion']} })
    alias_kind: Optional[str] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['AliasAssertion']} })
    evidence_refs: list[str] = Field(default=..., description="""이 레코드를 지지하거나 검토하는 근거. 지지/반박 방향은 Claim에서 별도 표시.""", min_length=1, json_schema_extra = { "linkml_meta": {'domain_of': ['Assertion', 'Decision', 'Case', 'QuoteLine', 'KnowledgeItem']} })
    observed_at: datetime  = Field(default=..., description="""기록자가 원문 또는 현상을 관측한 시각. 업무 유효시각과 분리.""", json_schema_extra = { "linkml_meta": {'domain_of': ['SBLifeEventProjection', 'Assertion', 'SourceVersion']} })
    valid_from: Optional[datetime ] = Field(default=None, description="""업무상 유효 시작. 모르면 생략하고 validity_state를 unknown/partial로 둠.""", json_schema_extra = { "linkml_meta": {'domain_of': ['SBLifeEventProjection',
                       'SBRelationBody',
                       'Assertion',
                       'Quote',
                       'Decision']} })
    valid_until: Optional[datetime ] = Field(default=None, description="""업무상 유효 종료. 반개구간 [from, until)을 설계 후보로 제안하며 확정 전 외부 검증 필요.""", json_schema_extra = { "linkml_meta": {'domain_of': ['SBLifeEventProjection',
                       'SBRelationBody',
                       'Assertion',
                       'Quote',
                       'Decision']} })
    validity_state: ValidityState = Field(default=..., description="""추가 업무 의미 후보. native Life valid_from/until=null의 현재 열린 구간 처리와 자동 대응하지 않는다. unknown 구별이 필요한 경우 별도 확장 검증.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Assertion', 'Quote', 'Decision']} })
    review_state: ReviewState = Field(default=..., description="""추가 논리 검토 상태. SB unreviewed/confirmed/rejected/disputed 또는 relation candidate/asserted와 자동 동의어가 아니다.""", json_schema_extra = { "linkml_meta": {'domain_of': ['SBLifeEventProjection', 'Assertion']} })
    reviewed_by_ref: Optional[str] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['Assertion']} })
    reviewed_at: Optional[datetime ] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['Assertion']} })
    id: str = Field(default=..., description="""읽기용 논리 식별자. 기존 SB/원본 ID와 namespace를 먼저 보존한다. 신규 중앙 ID 발급은 요구하거나 승인하지 않는다. 저장소별 ID 충돌 검증은 별도.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    label: Optional[str] = Field(default=None, description="""표시명. 동일성 키나 접근 권한 근거가 아니다.""", json_schema_extra = { "linkml_meta": {'domain_of': ['SBEntityRef', 'Record']} })
    record_state: RecordState = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    recorded_at: datetime  = Field(default=..., description="""이 레코드가 등록부에 기록된 시각. 결정·효력·원문 수정·관측 시각과 다름. 이것만으로 등록부 버전 이력/이중 시간 모델이 구현된 것은 아님.""", json_schema_extra = { "linkml_meta": {'domain_of': ['SBLifeEventProjection',
                       'SBRelationJournalProjection',
                       'Record']} })
    access_review: AccessReview = Field(default=..., description="""검토 상태 메타데이터. checked 자체가 ACL 집행이나 영구 접근 허용을 뜻하지 않음.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    access_policy_refs: Optional[list[str]] = Field(default=None, description="""실제 정책/ACL 판정 근거 참조. 이 필드만으로 권한을 집행하지 않음.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    authority_assignment_refs: Optional[list[str]] = Field(default=None, description="""필드별 권위 후보/승인 참조. 없으면 정본 미확정.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })


class QualifiedRelation(Assertion):
    """
    현행 SB relation journal을 우선 쓰는 논리 조회 표현. native 6종에 없는 업무 의미는 매핑 미결로 남긴다. 이 클래스가 기존 journal의 새 정본/저장 형식은 아니다.
    """
    linkml_meta: ClassVar[LinkMLMeta] = LinkMLMeta({'comments': ['existing_sb_journal은 native_journal과 정확 kind를 보존해야 한다. '
                      'unmapped_business_intent는 실제 SB에 직렬화/저장하지 않는다. 이 조건부 제약은 아직 실행 '
                      '검사하지 않았다.',
                      'SB 관계의 validity 저장과 이벤트 current/as-of recall을 같은 기능으로 과장하지 않는다. '
                      '관계 surface의 시간별 효력 판정은 별도 확인한다.'],
         'from_schema': 'https://example.org/blro-sb-first-ontology-draft',
         'in_subset': ['logical_reuse_view']})

    subject_ref: str = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['Claim', 'QualifiedRelation', 'FieldAuthority']} })
    relation_kind: Optional[SBRelationKind] = Field(default=None, description="""현재 지원되는 6종 native token. 미매핑 업무 의미를 여기에 임의 추가하지 않는다.""", json_schema_extra = { "linkml_meta": {'domain_of': ['SBRelationBody', 'QualifiedRelation']} })
    object_ref: str = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['QualifiedRelation']} })
    role: Optional[str] = Field(default=None, description="""참여·담당·문서 역할 등 관계별 필수 여부를 외부 계약에서 검증.""", json_schema_extra = { "linkml_meta": {'domain_of': ['QualifiedRelation']} })
    case_ref: Optional[str] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['QualifiedRelation']} })
    asserted_by_ref: Optional[str] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['QualifiedRelation']} })
    extraction_method: Optional[str] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['QualifiedRelation']} })
    rule_or_model_version: Optional[str] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['EntityMapping', 'QualifiedRelation']} })
    logical_intent: Optional[LogicalRelationIntent] = Field(default=None, description="""기존 12종 업무 사전의 의미 설명. native 관계 enum 확장이나 자동 변환 규칙이 아니다.""", json_schema_extra = { "linkml_meta": {'domain_of': ['QualifiedRelation']} })
    representation: RelationRepresentation = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['QualifiedRelation']} })
    native_journal: Optional[SBRelationJournalProjection] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['QualifiedRelation']} })
    mapping_note: str = Field(default=..., description="""native 관계와 세부 의미의 대응·한계. 참여/위치/대체의 조건부 재사용과 소유/담당/발송의 차이를 명시.""", json_schema_extra = { "linkml_meta": {'domain_of': ['SBReuseBinding', 'QualifiedRelation']} })
    evidence_refs: list[str] = Field(default=..., description="""이 레코드를 지지하거나 검토하는 근거. 지지/반박 방향은 Claim에서 별도 표시.""", min_length=1, json_schema_extra = { "linkml_meta": {'domain_of': ['Assertion', 'Decision', 'Case', 'QuoteLine', 'KnowledgeItem']} })
    observed_at: datetime  = Field(default=..., description="""기록자가 원문 또는 현상을 관측한 시각. 업무 유효시각과 분리.""", json_schema_extra = { "linkml_meta": {'domain_of': ['SBLifeEventProjection', 'Assertion', 'SourceVersion']} })
    valid_from: Optional[datetime ] = Field(default=None, description="""업무상 유효 시작. 모르면 생략하고 validity_state를 unknown/partial로 둠.""", json_schema_extra = { "linkml_meta": {'domain_of': ['SBLifeEventProjection',
                       'SBRelationBody',
                       'Assertion',
                       'Quote',
                       'Decision']} })
    valid_until: Optional[datetime ] = Field(default=None, description="""업무상 유효 종료. 반개구간 [from, until)을 설계 후보로 제안하며 확정 전 외부 검증 필요.""", json_schema_extra = { "linkml_meta": {'domain_of': ['SBLifeEventProjection',
                       'SBRelationBody',
                       'Assertion',
                       'Quote',
                       'Decision']} })
    validity_state: ValidityState = Field(default=..., description="""추가 업무 의미 후보. native Life valid_from/until=null의 현재 열린 구간 처리와 자동 대응하지 않는다. unknown 구별이 필요한 경우 별도 확장 검증.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Assertion', 'Quote', 'Decision']} })
    review_state: ReviewState = Field(default=..., description="""추가 논리 검토 상태. SB unreviewed/confirmed/rejected/disputed 또는 relation candidate/asserted와 자동 동의어가 아니다.""", json_schema_extra = { "linkml_meta": {'domain_of': ['SBLifeEventProjection', 'Assertion']} })
    reviewed_by_ref: Optional[str] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['Assertion']} })
    reviewed_at: Optional[datetime ] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['Assertion']} })
    id: str = Field(default=..., description="""읽기용 논리 식별자. 기존 SB/원본 ID와 namespace를 먼저 보존한다. 신규 중앙 ID 발급은 요구하거나 승인하지 않는다. 저장소별 ID 충돌 검증은 별도.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    label: Optional[str] = Field(default=None, description="""표시명. 동일성 키나 접근 권한 근거가 아니다.""", json_schema_extra = { "linkml_meta": {'domain_of': ['SBEntityRef', 'Record']} })
    record_state: RecordState = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    recorded_at: datetime  = Field(default=..., description="""이 레코드가 등록부에 기록된 시각. 결정·효력·원문 수정·관측 시각과 다름. 이것만으로 등록부 버전 이력/이중 시간 모델이 구현된 것은 아님.""", json_schema_extra = { "linkml_meta": {'domain_of': ['SBLifeEventProjection',
                       'SBRelationJournalProjection',
                       'Record']} })
    access_review: AccessReview = Field(default=..., description="""검토 상태 메타데이터. checked 자체가 ACL 집행이나 영구 접근 허용을 뜻하지 않음.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    access_policy_refs: Optional[list[str]] = Field(default=None, description="""실제 정책/ACL 판정 근거 참조. 이 필드만으로 권한을 집행하지 않음.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    authority_assignment_refs: Optional[list[str]] = Field(default=None, description="""필드별 권위 후보/승인 참조. 없으면 정본 미확정.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })


class QuoteLine(Record):
    """
    견적의 품목 행. 제품 미식별이면 원본 품목을 보존하고 임의 제품을 만들지 않는다.
    """
    linkml_meta: ClassVar[LinkMLMeta] = LinkMLMeta({'comments': ['이 클래스는 현행 SB native type이 아니다. 기존 표현을 재사용한 뒤 실제 질의/업무에서 부족한 필드만 '
                      '추가하는 후보이며 저장/실행 구현을 주장하지 않는다.'],
         'from_schema': 'https://example.org/blro-sb-first-ontology-draft',
         'in_subset': ['conditional_extension']})

    evidence_refs: Optional[list[str]] = Field(default=None, description="""이 레코드를 지지하거나 검토하는 근거. 지지/반박 방향은 Claim에서 별도 표시.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Assertion', 'Decision', 'Case', 'QuoteLine', 'KnowledgeItem']} })
    quote_ref: str = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['QuoteLine']} })
    source_line_id: str = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['QuoteLine']} })
    product_ref: Optional[str] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['QuoteLine']} })
    description_text: Optional[str] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['QuoteLine']} })
    quantity: Optional[Decimal] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['QuoteLine']} })
    unit: Optional[str] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['QuoteLine']} })
    id: str = Field(default=..., description="""읽기용 논리 식별자. 기존 SB/원본 ID와 namespace를 먼저 보존한다. 신규 중앙 ID 발급은 요구하거나 승인하지 않는다. 저장소별 ID 충돌 검증은 별도.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    label: Optional[str] = Field(default=None, description="""표시명. 동일성 키나 접근 권한 근거가 아니다.""", json_schema_extra = { "linkml_meta": {'domain_of': ['SBEntityRef', 'Record']} })
    record_state: RecordState = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    recorded_at: datetime  = Field(default=..., description="""이 레코드가 등록부에 기록된 시각. 결정·효력·원문 수정·관측 시각과 다름. 이것만으로 등록부 버전 이력/이중 시간 모델이 구현된 것은 아님.""", json_schema_extra = { "linkml_meta": {'domain_of': ['SBLifeEventProjection',
                       'SBRelationJournalProjection',
                       'Record']} })
    access_review: AccessReview = Field(default=..., description="""검토 상태 메타데이터. checked 자체가 ACL 집행이나 영구 접근 허용을 뜻하지 않음.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    access_policy_refs: Optional[list[str]] = Field(default=None, description="""실제 정책/ACL 판정 근거 참조. 이 필드만으로 권한을 집행하지 않음.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    authority_assignment_refs: Optional[list[str]] = Field(default=None, description="""필드별 권위 후보/승인 참조. 없으면 정본 미확정.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })


class FieldAuthority(Assertion):
    """
    주제·필드별 정본 후보/승인. 스키마의 존재나 source 이름으로 권위를 자동 부여하지 않는다.
    """
    linkml_meta: ClassVar[LinkMLMeta] = LinkMLMeta({'comments': ['이 클래스는 현행 SB native type이 아니다. 기존 표현을 재사용한 뒤 실제 질의/업무에서 부족한 필드만 '
                      '추가하는 후보이며 저장/실행 구현을 주장하지 않는다.'],
         'from_schema': 'https://example.org/blro-sb-first-ontology-draft',
         'in_subset': ['conditional_extension']})

    subject_ref: str = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['Claim', 'QualifiedRelation', 'FieldAuthority']} })
    field_paths: list[str] = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['FieldAuthority']} })
    candidate_source_ref: str = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['FieldAuthority']} })
    authority_state: AuthorityState = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['FieldAuthority']} })
    governing_decision_ref: Optional[str] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['FieldAuthority']} })
    owner_actor_ref: Optional[str] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['FieldAuthority']} })
    evidence_refs: list[str] = Field(default=..., description="""이 레코드를 지지하거나 검토하는 근거. 지지/반박 방향은 Claim에서 별도 표시.""", min_length=1, json_schema_extra = { "linkml_meta": {'domain_of': ['Assertion', 'Decision', 'Case', 'QuoteLine', 'KnowledgeItem']} })
    observed_at: datetime  = Field(default=..., description="""기록자가 원문 또는 현상을 관측한 시각. 업무 유효시각과 분리.""", json_schema_extra = { "linkml_meta": {'domain_of': ['SBLifeEventProjection', 'Assertion', 'SourceVersion']} })
    valid_from: Optional[datetime ] = Field(default=None, description="""업무상 유효 시작. 모르면 생략하고 validity_state를 unknown/partial로 둠.""", json_schema_extra = { "linkml_meta": {'domain_of': ['SBLifeEventProjection',
                       'SBRelationBody',
                       'Assertion',
                       'Quote',
                       'Decision']} })
    valid_until: Optional[datetime ] = Field(default=None, description="""업무상 유효 종료. 반개구간 [from, until)을 설계 후보로 제안하며 확정 전 외부 검증 필요.""", json_schema_extra = { "linkml_meta": {'domain_of': ['SBLifeEventProjection',
                       'SBRelationBody',
                       'Assertion',
                       'Quote',
                       'Decision']} })
    validity_state: ValidityState = Field(default=..., description="""추가 업무 의미 후보. native Life valid_from/until=null의 현재 열린 구간 처리와 자동 대응하지 않는다. unknown 구별이 필요한 경우 별도 확장 검증.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Assertion', 'Quote', 'Decision']} })
    review_state: ReviewState = Field(default=..., description="""추가 논리 검토 상태. SB unreviewed/confirmed/rejected/disputed 또는 relation candidate/asserted와 자동 동의어가 아니다.""", json_schema_extra = { "linkml_meta": {'domain_of': ['SBLifeEventProjection', 'Assertion']} })
    reviewed_by_ref: Optional[str] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['Assertion']} })
    reviewed_at: Optional[datetime ] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['Assertion']} })
    id: str = Field(default=..., description="""읽기용 논리 식별자. 기존 SB/원본 ID와 namespace를 먼저 보존한다. 신규 중앙 ID 발급은 요구하거나 승인하지 않는다. 저장소별 ID 충돌 검증은 별도.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    label: Optional[str] = Field(default=None, description="""표시명. 동일성 키나 접근 권한 근거가 아니다.""", json_schema_extra = { "linkml_meta": {'domain_of': ['SBEntityRef', 'Record']} })
    record_state: RecordState = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    recorded_at: datetime  = Field(default=..., description="""이 레코드가 등록부에 기록된 시각. 결정·효력·원문 수정·관측 시각과 다름. 이것만으로 등록부 버전 이력/이중 시간 모델이 구현된 것은 아님.""", json_schema_extra = { "linkml_meta": {'domain_of': ['SBLifeEventProjection',
                       'SBRelationJournalProjection',
                       'Record']} })
    access_review: AccessReview = Field(default=..., description="""검토 상태 메타데이터. checked 자체가 ACL 집행이나 영구 접근 허용을 뜻하지 않음.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    access_policy_refs: Optional[list[str]] = Field(default=None, description="""실제 정책/ACL 판정 근거 참조. 이 필드만으로 권한을 집행하지 않음.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    authority_assignment_refs: Optional[list[str]] = Field(default=None, description="""필드별 권위 후보/승인 참조. 없으면 정본 미확정.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })


class KnowledgeItem(Record):
    """
    사례에서 일반화한 재사용 절차. 단일 미검증 사례를 보편 규칙으로 승격하지 않음. 개발/업무 지식 저장 역할과 실제 경로는 별도 검증.
    """
    linkml_meta: ClassVar[LinkMLMeta] = LinkMLMeta({'comments': ['기존 SB 지식 페이지/MemoryRecord를 우선 사용. 절차의 조건·예외·검증 사례 필드는 부족한 경우만 '
                      '추가한다.'],
         'from_schema': 'https://example.org/blro-sb-first-ontology-draft',
         'in_subset': ['logical_reuse_view']})

    evidence_refs: Optional[list[str]] = Field(default=None, description="""이 레코드를 지지하거나 검토하는 근거. 지지/반박 방향은 Claim에서 별도 표시.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Assertion', 'Decision', 'Case', 'QuoteLine', 'KnowledgeItem']} })
    purpose: str = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['Case', 'KnowledgeItem']} })
    inputs: Optional[list[str]] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['KnowledgeItem']} })
    steps: Optional[list[str]] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['KnowledgeItem']} })
    outputs: Optional[list[str]] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['KnowledgeItem']} })
    exceptions: Optional[list[str]] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['KnowledgeItem']} })
    acceptance_criteria: Optional[list[str]] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['KnowledgeItem']} })
    knowledge_state: KnowledgeState = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['KnowledgeItem']} })
    validated_case_refs: Optional[list[str]] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['KnowledgeItem']} })
    review_conditions: Optional[list[str]] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['KnowledgeItem']} })
    id: str = Field(default=..., description="""읽기용 논리 식별자. 기존 SB/원본 ID와 namespace를 먼저 보존한다. 신규 중앙 ID 발급은 요구하거나 승인하지 않는다. 저장소별 ID 충돌 검증은 별도.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    label: Optional[str] = Field(default=None, description="""표시명. 동일성 키나 접근 권한 근거가 아니다.""", json_schema_extra = { "linkml_meta": {'domain_of': ['SBEntityRef', 'Record']} })
    record_state: RecordState = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    recorded_at: datetime  = Field(default=..., description="""이 레코드가 등록부에 기록된 시각. 결정·효력·원문 수정·관측 시각과 다름. 이것만으로 등록부 버전 이력/이중 시간 모델이 구현된 것은 아님.""", json_schema_extra = { "linkml_meta": {'domain_of': ['SBLifeEventProjection',
                       'SBRelationJournalProjection',
                       'Record']} })
    access_review: AccessReview = Field(default=..., description="""검토 상태 메타데이터. checked 자체가 ACL 집행이나 영구 접근 허용을 뜻하지 않음.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    access_policy_refs: Optional[list[str]] = Field(default=None, description="""실제 정책/ACL 판정 근거 참조. 이 필드만으로 권한을 집행하지 않음.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    authority_assignment_refs: Optional[list[str]] = Field(default=None, description="""필드별 권위 후보/승인 참조. 없으면 정본 미확정.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })


class ActionType(Record):
    """
    실행 유형의 논리 정의 후보. 실제 실행 권한이나 구현 존재를 뜻하지 않는다.
    """
    linkml_meta: ClassVar[LinkMLMeta] = LinkMLMeta({'comments': ['이 클래스는 현행 SB native type이 아니다. 기존 표현을 재사용한 뒤 실제 질의/업무에서 부족한 필드만 '
                      '추가하는 후보이며 저장/실행 구현을 주장하지 않는다.'],
         'from_schema': 'https://example.org/blro-sb-first-ontology-draft',
         'in_subset': ['conditional_extension']})

    operation: str = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['ActionType']} })
    target_class_names: list[str] = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['ActionType']} })
    preconditions: Optional[list[str]] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['ActionType']} })
    authorization_requirements: Optional[list[str]] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['ActionType']} })
    idempotency_strategy: Optional[str] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['ActionType']} })
    rollback_strategy: Optional[str] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['ActionType']} })
    implementation_ref: Optional[str] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['ActionType']} })
    id: str = Field(default=..., description="""읽기용 논리 식별자. 기존 SB/원본 ID와 namespace를 먼저 보존한다. 신규 중앙 ID 발급은 요구하거나 승인하지 않는다. 저장소별 ID 충돌 검증은 별도.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    label: Optional[str] = Field(default=None, description="""표시명. 동일성 키나 접근 권한 근거가 아니다.""", json_schema_extra = { "linkml_meta": {'domain_of': ['SBEntityRef', 'Record']} })
    record_state: RecordState = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    recorded_at: datetime  = Field(default=..., description="""이 레코드가 등록부에 기록된 시각. 결정·효력·원문 수정·관측 시각과 다름. 이것만으로 등록부 버전 이력/이중 시간 모델이 구현된 것은 아님.""", json_schema_extra = { "linkml_meta": {'domain_of': ['SBLifeEventProjection',
                       'SBRelationJournalProjection',
                       'Record']} })
    access_review: AccessReview = Field(default=..., description="""검토 상태 메타데이터. checked 자체가 ACL 집행이나 영구 접근 허용을 뜻하지 않음.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    access_policy_refs: Optional[list[str]] = Field(default=None, description="""실제 정책/ACL 판정 근거 참조. 이 필드만으로 권한을 집행하지 않음.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    authority_assignment_refs: Optional[list[str]] = Field(default=None, description="""필드별 권위 후보/승인 참조. 없으면 정본 미확정.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })


class ActionExecution(Record):
    """
    특정 실행 시도와 결과. 결정·요청·실행·재조회 성공을 분리. Action Log의 보장 범위는 실제 경로별 검증 필요.
    """
    linkml_meta: ClassVar[LinkMLMeta] = LinkMLMeta({'comments': ['이 클래스는 현행 SB native type이 아니다. 기존 표현을 재사용한 뒤 실제 질의/업무에서 부족한 필드만 '
                      '추가하는 후보이며 저장/실행 구현을 주장하지 않는다.',
                      '기존 journal delivery/receipt_state 및 내부 작업 기록을 재사용할 수 있는지 먼저 '
                      '대조한다. 거래 승인·외부 발송의 전체 실행 거버넌스 구현 여부는 별도.'],
         'from_schema': 'https://example.org/blro-sb-first-ontology-draft',
         'in_subset': ['conditional_extension']})

    action_type_ref: str = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['ActionExecution']} })
    target_refs: list[str] = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['ActionExecution']} })
    requested_by_ref: Optional[str] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['ActionExecution']} })
    executed_by_ref: Optional[str] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['ActionExecution']} })
    operation_key: str = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['ActionExecution']} })
    requested_at: datetime  = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['ActionExecution']} })
    started_at: Optional[datetime ] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['ActionExecution']} })
    completed_at: Optional[datetime ] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['ActionExecution']} })
    execution_state: ExecutionState = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['ActionExecution']} })
    verification_state: VerificationState = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['Task', 'Case', 'ActionExecution']} })
    id: str = Field(default=..., description="""읽기용 논리 식별자. 기존 SB/원본 ID와 namespace를 먼저 보존한다. 신규 중앙 ID 발급은 요구하거나 승인하지 않는다. 저장소별 ID 충돌 검증은 별도.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    label: Optional[str] = Field(default=None, description="""표시명. 동일성 키나 접근 권한 근거가 아니다.""", json_schema_extra = { "linkml_meta": {'domain_of': ['SBEntityRef', 'Record']} })
    record_state: RecordState = Field(default=..., json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    recorded_at: datetime  = Field(default=..., description="""이 레코드가 등록부에 기록된 시각. 결정·효력·원문 수정·관측 시각과 다름. 이것만으로 등록부 버전 이력/이중 시간 모델이 구현된 것은 아님.""", json_schema_extra = { "linkml_meta": {'domain_of': ['SBLifeEventProjection',
                       'SBRelationJournalProjection',
                       'Record']} })
    access_review: AccessReview = Field(default=..., description="""검토 상태 메타데이터. checked 자체가 ACL 집행이나 영구 접근 허용을 뜻하지 않음.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    access_policy_refs: Optional[list[str]] = Field(default=None, description="""실제 정책/ACL 판정 근거 참조. 이 필드만으로 권한을 집행하지 않음.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })
    authority_assignment_refs: Optional[list[str]] = Field(default=None, description="""필드별 권위 후보/승인 참조. 없으면 정본 미확정.""", json_schema_extra = { "linkml_meta": {'domain_of': ['Record']} })


class OntologyDataset(ConfiguredBaseModel):
    """
    전체 범위의 검토/교환 컨테이너. 각 ID는 한 객체를 식별하며 교차 참조 무결성과 보안은 별도 검증한다.
    """
    linkml_meta: ClassVar[LinkMLMeta] = LinkMLMeta({'comments': ['native SB 읽기 projection만 포함할 수도 있다. 모든 논리 확장 클래스를 실체화할 의무가 없으며 '
                      '원본이나 별도 DB에 쓰는 importer가 아니다.',
                      '보안 정책·컨텍스트가 다른 회사/개인 자료를 이 container 하나에 섞는 것은 별도 권한·목적 검증 없이는 '
                      '허용되지 않는다.'],
         'from_schema': 'https://example.org/blro-sb-first-ontology-draft',
         'tree_root': True})

    customers: Optional[list[Customer]] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['OntologyDataset']} })
    sites: Optional[list[Site]] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['OntologyDataset']} })
    assets: Optional[list[Asset]] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['OntologyDataset']} })
    products: Optional[list[Product]] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['OntologyDataset']} })
    projects: Optional[list[Project]] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['OntologyDataset']} })
    quotes: Optional[list[Quote]] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['OntologyDataset']} })
    documents: Optional[list[Document]] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['OntologyDataset']} })
    messages: Optional[list[Message]] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['OntologyDataset']} })
    tasks: Optional[list[Task]] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['OntologyDataset']} })
    incidents: Optional[list[Incident]] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['OntologyDataset']} })
    decisions: Optional[list[Decision]] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['OntologyDataset']} })
    actors: Optional[list[Actor]] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['OntologyDataset']} })
    source_objects: Optional[list[SourceObject]] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['OntologyDataset']} })
    source_versions: Optional[list[SourceVersion]] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['OntologyDataset']} })
    evidence: Optional[list[Evidence]] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['SBRelationJournalProjection', 'OntologyDataset']} })
    claims: Optional[list[Claim]] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['OntologyDataset']} })
    cases: Optional[list[Case]] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['OntologyDataset']} })
    entity_mappings: Optional[list[EntityMapping]] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['OntologyDataset']} })
    aliases: Optional[list[AliasAssertion]] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['OntologyDataset']} })
    relations: Optional[list[QualifiedRelation]] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['OntologyDataset']} })
    quote_lines: Optional[list[QuoteLine]] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['OntologyDataset']} })
    field_authorities: Optional[list[FieldAuthority]] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['OntologyDataset']} })
    knowledge_items: Optional[list[KnowledgeItem]] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['OntologyDataset']} })
    action_types: Optional[list[ActionType]] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['OntologyDataset']} })
    action_executions: Optional[list[ActionExecution]] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['OntologyDataset']} })
    sb_entity_refs: Optional[list[SBEntityRef]] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['OntologyDataset']} })
    sb_life_events: Optional[list[SBLifeEventProjection]] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['OntologyDataset']} })
    sb_relation_journal: Optional[list[SBRelationJournalProjection]] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['OntologyDataset']} })
    sb_text_decisions: Optional[list[SBTextDecisionProjection]] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['OntologyDataset']} })
    sb_source_policies: Optional[list[SBSourcePolicyProjection]] = Field(default=None, json_schema_extra = { "linkml_meta": {'domain_of': ['OntologyDataset']} })


# Model rebuild
# see https://pydantic-docs.helpmanual.io/usage/models/#rebuilding-a-model
SBEntityRef.model_rebuild()
SBEvidenceRef.model_rebuild()
SBLifeEventProjection.model_rebuild()
SBRelationBody.model_rebuild()
SBRelationJournalProjection.model_rebuild()
SBTextDecisionProjection.model_rebuild()
SBSourcePolicyProjection.model_rebuild()
SBReuseBinding.model_rebuild()
Record.model_rebuild()
BusinessEntity.model_rebuild()
Assertion.model_rebuild()
Customer.model_rebuild()
Site.model_rebuild()
Asset.model_rebuild()
Product.model_rebuild()
Project.model_rebuild()
Quote.model_rebuild()
Document.model_rebuild()
Message.model_rebuild()
Task.model_rebuild()
Incident.model_rebuild()
Decision.model_rebuild()
Actor.model_rebuild()
SourceObject.model_rebuild()
SourceVersion.model_rebuild()
Evidence.model_rebuild()
Claim.model_rebuild()
Case.model_rebuild()
EntityMapping.model_rebuild()
AliasAssertion.model_rebuild()
QualifiedRelation.model_rebuild()
QuoteLine.model_rebuild()
FieldAuthority.model_rebuild()
KnowledgeItem.model_rebuild()
ActionType.model_rebuild()
ActionExecution.model_rebuild()
OntologyDataset.model_rebuild()
