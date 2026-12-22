from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, UploadFile, status
from sqlalchemy.ext.asyncio import AsyncSession

from infra.database.session import get_db
from infra.storage.storage_factory import create_storage_service
from modules.attendance.application.use_cases.cancel_session import (
    CancelAttendanceSessionInput,
    CancelAttendanceSessionUseCase,
)
from modules.attendance.application.use_cases.close_session import (
    CloseAttendanceSessionInput,
    CloseAttendanceSessionUseCase,
)
from modules.attendance.application.use_cases.confirm_attendance import (
    ConfirmAttendanceInput,
    ConfirmAttendanceUseCase,
)
from modules.attendance.application.use_cases.get_attendance_metrics import (
    GetAttendanceMetricsInput,
    GetAttendanceMetricsUseCase,
)
from modules.attendance.application.use_cases.get_record import (
    GetAttendanceRecordInput,
    GetAttendanceRecordUseCase,
)
from modules.attendance.application.use_cases.get_session import (
    GetAttendanceSessionInput,
    GetAttendanceSessionUseCase,
)
from modules.attendance.application.use_cases.list_active_sessions import (
    ListActiveAttendanceSessionsUseCase,
    ListActiveSessionsInput,
)
from modules.attendance.application.use_cases.list_records import (
    ListAttendanceRecordsInput,
    ListAttendanceRecordsUseCase,
)
from modules.attendance.application.use_cases.list_session_roster import (
    ListSessionRosterInput,
    ListSessionRosterUseCase,
)
from modules.attendance.application.use_cases.list_sessions import (
    ListAttendanceSessionsInput,
    ListAttendanceSessionsUseCase,
)
from modules.attendance.application.use_cases.list_student_active_sessions import (
    ListStudentActiveSessionsInput,
    ListStudentActiveSessionsUseCase,
)
from modules.attendance.application.use_cases.list_student_attendance_history import (
    ListStudentAttendanceHistoryInput,
    ListStudentAttendanceHistoryUseCase,
)
from modules.attendance.application.use_cases.list_tenant_sessions import (
    ListTenantAttendanceSessionsInput,
    ListTenantAttendanceSessionsUseCase,
)
from modules.attendance.application.use_cases.open_session import (
    OpenAttendanceSessionInput,
    OpenAttendanceSessionUseCase,
)
from modules.attendance.application.use_cases.review_record import (
    ReviewAttendanceRecordInput,
    ReviewAttendanceRecordUseCase,
)
from modules.attendance.application.use_cases.upload_evidence_photo import (
    UploadEvidencePhotoInput,
    UploadEvidencePhotoUseCase,
)
from modules.attendance.infra.repositories.evidence_photo_upload_sqlalchemy_repository import (
    EvidencePhotoUploadSQLAlchemyRepository,
)
from modules.attendance.infra.repositories.record_sqlalchemy_repository import (
    RecordSQLAlchemyRepository,
)
from modules.attendance.infra.repositories.session_sqlalchemy_repository import (
    SessionSQLAlchemyRepository,
)
from modules.attendance.interface.schemas.record_schemas import (
    AttendanceRecordResponse,
    ConfirmAttendanceRequest,
    ReviewAttendanceRecordRequest,
    SessionRosterItemResponse,
)
from modules.attendance.interface.schemas.session_schemas import (
    ActiveAttendanceSessionResponse,
    AttendanceMetricsResponse,
    AttendanceSessionResponse,
    CreateAttendanceSessionRequest,
    StudentActiveAttendanceSessionResponse,
    StudentAttendanceHistoryItemResponse,
)
from modules.enrollment.infra.repositories.enrollment_sqlalchemy_repository import (
    EnrollmentSQLAlchemyRepository,
)
from modules.room.infra.repositories.room_sqlalchemy_repository import RoomSQLAlchemyRepository
from modules.subject_class.infra.repositories.subject_class_sqlalchemy_repository import (
    SubjectClassSQLAlchemyRepository,
)
from modules.tenant.infra.repositories.tenant_member_sqlalchemy_repository import (
    TenantMemberSQLAlchemyRepository,
)
from modules.tenant.infra.repositories.tenant_sqlalchemy_repository import (
    TenantSQLAlchemyRepository,
)
from security.dependencies.current_user import (
    AuthContext,
    get_auth_context,
    get_current_tenant_id,
    get_tenant_token_auth_context,
)
from security.dependencies.require_role import require_role
from shared.enums.record_status import RecordStatus
from shared.enums.session_status import SessionStatus
from shared.enums.user_role import UserRole
from shared.events.event_dispatcher import EventDispatcher
from shared.pagination import PageResponse, PaginationParams, get_pagination_params

router = APIRouter(
    prefix="/subject-classes/{subject_class_id}/attendance-sessions",
    tags=["attendance"],
)


@router.post(
    "",
    response_model=AttendanceSessionResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_role(UserRole.ADMIN, UserRole.PROFESSOR))],
)
async def open_attendance_session(
    subject_class_id: UUID,
    body: CreateAttendanceSessionRequest,
    request: Request,
    tenant_id: UUID = Depends(get_current_tenant_id),
    auth: AuthContext = Depends(get_auth_context),
    db: AsyncSession = Depends(get_db),
) -> AttendanceSessionResponse:
    """Abre uma nova sessão de chamada para a turma com código do dia e janela de expiração."""
    session_repo = SessionSQLAlchemyRepository(session=db)
    subject_class_repo = SubjectClassSQLAlchemyRepository(session=db)
    tenant_repo = TenantSQLAlchemyRepository(session=db)
    member_repo = TenantMemberSQLAlchemyRepository(session=db)
    room_repo = RoomSQLAlchemyRepository(session=db)
    event_dispatcher: EventDispatcher = request.app.state.event_dispatcher

    use_case = OpenAttendanceSessionUseCase(
        session_repo=session_repo,
        subject_class_repo=subject_class_repo,
        tenant_repo=tenant_repo,
        member_repo=member_repo,
        room_repo=room_repo,
        event_dispatcher=event_dispatcher,
    )

    session = await use_case.execute(
        OpenAttendanceSessionInput(
            tenant_id=tenant_id,
            subject_class_id=subject_class_id,
            user_id=auth.user.id,
            user_role=auth.role,
            room_id=body.room_id,
            duration_minutes=body.duration_minutes,
            use_professor_location=body.use_professor_location,
            latitude=body.latitude,
            longitude=body.longitude,
            tolerance_radius_meters=body.tolerance_radius_meters,
        )
    )
    return AttendanceSessionResponse.model_validate(session)


@router.get("", response_model=PageResponse[AttendanceSessionResponse])
async def list_attendance_sessions(
    subject_class_id: UUID,
    tenant_id: UUID = Depends(get_current_tenant_id),
    pagination: PaginationParams = Depends(get_pagination_params),
    session_status: SessionStatus | None = Query(
        None,
        alias="status",
        description="Filtrar por status da chamada (open, closed, cancelled)",
    ),
    opened_after: datetime | None = Query(
        None,
        description="Filtrar por chamadas abertas a partir desta data (ISO-8601)",
    ),
    opened_before: datetime | None = Query(
        None,
        description="Filtrar por chamadas abertas até esta data (ISO-8601)",
    ),
    db: AsyncSession = Depends(get_db),
) -> PageResponse[AttendanceSessionResponse]:
    """Lista sessões de chamada de uma turma com paginação offset e filtro por período e status."""
    session_repo = SessionSQLAlchemyRepository(session=db)
    subject_class_repo = SubjectClassSQLAlchemyRepository(session=db)
    tenant_repo = TenantSQLAlchemyRepository(session=db)

    use_case = ListAttendanceSessionsUseCase(
        session_repo=session_repo,
        subject_class_repo=subject_class_repo,
        tenant_repo=tenant_repo,
    )

    page = await use_case.execute(
        ListAttendanceSessionsInput(
            tenant_id=tenant_id,
            subject_class_id=subject_class_id,
            pagination=pagination,
            status=session_status,
            opened_after=opened_after,
            opened_before=opened_before,
        )
    )
    items = [AttendanceSessionResponse.model_validate(s) for s in page.items]
    return PageResponse.of(page, items)


@router.get("/{session_id}", response_model=AttendanceSessionResponse)
async def get_attendance_session(
    subject_class_id: UUID,
    session_id: UUID,
    tenant_id: UUID = Depends(get_current_tenant_id),
    db: AsyncSession = Depends(get_db),
) -> AttendanceSessionResponse:
    """Retorna os detalhes de uma sessão de chamada específica."""
    session_repo = SessionSQLAlchemyRepository(session=db)
    subject_class_repo = SubjectClassSQLAlchemyRepository(session=db)
    tenant_repo = TenantSQLAlchemyRepository(session=db)

    use_case = GetAttendanceSessionUseCase(
        session_repo=session_repo,
        subject_class_repo=subject_class_repo,
        tenant_repo=tenant_repo,
    )

    session = await use_case.execute(
        GetAttendanceSessionInput(
            tenant_id=tenant_id,
            subject_class_id=subject_class_id,
            session_id=session_id,
        )
    )
    return AttendanceSessionResponse.model_validate(session)


@router.patch(
    "/{session_id}/close",
    response_model=AttendanceSessionResponse,
    dependencies=[Depends(require_role(UserRole.ADMIN, UserRole.PROFESSOR))],
)
async def close_attendance_session(
    subject_class_id: UUID,
    session_id: UUID,
    request: Request,
    tenant_id: UUID = Depends(get_current_tenant_id),
    auth: AuthContext = Depends(get_auth_context),
    db: AsyncSession = Depends(get_db),
) -> AttendanceSessionResponse:
    """Encerra manualmente uma chamada em aberto."""
    session_repo = SessionSQLAlchemyRepository(session=db)
    subject_class_repo = SubjectClassSQLAlchemyRepository(session=db)
    tenant_repo = TenantSQLAlchemyRepository(session=db)
    member_repo = TenantMemberSQLAlchemyRepository(session=db)
    event_dispatcher: EventDispatcher = request.app.state.event_dispatcher

    use_case = CloseAttendanceSessionUseCase(
        session_repo=session_repo,
        subject_class_repo=subject_class_repo,
        tenant_repo=tenant_repo,
        member_repo=member_repo,
        event_dispatcher=event_dispatcher,
    )

    session = await use_case.execute(
        CloseAttendanceSessionInput(
            tenant_id=tenant_id,
            subject_class_id=subject_class_id,
            session_id=session_id,
            user_id=auth.user.id,
            user_role=auth.role,
        )
    )
    return AttendanceSessionResponse.model_validate(session)


@router.patch(
    "/{session_id}/cancel",
    response_model=AttendanceSessionResponse,
    dependencies=[Depends(require_role(UserRole.ADMIN, UserRole.PROFESSOR))],
)
async def cancel_attendance_session(
    subject_class_id: UUID,
    session_id: UUID,
    tenant_id: UUID = Depends(get_current_tenant_id),
    auth: AuthContext = Depends(get_auth_context),
    db: AsyncSession = Depends(get_db),
) -> AttendanceSessionResponse:
    """Cancela manualmente uma chamada em aberto."""
    session_repo = SessionSQLAlchemyRepository(session=db)
    subject_class_repo = SubjectClassSQLAlchemyRepository(session=db)
    tenant_repo = TenantSQLAlchemyRepository(session=db)
    member_repo = TenantMemberSQLAlchemyRepository(session=db)

    use_case = CancelAttendanceSessionUseCase(
        session_repo=session_repo,
        subject_class_repo=subject_class_repo,
        tenant_repo=tenant_repo,
        member_repo=member_repo,
    )

    session = await use_case.execute(
        CancelAttendanceSessionInput(
            tenant_id=tenant_id,
            subject_class_id=subject_class_id,
            session_id=session_id,
            user_id=auth.user.id,
            user_role=auth.role,
        )
    )
    return AttendanceSessionResponse.model_validate(session)


@router.post(
    "/{session_id}/evidence-photo",
    status_code=status.HTTP_201_CREATED,
)
async def upload_session_evidence_photo(
    subject_class_id: UUID,
    session_id: UUID,
    photo: UploadFile,
    tenant_id: UUID = Depends(get_current_tenant_id),
    db: AsyncSession = Depends(get_db),
) -> dict[str, str]:
    """Faz upload de uma foto de evidência para uma sessão de chamada aberta, retornando a URL pública."""
    file_bytes = await photo.read()

    session_repo = SessionSQLAlchemyRepository(session=db)
    upload_repo = EvidencePhotoUploadSQLAlchemyRepository(session=db)
    storage_service = create_storage_service()

    use_case = UploadEvidencePhotoUseCase(
        session_repo=session_repo,
        upload_repo=upload_repo,
        storage_service=storage_service,
    )

    result = await use_case.execute(
        UploadEvidencePhotoInput(
            tenant_id=tenant_id,
            subject_class_id=subject_class_id,
            session_id=session_id,
            file_bytes=file_bytes,
            content_type=photo.content_type or "application/octet-stream",
        )
    )
    return {"url": result.url}


@router.post(
    "/{session_id}/confirm",
    response_model=AttendanceRecordResponse,
    status_code=status.HTTP_201_CREATED,
)
async def confirm_attendance(
    subject_class_id: UUID,
    session_id: UUID,
    body: ConfirmAttendanceRequest,
    request: Request,
    auth: AuthContext = Depends(get_tenant_token_auth_context),
    db: AsyncSession = Depends(get_db),
) -> AttendanceRecordResponse:
    """Confirma presença de um aluno matriculado validando código e geolocalização."""
    assert auth.tenant_id is not None
    tenant_id = auth.tenant_id
    session_repo = SessionSQLAlchemyRepository(session=db)
    record_repo = RecordSQLAlchemyRepository(session=db)
    subject_class_repo = SubjectClassSQLAlchemyRepository(session=db)
    tenant_repo = TenantSQLAlchemyRepository(session=db)
    member_repo = TenantMemberSQLAlchemyRepository(session=db)
    enrollment_repo = EnrollmentSQLAlchemyRepository(session=db)
    room_repo = RoomSQLAlchemyRepository(session=db)
    upload_repo = EvidencePhotoUploadSQLAlchemyRepository(session=db)
    storage_service = create_storage_service()

    use_case = ConfirmAttendanceUseCase(
        session_repo=session_repo,
        record_repo=record_repo,
        subject_class_repo=subject_class_repo,
        tenant_repo=tenant_repo,
        member_repo=member_repo,
        enrollment_repo=enrollment_repo,
        room_repo=room_repo,
        upload_repo=upload_repo,
        storage_service=storage_service,
    )

    ip_address = request.client.host if request.client else None
    user_agent = request.headers.get("user-agent")

    record = await use_case.execute(
        ConfirmAttendanceInput(
            tenant_id=tenant_id,
            subject_class_id=subject_class_id,
            session_id=session_id,
            user_id=auth.user.id,
            day_code=body.day_code,
            latitude=body.latitude,
            longitude=body.longitude,
            gps_accuracy_meters=body.gps_accuracy_meters,
            device_id=body.device_id,
            ip_address=ip_address,
            user_agent=user_agent,
            device_info=body.device_info,
            evidence_photo_url=body.evidence_photo_url,
        )
    )
    return AttendanceRecordResponse.model_validate(record)


@router.get(
    "/{session_id}/records",
    response_model=list[AttendanceRecordResponse],
)
async def list_attendance_records(
    subject_class_id: UUID,
    session_id: UUID,
    tenant_id: UUID = Depends(get_current_tenant_id),
    record_status: RecordStatus | None = None,
    db: AsyncSession = Depends(get_db),
) -> list[AttendanceRecordResponse]:
    """Lista todos os registros de presença de uma sessão, com suporte a filtro por status de auditoria."""
    record_repo = RecordSQLAlchemyRepository(session=db)
    session_repo = SessionSQLAlchemyRepository(session=db)
    subject_class_repo = SubjectClassSQLAlchemyRepository(session=db)
    tenant_repo = TenantSQLAlchemyRepository(session=db)

    use_case = ListAttendanceRecordsUseCase(
        record_repo=record_repo,
        session_repo=session_repo,
        subject_class_repo=subject_class_repo,
        tenant_repo=tenant_repo,
    )

    records = await use_case.execute(
        ListAttendanceRecordsInput(
            tenant_id=tenant_id,
            subject_class_id=subject_class_id,
            session_id=session_id,
            record_status=record_status,
        )
    )
    return [AttendanceRecordResponse.model_validate(r) for r in records]


@router.get(
    "/{session_id}/roster",
    response_model=list[SessionRosterItemResponse],
    dependencies=[Depends(require_role(UserRole.ADMIN, UserRole.PROFESSOR))],
)
async def list_session_roster(
    subject_class_id: UUID,
    session_id: UUID,
    tenant_id: UUID = Depends(get_current_tenant_id),
    db: AsyncSession = Depends(get_db),
) -> list[SessionRosterItemResponse]:
    """Lista todos os alunos ativos da turma na chamada, com horário, distância e status quando houver presença."""
    record_repo = RecordSQLAlchemyRepository(session=db)
    session_repo = SessionSQLAlchemyRepository(session=db)
    subject_class_repo = SubjectClassSQLAlchemyRepository(session=db)
    tenant_repo = TenantSQLAlchemyRepository(session=db)

    use_case = ListSessionRosterUseCase(
        record_repo=record_repo,
        session_repo=session_repo,
        subject_class_repo=subject_class_repo,
        tenant_repo=tenant_repo,
    )
    roster = await use_case.execute(
        ListSessionRosterInput(
            tenant_id=tenant_id,
            subject_class_id=subject_class_id,
            session_id=session_id,
        )
    )
    return [SessionRosterItemResponse.model_validate(item) for item in roster]


@router.get(
    "/{session_id}/records/{record_id}",
    response_model=AttendanceRecordResponse,
)
async def get_attendance_record(
    subject_class_id: UUID,
    session_id: UUID,
    record_id: UUID,
    tenant_id: UUID = Depends(get_current_tenant_id),
    db: AsyncSession = Depends(get_db),
) -> AttendanceRecordResponse:
    """Retorna os detalhes de um registro de presença específico."""
    record_repo = RecordSQLAlchemyRepository(session=db)
    session_repo = SessionSQLAlchemyRepository(session=db)
    subject_class_repo = SubjectClassSQLAlchemyRepository(session=db)
    tenant_repo = TenantSQLAlchemyRepository(session=db)

    use_case = GetAttendanceRecordUseCase(
        record_repo=record_repo,
        session_repo=session_repo,
        subject_class_repo=subject_class_repo,
        tenant_repo=tenant_repo,
    )

    record = await use_case.execute(
        GetAttendanceRecordInput(
            tenant_id=tenant_id,
            subject_class_id=subject_class_id,
            session_id=session_id,
            record_id=record_id,
        )
    )
    return AttendanceRecordResponse.model_validate(record)


@router.patch(
    "/{session_id}/records/{record_id}/review",
    response_model=AttendanceRecordResponse,
    dependencies=[Depends(require_role(UserRole.ADMIN, UserRole.PROFESSOR))],
)
async def review_attendance_record(
    subject_class_id: UUID,
    session_id: UUID,
    record_id: UUID,
    body: ReviewAttendanceRecordRequest,
    tenant_id: UUID = Depends(get_current_tenant_id),
    auth: AuthContext = Depends(get_auth_context),
    db: AsyncSession = Depends(get_db),
) -> AttendanceRecordResponse:
    """Permite ao professor ou admin aprovar ou rejeitar um registro de presença irregular."""
    record_repo = RecordSQLAlchemyRepository(session=db)
    session_repo = SessionSQLAlchemyRepository(session=db)
    subject_class_repo = SubjectClassSQLAlchemyRepository(session=db)
    tenant_repo = TenantSQLAlchemyRepository(session=db)
    member_repo = TenantMemberSQLAlchemyRepository(session=db)

    use_case = ReviewAttendanceRecordUseCase(
        record_repo=record_repo,
        session_repo=session_repo,
        subject_class_repo=subject_class_repo,
        tenant_repo=tenant_repo,
        member_repo=member_repo,
    )

    record = await use_case.execute(
        ReviewAttendanceRecordInput(
            tenant_id=tenant_id,
            subject_class_id=subject_class_id,
            session_id=session_id,
            record_id=record_id,
            user_id=auth.user.id,
            user_role=auth.role,
            decision=body.decision,
            note=body.note,
        )
    )
    return AttendanceRecordResponse.model_validate(record)


active_sessions_router = APIRouter(
    prefix="/attendance-sessions",
    tags=["attendance"],
)


@active_sessions_router.get(
    "/active/me",
    response_model=list[StudentActiveAttendanceSessionResponse],
    dependencies=[Depends(require_role(UserRole.ALUNO))],
)
async def list_my_active_attendance_sessions(
    tenant_id: UUID = Depends(get_current_tenant_id),
    auth: AuthContext = Depends(get_auth_context),
    db: AsyncSession = Depends(get_db),
) -> list[StudentActiveAttendanceSessionResponse]:
    """Consulta chamadas abertas no momento para o aluno autenticado nas turmas em que está matriculado."""
    session_repo = SessionSQLAlchemyRepository(session=db)
    tenant_repo = TenantSQLAlchemyRepository(session=db)
    member_repo = TenantMemberSQLAlchemyRepository(session=db)

    use_case = ListStudentActiveSessionsUseCase(
        session_repo=session_repo,
        tenant_repo=tenant_repo,
        member_repo=member_repo,
    )

    sessions = await use_case.execute(
        ListStudentActiveSessionsInput(
            tenant_id=tenant_id,
            user_id=auth.user.id,
            user_role=auth.role,
        )
    )

    return [StudentActiveAttendanceSessionResponse.model_validate(s) for s in sessions]


@active_sessions_router.get(
    "/history/me",
    response_model=PageResponse[StudentAttendanceHistoryItemResponse],
    dependencies=[Depends(require_role(UserRole.ALUNO))],
)
async def list_my_attendance_history(
    pagination: PaginationParams = Depends(get_pagination_params),
    subject_class_id: UUID | None = Query(
        None, description="Filtrar por ID de uma turma específica (opcional)"
    ),
    session_status: SessionStatus | None = Query(
        None, alias="status", description="Filtrar por status da chamada (open, closed, cancelled)"
    ),
    opened_after: datetime | None = Query(
        None, description="Filtrar por chamadas abertas a partir desta data (ISO-8601)"
    ),
    opened_before: datetime | None = Query(
        None, description="Filtrar por chamadas abertas até esta data (ISO-8601)"
    ),
    tenant_id: UUID = Depends(get_current_tenant_id),
    auth: AuthContext = Depends(get_auth_context),
    db: AsyncSession = Depends(get_db),
) -> PageResponse[StudentAttendanceHistoryItemResponse]:
    """Consulta o histórico paginado de chamadas do aluno autenticado com status de presença."""
    session_repo = SessionSQLAlchemyRepository(session=db)
    tenant_repo = TenantSQLAlchemyRepository(session=db)
    member_repo = TenantMemberSQLAlchemyRepository(session=db)

    use_case = ListStudentAttendanceHistoryUseCase(
        session_repo=session_repo,
        tenant_repo=tenant_repo,
        member_repo=member_repo,
    )

    page = await use_case.execute(
        ListStudentAttendanceHistoryInput(
            tenant_id=tenant_id,
            user_id=auth.user.id,
            user_role=auth.role,
            pagination=pagination,
            subject_class_id=subject_class_id,
            status=session_status,
            opened_after=opened_after,
            opened_before=opened_before,
        )
    )

    items = [StudentAttendanceHistoryItemResponse.model_validate(item) for item in page.items]
    return PageResponse.of(page, items)


student_attendance_history_router = APIRouter(
    prefix="/members/{member_id}/attendance-history",
    tags=["attendance"],
)


@student_attendance_history_router.get(
    "",
    response_model=PageResponse[StudentAttendanceHistoryItemResponse],
    dependencies=[Depends(require_role(UserRole.ADMIN, UserRole.COORDENADOR, UserRole.PROFESSOR))],
)
@active_sessions_router.get(
    "/history/student/{tenant_member_id}",
    response_model=PageResponse[StudentAttendanceHistoryItemResponse],
    dependencies=[Depends(require_role(UserRole.ADMIN, UserRole.COORDENADOR, UserRole.PROFESSOR))],
)
async def list_member_attendance_history(
    member_id: UUID | None = None,
    tenant_member_id: UUID | None = None,
    pagination: PaginationParams = Depends(get_pagination_params),
    subject_class_id: UUID | None = Query(
        None, description="Filtrar por ID de uma turma específica (opcional)"
    ),
    session_status: SessionStatus | None = Query(
        None, alias="status", description="Filtrar por status da chamada (open, closed, cancelled)"
    ),
    opened_after: datetime | None = Query(
        None, description="Filtrar por chamadas abertas a partir desta data (ISO-8601)"
    ),
    opened_before: datetime | None = Query(
        None, description="Filtrar por chamadas abertas até esta data (ISO-8601)"
    ),
    tenant_id: UUID = Depends(get_current_tenant_id),
    auth: AuthContext = Depends(get_auth_context),
    db: AsyncSession = Depends(get_db),
) -> PageResponse[StudentAttendanceHistoryItemResponse]:
    """Consulta o histórico paginado de chamadas de um aluno específico no tenant ativo."""
    target_id = member_id or tenant_member_id
    if not target_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="ID do membro da instituição não informado.",
        )

    session_repo = SessionSQLAlchemyRepository(session=db)
    tenant_repo = TenantSQLAlchemyRepository(session=db)
    member_repo = TenantMemberSQLAlchemyRepository(session=db)

    use_case = ListStudentAttendanceHistoryUseCase(
        session_repo=session_repo,
        tenant_repo=tenant_repo,
        member_repo=member_repo,
    )

    page = await use_case.execute(
        ListStudentAttendanceHistoryInput(
            tenant_id=tenant_id,
            user_id=auth.user.id,
            user_role=auth.role,
            target_tenant_member_id=target_id,
            pagination=pagination,
            subject_class_id=subject_class_id,
            status=session_status,
            opened_after=opened_after,
            opened_before=opened_before,
        )
    )

    items = [StudentAttendanceHistoryItemResponse.model_validate(item) for item in page.items]
    return PageResponse.of(page, items)


@active_sessions_router.get(
    "/active",
    response_model=list[ActiveAttendanceSessionResponse],
    dependencies=[Depends(require_role(UserRole.ADMIN, UserRole.COORDENADOR, UserRole.PROFESSOR))],
)
async def list_active_attendance_sessions(
    tenant_id: UUID = Depends(get_current_tenant_id),
    auth: AuthContext = Depends(get_auth_context),
    db: AsyncSession = Depends(get_db),
) -> list[ActiveAttendanceSessionResponse]:
    """Consulta chamadas abertas no momento. Se professor, lista apenas de suas turmas; se role maior, lista do tenant inteiro."""
    session_repo = SessionSQLAlchemyRepository(session=db)
    tenant_repo = TenantSQLAlchemyRepository(session=db)

    use_case = ListActiveAttendanceSessionsUseCase(
        session_repo=session_repo,
        tenant_repo=tenant_repo,
    )

    sessions = await use_case.execute(
        ListActiveSessionsInput(
            tenant_id=tenant_id,
            user_id=auth.user.id,
            user_role=auth.role,
        )
    )

    return [
        ActiveAttendanceSessionResponse(
            session_id=s.id,
            subject_class_id=s.subject_class_id,
            subject_class_name=s.subject_class.name if s.subject_class else "",
            discipline_name=s.subject_class.discipline_name if s.subject_class else "",
            day_code=s.day_code,
            room_id=s.room_id,
            room_name=s.room.name if s.room else None,
            opened_at=s.opened_at,
            expires_at=s.expires_at,
            duration_minutes=s.duration_minutes,
            present_count=s.confirmed_count,
            total_students=s.total_students,
        )
        for s in sessions
    ]


@active_sessions_router.get(
    "/metrics",
    response_model=AttendanceMetricsResponse,
    dependencies=[Depends(require_role(UserRole.ADMIN, UserRole.COORDENADOR, UserRole.PROFESSOR))],
)
async def get_attendance_metrics(
    days: int = Query(30, ge=1, le=365, description="Janela de dias para as métricas (padrão: 30)"),
    tenant_id: UUID = Depends(get_current_tenant_id),
    auth: AuthContext = Depends(get_auth_context),
    db: AsyncSession = Depends(get_db),
) -> AttendanceMetricsResponse:
    """Retorna métricas consolidadas de chamadas (total, taxa média, canceladas e última chamada)."""
    session_repo = SessionSQLAlchemyRepository(session=db)
    tenant_repo = TenantSQLAlchemyRepository(session=db)

    use_case = GetAttendanceMetricsUseCase(
        session_repo=session_repo,
        tenant_repo=tenant_repo,
    )

    metrics = await use_case.execute(
        GetAttendanceMetricsInput(
            tenant_id=tenant_id,
            user_id=auth.user.id,
            user_role=auth.role,
            days=days,
        )
    )

    return AttendanceMetricsResponse.model_validate(metrics)


@active_sessions_router.get(
    "",
    response_model=PageResponse[AttendanceSessionResponse],
    dependencies=[Depends(require_role(UserRole.ADMIN, UserRole.COORDENADOR, UserRole.PROFESSOR))],
)
async def list_attendance_sessions_by_tenant(
    tenant_id: UUID = Depends(get_current_tenant_id),
    pagination: PaginationParams = Depends(get_pagination_params),
    subject_class_id: UUID | None = Query(
        None,
        description="Filtrar por ID de uma turma específica (opcional)",
    ),
    session_status: SessionStatus | None = Query(
        None,
        alias="status",
        description="Filtrar por status da chamada (open, closed, cancelled)",
    ),
    exclude_status: SessionStatus | None = Query(
        None,
        alias="exclude_status",
        description="Excluir chamadas com este status (ex: open)",
    ),
    opened_after: datetime | None = Query(
        None,
        description="Filtrar por chamadas abertas a partir desta data (ISO-8601)",
    ),
    opened_before: datetime | None = Query(
        None,
        description="Filtrar por chamadas abertas até esta data (ISO-8601)",
    ),
    search: str | None = Query(
        None,
        description="Busca textual por nome da turma ou disciplina",
    ),
    sort: str = Query(
        "recent",
        description="Critério de ordenação ('recent', 'oldest')",
    ),
    auth: AuthContext = Depends(get_auth_context),
    db: AsyncSession = Depends(get_db),
) -> PageResponse[AttendanceSessionResponse]:
    """Lista sessões de chamada de todas as turmas do tenant/professor com paginação e filtros."""
    session_repo = SessionSQLAlchemyRepository(session=db)
    tenant_repo = TenantSQLAlchemyRepository(session=db)

    use_case = ListTenantAttendanceSessionsUseCase(
        session_repo=session_repo,
        tenant_repo=tenant_repo,
    )

    page = await use_case.execute(
        ListTenantAttendanceSessionsInput(
            tenant_id=tenant_id,
            user_id=auth.user.id,
            user_role=auth.role,
            pagination=pagination,
            subject_class_id=subject_class_id,
            status=session_status,
            exclude_status=exclude_status,
            opened_after=opened_after,
            opened_before=opened_before,
            search=search,
            sort=sort,
        )
    )

    items = [AttendanceSessionResponse.model_validate(item) for item in page.items]
    return PageResponse.of(page, items)
