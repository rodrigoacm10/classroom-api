from sqlalchemy.ext.asyncio import AsyncSession

from modules.assistant.application.tool_executor import AssistantToolExecutor
from modules.attendance.application.use_cases.get_attendance_metrics import (
    GetAttendanceMetricsUseCase,
)
from modules.attendance.application.use_cases.get_session import GetAttendanceSessionUseCase
from modules.attendance.application.use_cases.list_session_roster import ListSessionRosterUseCase
from modules.attendance.application.use_cases.list_tenant_sessions import (
    ListTenantAttendanceSessionsUseCase,
)
from modules.attendance.infra.repositories.record_sqlalchemy_repository import (
    RecordSQLAlchemyRepository,
)
from modules.attendance.infra.repositories.session_sqlalchemy_repository import (
    SessionSQLAlchemyRepository,
)
from modules.report.application.use_cases.generate_class_report import GenerateClassReportUseCase
from modules.report.application.use_cases.get_dashboard_metrics import GetDashboardMetricsUseCase
from modules.report.application.use_cases.get_student_report import GetStudentReportUseCase
from modules.report.infra.repositories.dashboard_metrics_sqlalchemy_repository import (
    DashboardMetricsSQLAlchemyRepository,
)
from modules.report.infra.repositories.report_data_repository import ReportDataRepository
from modules.report.infra.repositories.report_generation_log_repository import (
    ReportGenerationLogRepository,
)
from modules.report.infra.strategy_factory import get_report_compute_strategy
from modules.room.application.use_cases.get_room_metrics import GetRoomMetricsUseCase
from modules.room.application.use_cases.list_rooms import ListRoomsUseCase
from modules.room.infra.repositories.room_sqlalchemy_repository import RoomSQLAlchemyRepository
from modules.subject_class.application.use_cases.list_subject_classes import (
    ListSubjectClassesUseCase,
)
from modules.subject_class.infra.repositories.subject_class_sqlalchemy_repository import (
    SubjectClassSQLAlchemyRepository,
)
from modules.tenant.application.use_cases.get_members_metrics import GetMembersMetricsUseCase
from modules.tenant.application.use_cases.get_tenant_invites_metrics import (
    GetTenantInvitesMetricsUseCase,
)
from modules.tenant.application.use_cases.list_students import ListStudentsUseCase
from modules.tenant.infra.repositories.tenant_invite_sqlalchemy_repository import (
    TenantInviteSQLAlchemyRepository,
)
from modules.tenant.infra.repositories.tenant_member_sqlalchemy_repository import (
    TenantMemberSQLAlchemyRepository,
)
from modules.tenant.infra.repositories.tenant_sqlalchemy_repository import (
    TenantSQLAlchemyRepository,
)


def build_assistant_tool_executor(db: AsyncSession) -> AssistantToolExecutor:
    """Instancia o executor de ferramentas operacionais read-only com os repositórios da sessão."""
    tenant_repo = TenantSQLAlchemyRepository(session=db)
    member_repo = TenantMemberSQLAlchemyRepository(session=db)
    invite_repo = TenantInviteSQLAlchemyRepository(session=db)
    subject_class_repo = SubjectClassSQLAlchemyRepository(session=db)
    session_repo = SessionSQLAlchemyRepository(session=db)
    record_repo = RecordSQLAlchemyRepository(session=db)
    room_repo = RoomSQLAlchemyRepository(session=db)
    dashboard_metrics_repo = DashboardMetricsSQLAlchemyRepository(session=db)
    report_data_repo = ReportDataRepository(session=db)
    report_log_repo = ReportGenerationLogRepository(session=db)

    return AssistantToolExecutor(
        get_dashboard_metrics=GetDashboardMetricsUseCase(
            metrics_repo=dashboard_metrics_repo,
            tenant_repo=tenant_repo,
        ),
        get_attendance_metrics=GetAttendanceMetricsUseCase(
            session_repo=session_repo,
            tenant_repo=tenant_repo,
        ),
        list_subject_classes=ListSubjectClassesUseCase(
            subject_class_repo=subject_class_repo,
            tenant_repo=tenant_repo,
            member_repo=member_repo,
        ),
        generate_class_report=GenerateClassReportUseCase(
            report_data_repo=report_data_repo,
            subject_class_repo=subject_class_repo,
            tenant_repo=tenant_repo,
            compute_strategy=get_report_compute_strategy(),
            log_repo=report_log_repo,
        ),
        list_tenant_sessions=ListTenantAttendanceSessionsUseCase(
            session_repo=session_repo,
            tenant_repo=tenant_repo,
        ),
        get_session=GetAttendanceSessionUseCase(
            session_repo=session_repo,
            subject_class_repo=subject_class_repo,
            tenant_repo=tenant_repo,
        ),
        list_session_roster=ListSessionRosterUseCase(
            record_repo=record_repo,
            session_repo=session_repo,
            subject_class_repo=subject_class_repo,
            tenant_repo=tenant_repo,
        ),
        list_students=ListStudentsUseCase(
            tenant_repo=tenant_repo,
            member_repo=member_repo,
        ),
        get_student_report=GetStudentReportUseCase(
            report_data_repo=report_data_repo,
            subject_class_repo=subject_class_repo,
            tenant_repo=tenant_repo,
        ),
        list_rooms=ListRoomsUseCase(
            room_repo=room_repo,
            tenant_repo=tenant_repo,
        ),
        get_room_metrics=GetRoomMetricsUseCase(
            room_repo=room_repo,
            tenant_repo=tenant_repo,
        ),
        get_members_metrics=GetMembersMetricsUseCase(
            tenant_repo=tenant_repo,
            member_repo=member_repo,
        ),
        get_tenant_invites_metrics=GetTenantInvitesMetricsUseCase(
            tenant_repo=tenant_repo,
            invite_repo=invite_repo,
        ),
        subject_class_repo=subject_class_repo,
        member_repo=member_repo,
    )
