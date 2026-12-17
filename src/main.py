import asyncio
import sys
from contextlib import asynccontextmanager
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded

from config.settings import settings
from infra.telemetry import setup_telemetry
from mcp_server.http_app import build_mcp_http_app
from modules.assistant.interface.router import router as assistant_router
from modules.attendance.application.handlers.attendance_notification_handler import (
    register_attendance_event_handlers,
)
from modules.attendance.interface.router import (
    active_sessions_router,
    student_attendance_history_router,
)
from modules.attendance.interface.router import (
    router as attendance_router,
)
from modules.auth.interface.router import router as auth_router
from modules.enrollment.interface.router import (
    member_enrollments_router,
    my_student_metrics_router,
    my_student_subject_classes_router,
    student_metrics_router,
    student_subject_classes_router,
)
from modules.enrollment.interface.router import (
    router as enrollment_router,
)
from modules.notification.interface.router import router as notification_router
from modules.report.interface.dashboard_router import router as dashboard_router
from modules.report.interface.router import router as report_router
from modules.room.interface.router import router as room_router
from modules.subject_class.interface.router import router as subject_class_router
from modules.tenant.interface.invite_router import invites_router, tenant_invites_router
from modules.tenant.interface.tenant_router import members_router
from modules.tenant.interface.tenant_router import router as tenant_router
from modules.user.interface.router import router as user_router
from security.rate_limiter import limiter
from shared.events.event_dispatcher import EventDispatcher
from shared.exception_handlers import register_exception_handlers


def create_event_dispatcher() -> EventDispatcher:
    """Cria e configura o EventDispatcher com os handlers registrados da aplicação."""
    dispatcher = EventDispatcher()
    register_attendance_event_handlers(dispatcher)
    return dispatcher


mcp_http_app = build_mcp_http_app()


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Inicializa recursos da aplicação no startup."""
    app.state.event_dispatcher = create_event_dispatcher()
    tracer_provider = setup_telemetry(
        service_name=settings.otel_service_name,
        otlp_endpoint=settings.otel_exporter_otlp_endpoint,
    )
    async with mcp_http_app.router.lifespan_context(mcp_http_app):
        yield
    if tracer_provider is not None:
        tracer_provider.shutdown()


app = FastAPI(
    title=settings.app_name,
    version=settings.app_version,
    lifespan=lifespan,
)

# Inicializa o dispatcher antecipadamente para que os testes E2E (que não
# disparam o lifespan) também tenham acesso ao app.state.event_dispatcher.
# O lifespan substitui pela instância real (com handlers registrados) no startup.
app.state.event_dispatcher = EventDispatcher()

# Registrar handlers globais de exceções de domínio (404, 403, 400, 409)
register_exception_handlers(app)

# Configuração do Rate Limiter (Slowapi + Redis)
app.state.limiter = limiter


async def rate_limit_handler(request: Request, exc: Exception) -> Response:
    if isinstance(exc, RateLimitExceeded):
        return _rate_limit_exceeded_handler(request, exc)
    return Response(status_code=429)


app.add_exception_handler(RateLimitExceeded, rate_limit_handler)

# Configuração do CORS (Cross-Origin Resource Sharing)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth_router)
app.include_router(user_router)
app.include_router(tenant_router)
app.include_router(members_router)
app.include_router(room_router)
app.include_router(subject_class_router)
app.include_router(enrollment_router)
app.include_router(member_enrollments_router)
app.include_router(my_student_subject_classes_router)
app.include_router(student_subject_classes_router)
app.include_router(my_student_metrics_router)
app.include_router(student_metrics_router)
app.include_router(tenant_invites_router)
app.include_router(invites_router)
app.include_router(attendance_router)
app.include_router(active_sessions_router)
app.include_router(student_attendance_history_router)
app.include_router(notification_router)
app.include_router(report_router)
app.include_router(dashboard_router)
app.include_router(assistant_router)


@app.get("/")
def root() -> dict[str, str]:
    return {"message": "API is running"}


app.mount("/", mcp_http_app)
